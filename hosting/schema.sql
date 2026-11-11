CREATE TABLE IF NOT EXISTS comments (
  id TEXT PRIMARY KEY,
  doc TEXT NOT NULL,
  cid TEXT NOT NULL,
  label TEXT,
  parent TEXT,
  author TEXT,
  text TEXT NOT NULL,
  at TEXT NOT NULL,
  resolved INTEGER NOT NULL DEFAULT 0,
  resolved_at TEXT,
  resolved_by TEXT
);
CREATE INDEX IF NOT EXISTS comments_doc ON comments(doc);
