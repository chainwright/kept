"""Plain-file storage. Everything Kept knows lives in files a person can open and read.

data/
  ledger.json        open and closed commitments
  approvals.json     actions waiting for the owner's Yes/No, and what happened after
  journal/DATE.md    what Kept did and decided each day (its working memory)
  notes.md           long-lived facts about the owner and their business
  audit.jsonl        every model call and every action, one JSON object per line
  outbox/            demo-mode mail that would have been sent
"""
from __future__ import annotations

import contextlib
import io
import json
import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import settings

_lock = threading.RLock()
log = logging.getLogger("kept.store")


def locked() -> threading.RLock:
    """Hold this around read-modify-write of a data file. The morning loop runs jobs in parallel,
    and two jobs appending to approvals.json at once would otherwise lose one of the writes."""
    return _lock


def data_dir() -> Path:
    d = settings.data_dir
    (d / "journal").mkdir(parents=True, exist_ok=True)
    (d / "outbox").mkdir(parents=True, exist_ok=True)
    return d


def now() -> datetime:
    return datetime.now(timezone.utc)


def now_iso() -> str:
    return now().isoformat(timespec="seconds")


def local_day(ts: str) -> str:
    """The calendar day a stored timestamp fell on where the owner is. Stamps are written in UTC, and half past
    six in the evening in Portland is already tomorrow there."""
    try:
        t = datetime.fromisoformat(ts)
    except ValueError:
        return ts[:10]
    return t.astimezone().date().isoformat() if t.tzinfo else ts[:10]


# ---- a disk that is full or won't be written ----
# Files are written whole or not at all. When a write fails, what has already happened (a letter went out) is kept in
# memory, shown everywhere, and written as soon as the disk takes it. What hasn't happened yet is refused instead: Kept
# doesn't send a letter it couldn't note, and doesn't tell the owner "it's on your list" about a promise a restart would forget.
_held: dict[Path, str] = {}          # whole files waiting for the disk
_lines: dict[Path, list[str]] = {}   # lines waiting to be added to a log


class NotWritten(ValueError):
    def __init__(self, what: str = "nothing was sent or changed"):
        super().__init__(f"Kept can't save anything right now (its disk is full or read-only), so {what}. Try again in a few minutes.")


def whole(p: Path, data: str | bytes) -> None:
    """The file as it was, or the new one; never half of it."""
    tmp = p.with_name(p.name + ".tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data.encode() if isinstance(data, str) else data)
        os.replace(tmp, p)
    except OSError as e:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise NotWritten() from e


def _add_line(p: Path, text: str) -> None:
    size = p.stat().st_size if p.exists() else None
    try:
        with open(p, "ab") as f:
            f.write(text.encode())
    except OSError:
        with contextlib.suppress(OSError):   # half a line would make the whole log unreadable
            os.truncate(p, size) if size is not None else p.unlink(missing_ok=True)
        raise


def _catch_up() -> None:
    try:
        for p in list(_held):
            whole(p, _held[p])
            del _held[p]
        for p in list(_lines):
            _add_line(p, "".join(_lines[p]))
            del _lines[p]
    except (NotWritten, OSError):
        pass


def wiped() -> None:
    """The data folder is laid down anew: nothing old is waiting."""
    with _lock:
        _held.clear()
        _lines.clear()


def read_json(name: str, default: Any) -> Any:
    p = data_dir() / name
    with _lock:
        _catch_up()
        text = _held.get(p)
        if text is None:
            if not p.exists():
                return default
            text = p.read_text()
        return json.loads(text or "null") or default


def write_json(name: str, value: Any, new: bool = False) -> None:
    """new: something is about to be done or promised on the strength of this, so it is written now or refused."""
    p = data_dir() / name
    out = io.StringIO()
    json.dump(value, out, ensure_ascii=False, indent=1)
    with _lock:
        _catch_up()
        try:
            whole(p, out.getvalue())
            _held.pop(p, None)
        except NotWritten:
            log.warning("%s not written", name)
            if new:
                raise
            _held[p] = out.getvalue()


def _append(p: Path, text: str) -> None:
    with _lock:
        _catch_up()
        if p not in _lines:
            try:
                return _add_line(p, text)
            except OSError:
                log.warning("%s not written", p.name)
        _lines.setdefault(p, []).append(text)
        del _lines[p][:-2000]


def append_audit(kind: str, **fields: Any) -> dict:
    rec = {"ts": now_iso(), "kind": kind, **fields}
    _append(data_dir() / "audit.jsonl", json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def read_audit(limit: int = 200) -> list[dict]:
    p = data_dir() / "audit.jsonl"
    with _lock:
        lines = (p.read_text().splitlines() if p.exists() else []) + "".join(_lines.get(p, [])).splitlines()
    out = []
    for x in lines[-limit:]:
        if x.strip():
            try:
                out.append(json.loads(x))
            except ValueError:   # a line cut short when the machine lost power: the rest of the log still reads
                continue
    return out


def journal(line: str) -> None:
    day = now().astimezone().strftime("%Y-%m-%d")
    p = data_dir() / "journal" / f"{day}.md"
    with _lock:
        head = "" if p.exists() or p in _lines else f"# {day}\n\n"
        _append(p, f"{head}- {now().astimezone().strftime('%H:%M')} {line}\n")


def read_journal(days: int = 2) -> str:
    files = sorted((data_dir() / "journal").glob("*.md"))[-days:]
    return "\n".join(f.read_text() for f in files)


def read_notes() -> str:
    p = data_dir() / "notes.md"
    return p.read_text() if p.exists() else ""
