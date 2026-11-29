"""Store immutable image snapshots and a caller-selected recovery checkpoint."""

import json
import sqlite3

from pipe_engine.core.errors import EngineError, invalid
from pipe_engine.imaging.snapshot import Version


class Snapshots:
    def __init__(self, path, store, existing=False):
        self.store = store
        self.db = sqlite3.connect(path)
        if existing:
            return
        self.db.executescript("""
            CREATE TABLE versions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                metadata TEXT NOT NULL, blocks TEXT NOT NULL, operation TEXT NOT NULL
            );
            CREATE TABLE state (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                cursor INTEGER, saved INTEGER
            );
            INSERT INTO state VALUES (1, NULL, NULL);
        """)

    def get(self, version=None):
        if version is None:
            version = self.db.execute("SELECT cursor FROM state").fetchone()[0]
        row = self.db.execute("SELECT * FROM versions WHERE id = ?", (version,)).fetchone()
        if row is None:
            raise EngineError("STALE_VERSION", "Image snapshot is unavailable", {"version": version})
        return Version(row[0], json.loads(row[1]), json.loads(row[2]), row[3])

    def add(self, meta, blocks, operation, initial=False):
        with self.db:
            cursor = self.db.execute("INSERT INTO versions(metadata, blocks, operation) VALUES (?,?,?)",
                                     (json.dumps(meta), json.dumps(blocks), operation))
            version = cursor.lastrowid
            if initial:
                self.db.execute("UPDATE state SET cursor = ?, saved = ?", (version, version))
        return version

    def retain(self, version, keep):
        if not isinstance(keep, list) or any(type(item) is not int or item < 1 for item in keep):
            raise invalid("retainVersions must contain positive integer snapshot IDs")
        retained = set(keep) | {version}
        available = {row[0] for row in self.db.execute("SELECT id FROM versions")}
        if not retained <= available:
            raise EngineError("STALE_VERSION", "One or more retained image snapshots are unavailable")
        with self.db:
            self.db.execute("UPDATE state SET cursor = ?", (version,))
            self.db.executemany("DELETE FROM versions WHERE id = ?", [(item,) for item in available - retained])
        self.collect(self.references())

    def mark_saved(self, version):
        with self.db:
            self.db.execute("UPDATE state SET saved = ?", (version,))

    def state(self, version=None):
        checkpoint, saved = self.db.execute("SELECT cursor, saved FROM state").fetchone()
        version = checkpoint if version is None else version
        return dict(version=version, savedVersion=saved, dirty=version != saved)

    def references(self):
        return {name for (blocks,) in self.db.execute("SELECT blocks FROM versions")
                for name in json.loads(blocks).values()}

    def collect(self, refs):
        # Cleanup follows the durable commit. A locked orphan can be retried later.
        try:
            self.store.discard({path.name for path in self.store.root.iterdir()} - refs)
        except OSError:
            pass

