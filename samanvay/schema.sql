-- SAMANVAY core data model: Document → Page → Extract → Fact → Rule → Finding → Evidence → Review
PRAGMA foreign_keys = ON;

-- run and finding ids are never reused (AUTOINCREMENT): append-only review rows keep the ids of deleted findings
CREATE TABLE IF NOT EXISTS run (
  id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT, started TEXT, finished TEXT, code_version TEXT,
  ruleset_sha TEXT, input_shas TEXT, timings_json TEXT
);
CREATE TABLE IF NOT EXISTS document (
  id INTEGER PRIMARY KEY, run_id INTEGER REFERENCES run(id), sha256 TEXT NOT NULL, rel_path TEXT NOT NULL,
  role TEXT, role_score REAL, kind TEXT, pages INTEGER, bytes INTEGER
);
CREATE TABLE IF NOT EXISTS page (
  doc_id INTEGER NOT NULL REFERENCES document(id), no INTEGER NOT NULL, w REAL, h REAL,
  text_chars INTEGER, kind TEXT, section TEXT, role TEXT, PRIMARY KEY (doc_id, no)
);
CREATE TABLE IF NOT EXISTS extract (
  id INTEGER PRIMARY KEY, doc_id INTEGER NOT NULL REFERENCES document(id), page INTEGER, section TEXT,
  sheet TEXT, cell TEXT, bbox TEXT, extractor TEXT, agreement REAL, text TEXT
);
CREATE TABLE IF NOT EXISTS fact (
  id INTEGER PRIMARY KEY, extract_id INTEGER REFERENCES extract(id), entity TEXT NOT NULL,
  key_chainage_m INTEGER, key_struct TEXT, attribute TEXT NOT NULL, value TEXT, unit TEXT,
  confidence REAL DEFAULT 1.0, source_role TEXT
);
CREATE INDEX IF NOT EXISTS fact_entity_attr ON fact(entity, attribute);
CREATE INDEX IF NOT EXISTS fact_chainage ON fact(key_chainage_m);
-- every non-empty cell of every schedule table the table engine parsed, named in a fact or not (text only).
-- Table identity: first page (tpage) + its order among tables starting on that page (tbl); row_no = row index in the
-- (stitched) table, header rows included; page = the page that row is printed on. Rows go with their document.
CREATE TABLE IF NOT EXISTS table_cell (
  doc_id INTEGER NOT NULL REFERENCES document(id), tpage INTEGER NOT NULL, tbl INTEGER NOT NULL,
  row_no INTEGER NOT NULL, col_no INTEGER NOT NULL, page INTEGER, header TEXT, text TEXT, num REAL,
  PRIMARY KEY (doc_id, tpage, tbl, row_no, col_no)
) WITHOUT ROWID;
CREATE TRIGGER IF NOT EXISTS document_delete_cells AFTER DELETE ON document
BEGIN DELETE FROM table_cell WHERE doc_id = OLD.id; END;
CREATE TABLE IF NOT EXISTS rule (
  id TEXT PRIMARY KEY, family TEXT, version TEXT, clause_ids TEXT, params_json TEXT, title TEXT
);
CREATE TABLE IF NOT EXISTS finding (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER NOT NULL REFERENCES run(id), rule_id TEXT NOT NULL REFERENCES rule(id),
  status TEXT NOT NULL CHECK (status IN ('FINDING','PASS','NOT_VERIFIABLE')),
  severity TEXT, confidence REAL, message TEXT, observed_value TEXT, required_value TEXT, action TEXT,
  reason TEXT, key_chainage_m INTEGER, fingerprint TEXT, label TEXT DEFAULT 'Machine-generated: pending officer review'
);
CREATE INDEX IF NOT EXISTS finding_run ON finding(run_id, status);
CREATE TABLE IF NOT EXISTS rule_stat (
  run_id INTEGER NOT NULL REFERENCES run(id), rule_id TEXT NOT NULL, examined INTEGER, findings INTEGER,
  passes INTEGER, not_verifiable INTEGER, PRIMARY KEY (run_id, rule_id)
);
CREATE TABLE IF NOT EXISTS evidence (
  finding_id INTEGER NOT NULL REFERENCES finding(id), fact_id INTEGER NOT NULL REFERENCES fact(id), side TEXT
);
CREATE TABLE IF NOT EXISTS review (
  id INTEGER PRIMARY KEY, finding_id INTEGER NOT NULL REFERENCES finding(id), officer TEXT NOT NULL,
  verdict TEXT NOT NULL CHECK (verdict IN ('ACCEPT','REJECT','MODIFY','NOTE','REOPEN')), reason TEXT,
  new_severity TEXT, ts TEXT NOT NULL, prev_hash TEXT, hash TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS review_no_update BEFORE UPDATE ON review
BEGIN SELECT RAISE(ABORT, 'review is append-only'); END;
CREATE TRIGGER IF NOT EXISTS review_no_delete BEFORE DELETE ON review
BEGIN SELECT RAISE(ABORT, 'review is append-only'); END;
