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
from functools import partial
from pathlib import Path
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
    for old in _snapshots(folder)[KEEP:]:
        old.unlink(missing_ok=True)


def _publish(destination: Path, write: Callable[[Path], object]) -> None:
    """Expose a snapshot under its final name only after it passes the integrity check."""
    with NamedTemporaryFile(
        dir=destination.parent, prefix=".score-backup-", suffix=".tmp", delete=False
    ) as f:
        temporary = Path(f.name)
    try:
        write(temporary)
        # A plain path also works for Windows UNC shares, which SQLite rejects as URI authorities.
        with closing(sqlite3.connect(temporary)) as db:
            if (
                db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
                or db.execute("PRAGMA user_version").fetchone()[0] == 0
            ):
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
        if not snapshot.is_file():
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
            closing(sqlite3.connect(f"{self.source.as_uri()}?mode=ro", uri=True)) as source,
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
        if destination == self.folder:
            raise ValueError("The score backup copy needs a separate folder")
        existing = {path.name for path in _snapshots(destination)}
        for snapshot in _snapshots(self.folder)[:KEEP]:
            if self._stop.is_set():
                return
            if snapshot.name not in existing:
                _publish(destination / snapshot.name, partial(shutil.copyfile, snapshot))
                log.info("Copied score backup %s", snapshot.name)
        _prune(destination)
