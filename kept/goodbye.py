"""They hired somebody else.

"We went with someone else" used to reach Alex as one more email, while the measuring visit stayed in the calendar and the
drawings stayed on the list: Kept would have written "it will arrive today" and Alex would have driven there. Code notices it.
From that letter on nothing goes to them unasked, except about money they owe, and Alex gets one question: take the visit off
and close what is open? Kept never cancels by itself: "we went with another handle" is a customer, and a customer stood up is
worse than a wasted drive. A No means Kept misread them, and everything goes on as before.
"""
from __future__ import annotations

import re

from . import approvals, ledger, schedule
from .followups import SAID_NO
from .store import journal, locked, read_json, write_json
from .validators import own_words


def turned_down(m: dict) -> bool:
    """A plain no. With a question in it ("...but could you fix a hinge?") it is still a conversation."""
    said = own_words(m["body"])
    return bool(SAID_NO.search(said)) and "?" not in said


def declined(addr: str) -> dict | None:
    """Their letter, if the last thing they wrote is a no, they have no signed agreement, and Alex hasn't said it isn't one."""
    from .agent import sender
    from .scope import contract_for
    from .tools import mail
    addr = (addr or "").lower()
    theirs = [m for m in mail.inbox(200) if sender(m)[1] == addr]
    if not theirs or not turned_down(theirs[-1]) or contract_for(addr):
        return None
    if any(a["kind"] == "close_lead" and a["status"] == "rejected" and a["args"].get("letter") == theirs[-1]["id"] for a in approvals.recent(10000)):
        return None
    return theirs[-1]


def _about_money(r: dict) -> bool:
    return bool(re.search(r"\binvoice\b|\bpays?\b|\bpayment\b", r["text"], re.I)) and ledger.direction(r) == "owed_to_me"


def ask() -> list[dict]:
    """One question for each person who said no and still has a visit or an open promise. No model."""
    from .agent import sender
    from .tools import mail, notify
    asked = []
    for addr in {sender(m)[1] for m in mail.inbox(200) if turned_down(m)}:
        m = declined(addr)
        if not m or any(a["kind"] == "close_lead" and a["args"].get("letter") == m["id"] and a["status"] != "replaced" for a in approvals.recent(10000)):
            continue
        visits = [e for e in schedule.upcoming(365) if e.get("kind") == "visit" and (e.get("contact") or "").lower() == addr]
        rows = [r for r in ledger.items("open") if (r.get("contact") or "").lower() == addr and not _about_money(r) and r.get("origin") != "calendar"]
        if not visits and not rows:
            continue
        who = sender(m)[0]
        said = next((s.strip() for s in re.split(r"(?<=[.!])\s+|\n+", m["body"]) if SAID_NO.search(s)), m["subject"])
        what = [f"the visit on {schedule.label(e)}" for e in visits] + [f"\"{r['text']}\"" for r in rows]
        req = approvals.propose(
            "close_lead", {"contact": addr, "who": who, "letter": m["id"], "quote": said[:200], "closes": what,
                           "visits": [e["id"] for e in visits], "promises": [r["id"] for r in rows]},
            summary=f"{who} hired someone else: " + ("take their visit off your calendar" if visits else "close what you promised them"),
            why=f"They wrote: \"{said[:160]}\"", checks=["their own words", "nothing is sent to them", "money they owe stays open"])
        if req:
            notify.ask(req)
            asked.append(req)
    return asked


@approvals.action("close_lead", needs_approval=True)
def close_lead(args: dict) -> str:
    note = f"they hired someone else: \"{args['quote'][:80]}\""
    with locked():
        cal = read_json(schedule.FILE, {"events": []})
        gone = [e for e in cal["events"] if e.get("id") in args["visits"]]
        cal["events"] = [e for e in cal["events"] if e not in gone]
        cal.get("offered", {}).pop(args["contact"], None)
        write_json(schedule.FILE, cal)
        for r in ledger.items("open"):
            visit = (r.get("contact") or "").lower() == args["contact"] and re.search(r"\bvisit\b", r["text"], re.I) and r.get("due") in [e["date"] for e in gone]
            if r["id"] in args["promises"] or visit:
                ledger.close(r["id"], "dropped", note)
    journal(f"Closed {args['who']}: {note}")
    return f"Closed: {', '.join(args['closes'])}. Nothing was sent."
