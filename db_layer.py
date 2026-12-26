"""Gracie SQLite persistence layer — WAL, foreign keys, auto-closing context manager, and core schema."""
import os
import sqlite3

DB_PRAGMAS = (
    "PRAGMA synchronous=NORMAL",
    "PRAGMA temp_store=MEMORY",
    "PRAGMA cache_size=-16000",
    "PRAGMA mmap_size=67108864",
    "PRAGMA busy_timeout=5000",
    "PRAGMA foreign_keys=ON",
)


class _ClosingConnection(sqlite3.Connection):
    """sqlite3.Connection whose context manager commits/rolls back AND closes the descriptor."""

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            return super().__exit__(exc_type, exc_val, exc_tb)
        finally:
            self.close()


def open_db(db_path):
    """Open a tuned, auto-closing SQLite connection for `with open_db(path) as c:` callers."""
    c = sqlite3.connect(db_path, timeout=15, factory=_ClosingConnection)
    c.row_factory = sqlite3.Row
    for pr in DB_PRAGMAS:
        try:
            c.execute(pr)
        except sqlite3.Error:
            pass
    return c


def maintain_db(db_path):
    """Refresh planner stats, truncate WAL, and enforce 0600 permissions on DB files."""
    try:
        with open_db(db_path) as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("ANALYZE")
            c.execute("PRAGMA optimize")
            c.commit()
            c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.Error as e:
        print("db_maintain: %s" % e, flush=True)
    for suf in ("", "-wal", "-shm"):
        try:
            os.chmod(db_path + suf, 0o600)
        except OSError:
            pass


CORE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT, role TEXT NOT NULL, content TEXT NOT NULL,
  tools_used TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')));
CREATE TABLE IF NOT EXISTS memories(
  id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')));
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS knowledge(
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, source TEXT NOT NULL, path TEXT, tags TEXT,
  content TEXT NOT NULL, created_at TEXT, updated_at TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS knowledge_path ON knowledge(path) WHERE path IS NOT NULL;
CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(title, tags, content, content='knowledge', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS knowledge_ai AFTER INSERT ON knowledge BEGIN
  INSERT INTO knowledge_fts(rowid, title, tags, content) VALUES (new.id, new.title, new.tags, new.content); END;
CREATE TRIGGER IF NOT EXISTS knowledge_ad AFTER DELETE ON knowledge BEGIN
  INSERT INTO knowledge_fts(knowledge_fts, rowid, title, tags, content) VALUES ('delete', old.id, old.title, old.tags, old.content); END;
CREATE TRIGGER IF NOT EXISTS knowledge_au AFTER UPDATE ON knowledge BEGIN
  INSERT INTO knowledge_fts(knowledge_fts, rowid, title, tags, content) VALUES ('delete', old.id, old.title, old.tags, old.content);
  INSERT INTO knowledge_fts(rowid, title, tags, content) VALUES (new.id, new.title, new.tags, new.content); END;
CREATE TABLE IF NOT EXISTS knowledge_chunks(
  id INTEGER PRIMARY KEY, kid INTEGER NOT NULL, part INTEGER NOT NULL, parts INTEGER NOT NULL, content TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS knowledge_chunks_kid ON knowledge_chunks(kid);
CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_chunks_fts USING fts5(content, content='knowledge_chunks', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS knowledge_chunks_ai AFTER INSERT ON knowledge_chunks BEGIN
  INSERT INTO knowledge_chunks_fts(rowid, content) VALUES (new.id, new.content); END;
CREATE TRIGGER IF NOT EXISTS knowledge_chunks_ad AFTER DELETE ON knowledge_chunks BEGIN
  INSERT INTO knowledge_chunks_fts(knowledge_chunks_fts, rowid, content) VALUES ('delete', old.id, old.content); END;
CREATE TRIGGER IF NOT EXISTS knowledge_ad_chunks AFTER DELETE ON knowledge BEGIN
  DELETE FROM knowledge_chunks WHERE kid = old.id; END;
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(content, content='messages', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
  INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content); END;
CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
  INSERT INTO messages_fts(messages_fts, rowid, content) VALUES ('delete', old.id, old.content); END;
CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE ON messages BEGIN
  INSERT INTO messages_fts(messages_fts, rowid, content) VALUES ('delete', old.id, old.content);
  INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content); END;
"""


def init_core_schema(db_path, seed_memories=()):
    """Create core tables, FTS5 indexes/triggers, and seed initial memories once."""
    with open_db(db_path) as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(CORE_SCHEMA_SQL)
        if not c.execute("SELECT 1 FROM settings WHERE key='_seeded'").fetchone():
            if c.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 0 and seed_memories:
                c.executemany("INSERT INTO memories(content) VALUES(?)", [(m,) for m in seed_memories])
            c.execute("INSERT OR REPLACE INTO settings VALUES('_seeded', 'true')")
