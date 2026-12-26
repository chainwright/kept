"""The commitment ledger: every promise stays visible until it is answered.

An open item can only leave the ledger with an explicit resolution: done (with
evidence), dropped (with a reason), or handed to someone. "I forgot" is not a
state. The morning brief always starts with what is still open.
"""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from typing import Any

from .store import append_audit, journal, locked, now_iso, read_json, write_json

FILE = "ledger.json"
RESOLUTIONS = ("done", "dropped", "handed_off")
DIRECTIONS = ("i_owe", "owed_to_me")


class LedgerError(ValueError):
    pass


def _all() -> list[dict]:
    return read_json(FILE, [])


def items(status: str | None = None) -> list[dict]:
    rows = _all()
    return [r for r in rows if status is None or r["status"] == status]


def get(item_id: str) -> dict:
    for r in _all():
        if r["id"] == item_id:
            return r
    raise LedgerError(f"no commitment {item_id}")


_MODS = {"revised", "updated", "update", "new", "final", "corrected", "fixed", "latest", "amended", "the", "a", "an", "my", "our", "your"}


def _core(text: str) -> frozenset:
    return frozenset(w for w in re.findall(r"[a-z0-9#]+", text.lower()) if w not in _MODS)


_OWNER_WORDS = {"me", "us"}  # in the owner's ledger "sends me" and "sends Alex" name the same recipient


def _without_parties(text: str, who: str) -> frozenset:
    """The promise's words without the two people it is between. Both are already on the row (`who`, and
    the owner on every row), so "Nina Ellis sends Alex Rivera the appliance dimensions" and "Nina Ellis
    sends the appliance dimensions" are one promise. A name is dropped only when it starts with the
    first name of one of the two parties, together with the capitalised words right after it ("Alex
    Rivera", "Alex's"); anyone else named ("sends Jo Park the ...") keeps the promise separate."""
    from .config import settings
    firsts = {n.split()[0].lower() for n in (who, settings.owner_name) if n and n.split()}
    out, in_name = [], False
    for tok in re.findall(r"[A-Za-z0-9#']+", text):
        base = re.sub(r"'s?$", "", tok).lower()
        if base in firsts:
            in_name = True
            continue
        if in_name and tok[:1].isupper():
            continue
        in_name = False
        if base and base not in _MODS and base not in _OWNER_WORDS:
            out.append(base)
    return frozenset(out)


def _add(text: str, *, who: str = "", due: str | None = None, source: str = "",
        origin: str = "owner", contact: str = "", direction: str = "i_owe", quote: str = "") -> dict:
    """direction: 'i_owe' (the owner promised) or 'owed_to_me' (someone promised the owner)."""
    text = text.strip()
    if not text:
        raise LedgerError("a commitment needs words")
    if direction not in DIRECTIONS:
        raise LedgerError(f"direction must be one of {DIRECTIONS}")
    rows = _all()
    # the same promise mentioned twice is still one promise
    def same(r):
        if r["status"] != "open":
            return False
        # the same person is the same address; a display name is shared by strangers ("Sam Lee", "info").
        # When either row has no address (an owner's own note), the name is all we have.
        theirs = (r.get("contact") or "").lower()
        if contact and theirs:
            if theirs != contact.lower():
                return False
        elif r.get("who") != who:
            return False
        if r["text"].lower() == text.lower():
            return True
        # "Send Sam the revised quote" and "... the updated quote" from the same address are one promise.
        # Only words like revised/updated may differ, so "the revised drawings" stays its own promise.
        if contact and (r.get("contact") or "").lower() == contact.lower() and \
                (r.get("direction") or "i_owe") == direction:
            if _core(r["text"]) and _core(r["text"]) == _core(text):
                return True
            # naming the people it is between doesn't make it a second promise; at least two words of what
            # is promised must be left, so "Call Nina" and "Call Nina Ellis" alone don't decide anything
            words = _without_parties(text, who)
            if len(words) >= 2 and words == _without_parties(r["text"], r.get("who") or who):
                return True
        # "Pay invoice #118" and "Priya pays invoice #118" are one promise
        # but "send the W-9 for #118" and "send photos for #118" are two, and so are half of it and the rest
        from .money import _PART, _PAYS
        both = (text, r["text"])
        if not all(_PAYS.search(t) for t in both) or len({frozenset(x.lower() for x in _PART.findall(t)) for t in both}) > 1:
            return False
        refs = set(re.findall(r"#\s?(\d+)", text))
        return bool(refs) and refs == set(re.findall(r"#\s?(\d+)", r["text"])) and \
            (r.get("direction") or "i_owe") == direction

    for r in rows:
        if same(r):
            if due and due != r.get("due"):
                # promised again with a new date: keep the old one in the history, so a slipped
                # promise is visible ("was due Oct 22, now promised for Oct 28")
                r.setdefault("history", []).append({"ts": now_iso(), "event": f"promised again for {due} (was {r.get('due')})"})
                r["due"] = due
                write_json(FILE, rows)
                journal(f"{who or 'Someone'} promised '{text}' again, now for {due}")
            return r
    row = {"id": uuid.uuid4().hex[:8], "text": text, "who": who, "due": due, "source": source,
           "origin": origin, "contact": contact, "direction": direction, "quote": quote, "status": "open", "created": now_iso(), "history": []}
    rows.append(row)
    write_json(FILE, rows, new=origin == "owner")
    append_audit("ledger_add", id=row["id"], text=text, who=who, due=due, origin=origin)
    journal(f"New commitment {row['id']}: {text}" + (f" (to {who})" if who else "") + (f", due {due}" if due else ""))
    return row


def _close(item_id: str, resolution: str, note: str, new: bool = False) -> dict:
    """Close only with a reason a person can read later."""
    if resolution not in RESOLUTIONS:
        raise LedgerError(f"resolution must be one of {RESOLUTIONS}")
    if len(note.strip()) < 5:
        raise LedgerError("closing a commitment needs a short note: what happened")
    rows = _all()
    for r in rows:
        if r["id"] == item_id:
            if r["status"] != "open":
                raise LedgerError(f"{item_id} is already {r['status']}")
            r["status"] = resolution
            r["closed"] = now_iso()
            r["note"] = note.strip()
            write_json(FILE, rows, new)
            append_audit("ledger_close", id=item_id, resolution=resolution, note=note)
            journal(f"Closed {item_id} as {resolution}: {note}")
            return r
    raise LedgerError(f"no commitment {item_id}")


def _touch(item_id: str, event: str) -> None:
    rows = _all()
    for r in rows:
        if r["id"] == item_id:
            r.setdefault("history", []).append({"ts": now_iso(), "event": event})
            write_json(FILE, rows)
            return


def days_overdue(row: dict, today: date | None = None) -> int:
    if not row.get("due"):
        return 0
    today = today or date.today()
    try:
        d = datetime.fromisoformat(row["due"][:10]).date()
    except ValueError:
        return 0
    return max(0, (today - d).days)


def direction(row: dict) -> str:
    return row.get("direction") or "i_owe"


def open_sorted(today: date | None = None, which: str | None = None) -> list[dict[str, Any]]:
    """Overdue first, then by due date, then oldest. which: 'i_owe', 'owed_to_me' or None for both."""
    rows = [r for r in items("open") if which is None or direction(r) == which]
    return sorted(rows, key=lambda r: (-days_overdue(r, today), r.get("due") or "9999", r["created"]))


def add(*a, **k) -> dict:
    with locked():
        return _add(*a, **k)


def close(*a, **k) -> dict:
    from . import money
    with locked():
        row = _close(*a, **k)
        money.settle(row)  # her payment arrived: the invoice is paid, not just the promise kept
        return row


def move(item_id: str, due: str, event: str) -> None:
    """A new date the owner has told the other person about. The old one stays in the history."""
    with locked():
        rows = _all()
        for r in rows:
            if r["id"] == item_id and r["status"] == "open" and r.get("due") != due:
                r.setdefault("history", []).append({"ts": now_iso(), "event": f"{event}: {due} (was {r.get('due')})"})
                r["due"] = due
                write_json(FILE, rows)
                journal(f"'{r['text']}' moved to {due}: {event}")


_PRICE = re.compile(r"\b(quote|estimate|proposal)\b", re.I)
_FILLER = {"i", "ll", "will", "you", "by", "on", "to", "it", "for", "with", "and", "of", "send", "have", "get", "alex"}


def promised_in_reply(text: str, *, who: str, contact: str, due: str, source: str, quote: str) -> dict:
    """A day the owner gave in an email that went out. When it's the promise already on the list in other words
    ("the revised quote" for "Send Maria the revised quote with quartz"), that row gets the new day."""
    words = _without_parties(text, who) - _FILLER
    with locked():
        near = []
        for r in items("open"):
            if direction(r) == "i_owe" and (r.get("contact") or "").lower() == contact.lower():
                has = _without_parties(r["text"], who) - _FILLER
                if _PRICE.search(text) and _PRICE.search(r["text"]):
                    near.append(r)  # they are waiting for one quote; how it's called differs
                elif len(words & has) >= 2 and len(words & has) >= 0.6 * min(len(words), len(has)):
                    near.append(r)
        if len(near) == 1:
            move(near[0]["id"], due, "you told them a day")
            return get(near[0]["id"])
        return add(text[:1].upper() + text[1:], who=who, contact=contact, due=due, source=source,
                   origin="reply", quote=quote)


def touch(*a, **k) -> None:
    with locked():
        return _touch(*a, **k)

