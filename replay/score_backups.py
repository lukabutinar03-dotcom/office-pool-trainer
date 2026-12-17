"""Daily SQLite snapshots of the score database and optional off-PC copies."""

from __future__ import annotations

import logging
import re
import shutil
import sqlite3
import threading
import time
from collections.abc import Callable
from contextlib import closing
from datetime import date
from functools import lru_cache, partial
from pathlib import Path
from stat import S_ISREG
from tempfile import NamedTemporaryFile

log = logging.getLogger(__name__)
KEEP = 14
POLL_SECONDS = 300
BACKUP_TIMEOUT = 30
SNAPSHOT = re.compile(r"pool-trainer-\d{4}-\d{2}-\d{2}\.sqlite3")


def _snapshots(folder: Path) -> list[Path]:
    return sorted(
        (path for path in folder.iterdir() if SNAPSHOT.fullmatch(path.name) and path.is_file()),
        reverse=True,
    )


def _prune(folder: Path) -> None:
    verified = 0
    for snapshot in _snapshots(folder):
        if verified == KEEP:
            snapshot.unlink(missing_ok=True)
        elif _is_verified(snapshot):
            verified += 1


def _read_only_uri(path: Path) -> str:
    uri = path.as_uri()
    if not uri.startswith("file:///"):
        # Keep a UNC server name in the path. SQLite normally rejects non-local URI authorities.
        uri = "file:////" + uri.removeprefix("file://")
    return uri + "?mode=ro"


def _integrity_ok(path: Path) -> bool:
    # Published snapshots are standalone files and are only ever replaced atomically.
    with closing(sqlite3.connect(_read_only_uri(path) + "&immutable=1", uri=True)) as db:
        try:
            return (
                db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                and db.execute("PRAGMA user_version").fetchone()[0] > 0
            )
        except sqlite3.OperationalError:
            # Retry access and I/O failures instead of treating a snapshot as corrupt.
            raise
        except sqlite3.DatabaseError:
            return False


@lru_cache(maxsize=64)
def _check_snapshot(path: Path, _signature: tuple[int, int, int, int, int]) -> bool:
    return _integrity_ok(path)


def _is_verified(path: Path) -> bool:
    try:
        info = path.stat()
    except FileNotFoundError:
        return False
    return S_ISREG(info.st_mode) and _check_snapshot(
        path, (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    )


def _publish(destination: Path, write: Callable[[Path], object]) -> None:
    """Expose a snapshot under its final name only after it passes the integrity check."""
    with NamedTemporaryFile(
        dir=destination.parent, prefix=".score-backup-", suffix=".tmp", delete=False
    ) as f:
        temporary = Path(f.name)
    try:
        write(temporary)
        if not _integrity_ok(temporary):
            raise sqlite3.DatabaseError("Score backup failed its integrity check")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


class ScoreBackups:
    def __init__(self, source: Path):
        self.source = source.resolve()
        self.folder = self.source.parent / "backups"
        self.copy_config = self.source.parent / "score-backup-copy.txt"
        self._stop = threading.Event()
        self._workers: list[threading.Thread] = []

    def start(self) -> None:
        # A stalled network share must not hold up local snapshots.
        for job in (self.save_today, self.copy_off_pc):
            worker = threading.Thread(target=self._run, args=(job,), name=job.__name__, daemon=True)
            self._workers.append(worker)
            worker.start()

    def close(self) -> None:
        self._stop.set()
        for worker in self._workers:
            worker.join(timeout=1)

    def _run(self, job: Callable[[], None]) -> None:
        while not self._stop.is_set():
            try:
                job()
            except (OSError, sqlite3.Error, ValueError):
                if not self._stop.is_set():
                    log.exception("Score backup task %s failed; retrying", job.__name__)
            self._stop.wait(POLL_SECONDS)

    def save_today(self, day: date | None = None) -> None:
        day = date.today() if day is None else day
        self.folder.mkdir(exist_ok=True)
        snapshot = self.folder / f"pool-trainer-{day.isoformat()}.sqlite3"
        if not _is_verified(snapshot):
            _publish(snapshot, self._snapshot)
            log.info("Saved score backup %s", snapshot.name)
        _prune(self.folder)

    def _snapshot(self, target: Path) -> None:
        deadline = time.monotonic() + BACKUP_TIMEOUT

        def check_progress(_status: int, _remaining: int, _total: int) -> None:
            if self._stop.is_set() or time.monotonic() >= deadline:
                raise TimeoutError("Score backup was interrupted or timed out")

        # A separate read connection includes committed WAL data without taking the scoring lock.
        with (
            closing(sqlite3.connect(_read_only_uri(self.source), uri=True)) as source,
            closing(sqlite3.connect(target)) as backup,
        ):
            source.backup(backup, pages=128, progress=check_progress, sleep=0.1)
            backup.execute("PRAGMA journal_mode = DELETE")

    def copy_off_pc(self) -> None:
        try:
            configured = self.copy_config.read_text(encoding="utf-8-sig").strip()
        except FileNotFoundError:
            return
        if not configured or not self.folder.is_dir():
            return
        folder = Path(configured)
        if not folder.is_absolute():
            raise ValueError("score-backup-copy.txt must contain an absolute folder path")
        destination = folder.resolve()
        if destination == self.folder.resolve():
            raise ValueError("The score backup copy needs a separate folder")
        copied = 0
        for snapshot in _snapshots(self.folder):
            if self._stop.is_set():
                return
            if copied == KEEP:
                break
            if not _is_verified(snapshot):
                continue
            target = destination / snapshot.name
            if not _is_verified(target):
                _publish(target, partial(shutil.copyfile, snapshot))
                log.info("Copied score backup %s", snapshot.name)
            copied += 1
        _prune(destination)
