-- Web app tables (T-28). Lives in the same SQLite file as samanvay/schema.sql; run.project_id → project.id.
CREATE TABLE IF NOT EXISTS app_user (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
  role TEXT NOT NULL CHECK (role IN ('admin','officer','viewer')),
  pw_hash TEXT NOT NULL, created TEXT NOT NULL, disabled INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS app_session (
  id_hash TEXT PRIMARY KEY,           -- sha256 of the cookie value; the raw id is never stored
  user_id INTEGER NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
  csrf TEXT NOT NULL, created TEXT NOT NULL, expires TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS project (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, owner_id INTEGER REFERENCES app_user(id),
  visibility TEXT NOT NULL DEFAULT 'private' CHECK (visibility IN ('private','public-demo')),
  created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS membership (
  project_id TEXT NOT NULL REFERENCES project(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
  PRIMARY KEY (project_id, user_id)
);
-- T-29: viewers (judges) review in a sandbox so the real review log stays clean. Same shape and hash chain as
-- review (audit.append_review(..., table="sandbox_review")); not append-only, so T-54 can reset it nightly.
CREATE TABLE IF NOT EXISTS sandbox_review (
  id INTEGER PRIMARY KEY, finding_id INTEGER NOT NULL REFERENCES finding(id), officer TEXT NOT NULL,
  verdict TEXT NOT NULL CHECK (verdict IN ('ACCEPT','REJECT','MODIFY','NOTE','REOPEN')), reason TEXT,
  new_severity TEXT, ts TEXT NOT NULL, prev_hash TEXT, hash TEXT NOT NULL
);
-- T-50: upload jobs. The web process only inserts rows; `samanvay worker` claims and runs them (samanvay/jobs.py).
CREATE TABLE IF NOT EXISTS job (
  id INTEGER PRIMARY KEY, project_id TEXT NOT NULL REFERENCES project(id), created_by INTEGER REFERENCES app_user(id),
  status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','done','failed')),
  stage TEXT, progress REAL NOT NULL DEFAULT 0, docs_json TEXT, input_dir TEXT NOT NULL, run_id INTEGER,
  ttff_s REAL, total_s REAL, created TEXT NOT NULL, started TEXT, finished TEXT, error_code TEXT, worker_pid INTEGER
);
CREATE INDEX IF NOT EXISTS job_status ON job(status, id);
