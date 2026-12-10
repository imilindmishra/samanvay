"""Upload, jobs and data deletion routes (T-50). Registered by web/app.py: add_routes(app, ctx, project_for_read, data_dir).

POST   /api/projects/<id>/upload   multipart field "files" (one .zip and/or documents) → 202 {job_id, files}
GET    /api/jobs/<id>              status, stage, progress, per-document list, run_id (first findings show up
                                   under that run before the job is done), ttff_s, total_s, error_code
GET    /api/projects/<id>/jobs     newest first
DELETE /api/projects/<id>/data     owner or admin: uploads, runs, crops and pipeline rows (jobs.delete_project_data)
Limits (module constants): extension allow-list, 1 GB per file, 1.5 GB per upload; zips: no absolute/.. paths,
symlinks or zips inside the zip (refused, not skipped: their documents would silently go unchecked), ≤ 3 GB
uncompressed, compression ratio ≤ 100. Members of a private project may upload (officers, and judges'
viewer accounts); public-demo projects are read-only.
"""
import secrets, shutil, stat, zipfile
from pathlib import Path, PurePosixPath

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from samanvay import jobs
from samanvay.web import auth

ALLOWED = {".pdf", ".xlsx", ".xls", ".pptx", ".kmz", ".kml", ".zip"}
MAX_FILE = 1024 * 1024 ** 2   # one document: a plan & profile volume can exceed 300 MB
MAX_TOTAL = 1536 * 1024 ** 2
MAX_UNZIPPED = 3 * 1024 ** 3
MAX_RATIO = 100
CHUNK = 1 << 20


class Reject(Exception):
    def __init__(self, status, detail):
        super().__init__(detail)
        self.status, self.detail = status, detail


def _copy(src, dst, limit, what):
    """Stream src → dst; Reject(413) past `limit` bytes. Returns bytes written."""
    n = 0
    dst.parent.mkdir(parents=True, exist_ok=True)
    with open(dst, "wb") as out:
        while chunk := src.read(CHUNK):
            n += len(chunk)
            if n > limit:
                raise Reject(413, f"{what} is too large")
            out.write(chunk)
    return n


def _rel_parts(name):
    """Safe relative path parts of a zip member, or Reject(400) for zip-slip names."""
    name = name.replace("\\", "/")
    parts = PurePosixPath(name).parts
    if name.startswith("/") or not parts or ".." in parts or ":" in parts[0]:
        raise Reject(400, f"unsafe path in zip: {name[:80]}")
    return parts


def extract_zip(zpath, dest):
    """Extract allowed documents from an uploaded zip into dest; returns the relative paths written."""
    try:
        z = zipfile.ZipFile(zpath)
    except zipfile.BadZipFile:
        raise Reject(400, "not a valid zip file")
    with z:
        members, total = [], 0
        for i in z.infolist():  # check every entry before writing anything
            parts = _rel_parts(i.filename)
            if i.is_dir():
                continue
            if stat.S_ISLNK(i.external_attr >> 16):
                raise Reject(400, "symbolic links are not allowed in zips")
            if i.file_size > MAX_FILE:
                raise Reject(413, f"{parts[-1]} is too large")
            if i.file_size and (i.compress_size == 0 or i.file_size / i.compress_size > MAX_RATIO):
                raise Reject(400, "zip compression ratio too high")
            if (parts[-1].lower().endswith(".zip") and not parts[-1].startswith(".") and "__MACOSX" not in parts):
                raise Reject(400, f"a zip inside the zip is not supported ({parts[-1][:80]}): unzip it and upload "
                                  "its documents")
            total += i.file_size
            if total > MAX_UNZIPPED:
                raise Reject(413, "zip expands beyond the size limit")
            if (Path(parts[-1]).suffix.lower() in ALLOWED - {".zip"} and not parts[-1].startswith(".")
                    and "__MACOSX" not in parts):
                members.append((i, parts))
        root, out = dest.resolve(), []
        for i, parts in members:
            target = dest.joinpath(*parts)
            if not target.resolve().is_relative_to(root):
                raise Reject(400, "unsafe path in zip")
            with z.open(i) as src:  # header sizes are not trusted: the copy is capped at the declared size
                _copy(src, target, i.file_size, parts[-1])
            out.append("/".join(parts))
        return out


async def save_upload(form_files, dest):
    """Store uploaded parts under dest (zips extracted); returns relative paths. Raises Reject."""
    names, total = [], 0
    tmp = dest.parent / "incoming"
    for f in form_files:
        name = Path((f.filename or "").replace("\\", "/")).name
        ext = Path(name).suffix.lower()
        if not name or name.startswith(".") or ext not in ALLOWED:
            raise Reject(400, f"file type not allowed: {name[:80] or '(no name)'}")
        target = (tmp if ext == ".zip" else dest) / name
        limit = MAX_TOTAL - total if ext == ".zip" else min(MAX_FILE, MAX_TOTAL - total)
        total += _copy(f.file, target, limit, name)
        names += extract_zip(target, dest) if ext == ".zip" else [name]
    shutil.rmtree(tmp, ignore_errors=True)
    if not names:
        raise Reject(400, "no supported documents in the upload")
    return sorted(set(names))


def add_routes(app, ctx, project_for_read, data_dir):
    data_dir = Path(data_dir)

    def user(u):
        if u is None:
            raise HTTPException(401, "login required")
        return u

    def writable(c, u, project_id):
        p = project_for_read(c, user(u), project_id)
        if p["visibility"] == "public-demo" or not auth.is_member(c, p["id"], u):
            raise HTTPException(403, "project is read-only")
        return p

    @app.post("/api/projects/{project_id}/upload")
    async def upload(project_id: str, request: Request, cx=Depends(ctx)):
        c, u = cx
        p = writable(c, u, project_id)
        if int(request.headers.get("content-length") or 0) > MAX_TOTAL + CHUNK:
            raise HTTPException(413, "upload is too large")
        seen = 0
        receive = request.receive

        async def capped():  # chunked bodies declare no length: count what arrives before it is spooled to disk
            nonlocal seen
            msg = await receive()
            seen += len(msg.get("body", b""))
            if seen > MAX_TOTAL + CHUNK:
                raise Reject(413, "upload is too large")
            return msg
        job_dir = data_dir / "uploads" / p["id"] / secrets.token_hex(8)
        files_dir = job_dir / "files"
        files_dir.mkdir(parents=True)
        try:
            async with Request(request.scope, capped).form(max_files=2000, max_fields=20) as form:  # temp files closed on exit
                parts = [f for f in form.getlist("files") if hasattr(f, "filename")]
                if not parts:
                    raise Reject(400, "no files in the upload (multipart field 'files')")
                names = await save_upload(parts, files_dir)
        except Reject as e:
            shutil.rmtree(job_dir, ignore_errors=True)
            raise HTTPException(e.status, e.detail)
        except Exception:
            shutil.rmtree(job_dir, ignore_errors=True)
            raise
        jid = jobs.create(c, p["id"], files_dir, u["id"], names)
        return JSONResponse({"job_id": jid, "files": len(names)}, 202)

    @app.get("/api/jobs/{job_id}")
    def job(job_id: int, cx=Depends(ctx)):
        c, u = cx
        j = jobs.get(c, job_id)
        if j is None:
            user(u)
            raise HTTPException(404, "not found")
        project_for_read(c, u, j["project_id"])
        return jobs.as_dict(j)

    @app.get("/api/projects/{project_id}/jobs")
    def project_jobs(project_id: str, cx=Depends(ctx)):
        c, u = cx
        project_for_read(c, u, project_id)
        return [jobs.as_dict(j) for j in c.execute("SELECT * FROM job WHERE project_id=? ORDER BY id DESC LIMIT 50",
                                                   (project_id,))]

    @app.delete("/api/projects/{project_id}/data")
    def delete_data(project_id: str, cx=Depends(ctx)):
        c, u = cx
        p = project_for_read(c, user(u), project_id)
        if not (u["role"] == "admin" or p["owner_id"] == u["id"]):
            raise HTTPException(403, "only the project owner or an admin can delete its data")
        try:
            return jobs.delete_project_data(c, data_dir, p["id"])
        except RuntimeError as e:
            raise HTTPException(409, str(e))
