"""python -m samanvay COMMAND ...

Add a command: one COMMANDS line pointing at a module that defines add_args(parser) and cli(ns) -> exit code.
Only the chosen command's module is imported (so `run` never loads the web stack).
"""
import argparse, importlib, sys

COMMANDS = {
    "seed-demo": ("samanvay.demo", "create the read-only public demo project from a package folder"),
    "diff": ("samanvay.revision", "compare two runs of a project: resolved / still open / new / not re-checked"),
    "run": ("samanvay.cli", "check one DPR package folder: ingest, extract, rules, findings"),
    "serve": ("samanvay.web.app", "run the web app (uvicorn) on 127.0.0.1"),
    "user": ("samanvay.web.auth", "manage web accounts"),
    "verify-audit": ("samanvay.audit", "verify the review hash chain"),
    "export": ("samanvay.exports", "officer exports: register xlsx, letter docx, summary pdf, coverage csv, evidence zip, html report"),
    "worker": ("samanvay.worker", "run queued upload jobs (pipeline in a child process with memory and time limits)"),
    "purge": ("samanvay.jobs", "delete a project's uploads, runs and crops (keeps the review log)"),
    "evidence": ("samanvay.evidence_store", "pre-render evidence images for every finding of a run"),
}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    ap = argparse.ArgumentParser(prog="python -m samanvay")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMMAND")
    mods = {}
    for name, (mod, help_) in COMMANDS.items():
        sp = sub.add_parser(name, help=help_)
        if argv and argv[0] == name:
            mods[name] = importlib.import_module(mod)
            mods[name].add_args(sp)
    ns = ap.parse_args(argv)
    return mods[ns.cmd].cli(ns) or 0


if __name__ == "__main__":
    sys.exit(main())
