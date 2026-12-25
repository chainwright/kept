"""Is this letter still true today?

A draft waits for Alex's Yes for a minute or for four days, and the world goes on: the Friday it offers passes, another
client takes the time, the invoice is paid, the person writes again or hires somebody else, "it will arrive today" was
yesterday. Every draft was checked on the day it was written; this checks it on the day it is sent. Code only, no model.

Asked at the moment of Yes (approvals), every morning and after every hourly sort. A draft that is no longer true is never
sent: it is marked replaced, with the reason, and whoever wrote it writes it again from today's facts.
"""
from __future__ import annotations

import re
from datetime import date, datetime

from .store import journal, local_day, locked, now_iso, read_json, write_json
from .validators import dates_in, plain, resolve_when

LETTERS = "letters.json"   # {address: [ids of their letters, oldest first]}: what Kept has heard, without asking the mailbox again
_WHEN = re.compile(r"\b(today|tonight|tomorrow|(?:the )?end of (?:the )?week|this week|next week|(?:next )?(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b"
                   r"(?!,? (?:the )?(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? )?\d)", re.I)


def heard(m: dict) -> None:
    from .agent import sender
    with locked():
        rows = read_json(LETTERS, {})
        ids = rows.setdefault(sender(m)[1], [])
        if m["id"] not in ids:
            ids.append(m["id"])
            del ids[:-50]
            write_json(LETTERS, rows)


def look() -> None:
    """Note who has written since the last hourly sort. Reads the mailbox, asks no model. A mailbox that doesn't answer
    doesn't hold Alex's Yes back: the letter goes by what Kept already knows."""
    from .store import append_audit
    from .tools import mail
    try:
        seen = set(read_json("seen_mail.json", []))
        for m in mail.inbox(20, fresh=True):
            if m["id"] not in seen:
                heard(m)
    except Exception as e:
        append_audit("mailbox_unread", error=f"{type(e).__name__}: {e}"[:200])


def letters(addr: str) -> list[str]:
    return read_json(LETTERS, {}).get((addr or "").lower(), [])


def last_letter(addr: str) -> str:
    return (letters(addr) or [""])[-1]


def answers(a: dict, m: dict, addr: str) -> bool:
    """Is this letter from Alex an answer to m? Only one written knowing about m is: a reply to Monday's email that went
    out on Thursday doesn't answer Wednesday's."""
    if not a.get("answers"):
        return False
    if a["answers"] == m["id"]:
        return True
    ids = letters(addr)
    return m["id"] in ids and a.get("letter") in ids and ids.index(a["letter"]) >= ids.index(m["id"])


def _day(d: date) -> str:
    return f"{d:%A}, {d:%b} {d.day}"


def _slot_gone(s: dict, to: str, today: date) -> str | None:
    from . import schedule
    d = date.fromisoformat(s["date"])
    at = f"{_day(d)} at {schedule.clock(s['time'])}"
    if d <= today:
        return f"it offers {at}, and that has passed" if d < today else f"it offers {at}, and that is today"
    for e in schedule._busy(d):
        if e.get("all_day_visits_off"):
            return f"it offers {at}, and you have closed that day for visits"
        if e.get("time") and schedule._hm(e["time"]) == schedule._hm(s["time"]) and (e.get("contact") or "").lower() != to:
            return f"it offers {at}, and {e.get('who') or 'someone else'} has that time now"
    return None


def why_not(a: dict) -> str | None:
    """What has changed since this was drafted that makes it wrong to send now, Yes or not."""
    from . import ledger, money, schedule
    args, today = a["args"], date.today()
    inv = None
    if args.get("invoice"):
        inv = next((i for i in money.load()["invoices"] if str(i["number"]) == str(args["invoice"])), None)
        if inv and inv.get("paid_on"):
            return f"invoice #{inv['number']} was paid on {inv['paid_on']}"
    row = next((r for r in ledger.items() if r["id"] == a.get("ledger_id")), None)
    if row and row["status"] != "open":
        return f"'{row['text']}' is already closed ({row['status']}: {row.get('note', '')})"
    if a["kind"] == "close_lead" and last_letter(args["contact"]) != args["letter"]:
        return "they have written since"
    if a["kind"] != "send_email":
        return None
    to, body = str(args.get("to", "")).lower(), plain(args.get("body", ""))
    was = date.fromisoformat(local_day(a["created"]))
    if inv:
        said = money.promised_day(inv)
        if said and said >= today:
            return f"they said they would pay invoice #{inv['number']} by {_day(said)}"
        step = money.step_for((today - datetime.fromisoformat(inv["due"][:10]).date()).days)
        if step and args.get("step") and step[0] != args["step"]:
            return f"invoice #{inv['number']} is at the {step[0]} step now"
    elif "letter" in a and last_letter(to) != a["letter"]:
        return "they have written since"
    if args.get("offer_client") and any(not i.get("paid_on") and i["due"] < today.isoformat() and money.customer(i) == to for i in money.load()["invoices"]):
        return "they owe an overdue invoice now"
    about = a.get("about") or {}
    from .reply import _names_a_slot
    for s in about.get("slots") or []:
        if _names_a_slot(body, [s]) and (gone := _slot_gone(s, to, today)):
            return gone
    if b := about.get("booked"):
        if b["date"] < today.isoformat():
            return f"the visit it confirms was on {_day(date.fromisoformat(b['date']))}"
        if not any(e["date"] == b["date"] and schedule._hm(e.get("time") or "0:00") == schedule._hm(b["time"]) and (e.get("contact") or "").lower() == to
                   for e in schedule.load()["events"]):
            return "the visit it confirms is no longer in your calendar"
    if was == today:
        return None
    for due in [args.get("new_due")] + [p.get("due") for p in a.get("promises") or []]:
        if due and due[:10] < today.isoformat():
            return f"it gives {_day(date.fromisoformat(due[:10]))}, and that has passed"
    for d in dates_in(body, was):
        if was <= d < today:
            return f"it speaks of {_day(d)}, and that has passed"
    for w in _WHEN.findall(body):
        if resolve_when(w, was) != resolve_when(w, today):
            return f"it says '{w}', and it was written on {_day(was)}"
    if re.search(r"\b\d+ days? (?:overdue|late|past)\b", body, re.I):
        return f"it counts the days from {_day(was)}"
    return None


def drop(rows: list[dict], a: dict, why: str) -> None:
    a["status"], a["decided"], a["by"], a["note"] = "replaced", now_iso(), "kept", why
    if a.get("answers"):
        a["again"] = True   # their letter still has no answer


def refresh() -> list[str]:
    """Take back every waiting draft that is no longer true. Returns the letters that need their answer written again."""
    from . import approvals
    with locked():
        rows, out, changed = read_json(approvals.FILE, []), [], False
        for a in rows:
            if a["status"] == "pending" and (why := why_not(a)):
                drop(rows, a, why)
                journal(f"Took back '{a['summary']}': {why}")
                changed = True
            if a["status"] == "replaced" and a.pop("again", None):
                out.append(a["answers"])
                changed = True
        if changed:
            write_json(approvals.FILE, rows)
    return out
