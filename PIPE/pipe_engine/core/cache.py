"""Recover and clean engine-owned cache directories using process leases."""

from contextlib import closing, contextmanager
from itertools import chain
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
from time import monotonic
from uuid import uuid4

import psutil

from pipe_engine.core.errors import invalid
from pipe_engine.imaging.io import flag, signature


def reparse(path):
    stat = path.lstat()
    return path.is_symlink() or bool(getattr(stat, "st_file_attributes", 0) & 0x400)


def size(root):
    try:
        if reparse(root):
            return 0
        if root.is_file():
            return root.stat().st_size
        return sum(size(path) for path in root.iterdir())
    except FileNotFoundError:
        return 0


def safe_remove(path, parent):
    if path.parent.resolve() != parent.resolve() or reparse(path):
        raise OSError(f"Unsafe cache directory: {path}")
    for current, folders, files in os.walk(path, followlinks=False):
        if any(reparse(Path(current) / name) for name in folders + files):
            raise OSError(f"Reparse point inside cache directory: {current}")
    shutil.rmtree(path)


def lock_file(file):
    if os.name == "nt":
        import msvcrt
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)


def process_alive(info):
    try:
        proc = psutil.Process(info["pid"])
        return abs(proc.create_time() - info["created"]) < 0.001 and proc.is_running()
    except psutil.NoSuchProcess:
        return False
    except psutil.AccessDenied:
        return True


class Cache:
    def __init__(self, root, recover_unsaved):
        self.root = root
        self.parent = root.parent
        self.id = root.name.removeprefix("engine-")
        self.recover_unsaved = recover_unsaved
        self.lease = (root / "lease.lock").open("x+b")
        self.lease.write(b"\0")
        self.lease.flush()
        lock_file(self.lease)
        (root / "owner.json").write_text(json.dumps(dict(pid=os.getpid(), created=psutil.Process().create_time(),
                                                        id=self.id)), encoding="utf-8")

    def entries(self, prefix):
        for path in self.parent.iterdir():
            if re.fullmatch(prefix + r"-[a-f0-9]{32}", path.name) and path.is_dir() and not reparse(path):
                yield path

    @contextmanager
    def maintenance(self):
        path = self.parent / "maintenance.pipe.lock"
        if path.exists() and reparse(path):
            raise OSError("Unsafe cache maintenance lock")
        with path.open("a+b") as file:
            if file.tell() == 0:
                file.write(b"\0")
                file.flush()
            lock_file(file)
            yield

    def recoveries(self):
        items = []
        for path in self.entries("recovery"):
            try:
                record = json.loads((path / "session.json").read_text(encoding="utf-8"))
                items.append(dict(recoveryId=path.name.removeprefix("recovery-"), path=record["source"],
                                  bytes=size(path)))
            except (OSError, ValueError, KeyError):
                continue
        return items

    def recoverable(self, session):
        with closing(sqlite3.connect(session / "index.sqlite")) as db:
            row = db.execute("SELECT cursor, saved FROM state").fetchone()
            if not row or row[0] is None or row[0] == row[1]:
                return False
            references = {name for (blocks,) in db.execute("SELECT blocks FROM versions WHERE id = ?", (row[0],))
                          for name in json.loads(blocks).values()}
            with db:
                db.execute("DELETE FROM versions WHERE id != ?", (row[0],))
        blocks = session / "blocks"
        if reparse(blocks):
            raise OSError("Unsafe recovered block directory")
        for path in blocks.iterdir():
            if path.name not in references and not reparse(path) and path.is_file():
                path.unlink()
        for child in session.iterdir():
            if child.name not in ("blocks", "index.sqlite", "session.json"):
                if child.is_dir():
                    safe_remove(child, session)
                elif not reparse(child):
                    child.unlink()
        return True

    def clean_pending(self, session):
        journal = session / "pending-save.json"
        if not journal.is_file() or reparse(journal):
            return
        item = json.loads(journal.read_text(encoding="utf-8"))
        pending = Path(item["path"])
        if (pending.is_absolute() and re.fullmatch(r"\.pipe-[a-f0-9]{32}\.[a-z]+", pending.name)
                and pending.exists() and not reparse(pending)
                and list(signature(pending)[:2]) == item["identity"]):
            pending.unlink()
        journal.unlink()

    def take_orphan(self, path, dry_run):
        marker, lease = path / "owner.json", path / "lease.lock"
        if not marker.is_file() or not lease.is_file() or reparse(marker) or reparse(lease):
            return None
        with lease.open("r+b") as file:
            try:
                lock_file(file)
            except OSError:
                return None
            info = json.loads(marker.read_text(encoding="utf-8"))
            if process_alive(info) or (path / "retain.json").exists():
                return None
            before = size(path)
            if dry_run:
                return before
            retained = 0
            for session in path.glob("session-*"):
                if not session.is_dir() or reparse(session):
                    continue
                self.clean_pending(session)
                if (self.recover_unsaved and (session / "session.json").is_file()
                        and (session / "index.sqlite").is_file()
                        and not reparse(session / "session.json") and not reparse(session / "index.sqlite")
                        and self.recoverable(session)):
                    retained += size(session)
                    os.replace(session, self.parent / f"recovery-{uuid4().hex}")
        # Keep the ownership marker in place until after the process identity and lock check.
        safe_remove(path, self.parent)
        return before - retained

    def clean(self, params):
        scope = params.get("scope", "unused")
        if scope not in ("unused", "session", "recovery"):
            raise invalid("Invalid cache scope")
        dry = flag(params, "dryRun", True)
        confirm = flag(params, "confirmDiscard", False)
        if scope == "recovery" and not dry and not confirm:
            raise invalid("Recovery cleanup requires confirmDiscard=true")
        started = monotonic()
        reclaimed = skipped = eligible = 0
        failures = []
        try:
            with self.maintenance():
                paths = self.entries("recovery" if scope == "recovery" else "engine")
                for path in paths:
                    try:
                        if scope == "recovery":
                            amount = size(path)
                            if not dry:
                                safe_remove(path, self.parent)
                        elif scope == "session" or path == self.root:
                            amount = None
                        else:
                            amount = self.take_orphan(path, dry)
                        if amount is None:
                            skipped += size(path)
                        else:
                            eligible += amount
                            if not dry:
                                reclaimed += amount
                    except (OSError, ValueError, KeyError, sqlite3.Error) as error:
                        failures.append(dict(path=str(path), reason=str(error)))
        except OSError as error:
            failures.append(dict(path=str(self.parent), reason=str(error)))
        return dict(scope=scope, dryRun=dry, reclaimedBytes=reclaimed, skippedBytes=skipped,
                    eligibleBytes=eligible, failures=failures, elapsedMs=round((monotonic()-started)*1000))

    def info(self):
        recoveries = self.recoveries()
        active = size(self.root)
        sessions = [path for path in self.root.glob("session-*") if not reparse(path)]
        categories = dict(blocks=sum(size(path / "blocks") for path in sessions),
                          display=sum(size(path / "pyramid") for path in sessions),
                          index=sum(size(path / "index.sqlite") for path in sessions),
                          recovery=sum(row["bytes"] for row in recoveries))
        categories["temporaryAndControl"] = max(0, active - categories["blocks"] -
                                                 categories["display"] - categories["index"])
        return dict(path=str(self.parent), instanceId=self.id, activeBytes=active,
                    categories=categories,
                    recoveries=recoveries, unused=self.clean({}))

    def clean_session(self, session, dry):
        refs = session.snapshots.references()
        allowed = (path for path in session.store.root.iterdir()
                   if re.fullmatch(r"[a-f0-9]{64}", path.name) and path.name not in refs)
        eligible = reclaimed = 0
        failures = []
        reference = (session.reference_path,) if session.reference_path.is_file() else ()
        for path in chain(allowed, reference):
            try:
                if reparse(path) or not path.is_file():
                    continue
                amount = path.stat().st_size
                eligible += amount
                if not dry:
                    path.unlink()
                    reclaimed += amount
            except OSError as error:
                failures.append(dict(path=str(path), reason=str(error)))
        return eligible, reclaimed, failures

    def claim(self, identifier, destination):
        if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9]{32}", identifier):
            raise invalid("Invalid recoveryId")
        path = self.parent / f"recovery-{identifier}"
        if not path.is_dir() or reparse(path):
            raise invalid("Recovery was not found")
        with self.maintenance():
            os.replace(path, destination)

    def preserve(self, session):
        with self.maintenance():
            self.clean_pending(session)
            if self.recoverable(session):
                os.replace(session, self.parent / f"recovery-{uuid4().hex}")

    def close(self, keep):
        if keep:
            (self.root / "retain.json").write_text("{}", encoding="utf-8")
        self.lease.close()
        if not keep:
            safe_remove(self.root, self.parent)
