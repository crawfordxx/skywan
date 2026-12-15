"""TaskStore: 'stopped' status and the one-time migration of old databases."""
import sqlite3

from skywan.tasks import TaskStore

OLD_SCHEMA = """
CREATE TABLE tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('active','queued','done')),
  created REAL NOT NULL,
  updated REAL NOT NULL
);
"""


def test_stop_marks_a_task_stopped_and_hides_it_from_the_summary():
    store = TaskStore()
    t = store.add("old", activate=True)
    assert store.active().id == t.id
    assert store.stop(t.id).status == "stopped"
    assert store.active() is None
    assert store.summary() == "none"
    store.close()


def test_old_database_is_migrated_so_stopped_fits(tmp_path):
    path = tmp_path / "tasks.sqlite"
    db = sqlite3.connect(path)
    db.executescript(OLD_SCHEMA)
    db.execute("INSERT INTO tasks (title, status, created, updated) VALUES ('legacy', 'active', 1, 1)")
    db.commit()
    db.close()
    store = TaskStore(path)
    legacy = store.active()
    assert legacy.title == "legacy"
    assert store.stop(legacy.id).status == "stopped"  # would raise IntegrityError before
    assert store.list()[0].status == "stopped"
    store.close()
