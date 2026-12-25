"""Alex's week: job-site days and measuring visits.

Visit times come from the owner's notes ("weekdays at 16:30 and 17:30, Saturdays at 10:00..."),
busy days from the calendar file. Code picks the free slots; a model never invents a time. When a
client answers with one of the slots they were offered, code matches it and books it.
"""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timedelta

from .store import journal, locked, now_iso, read_json, read_notes, write_json
from .validators import dates_in, own_words

FILE = "calendar.json"
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def load() -> dict:
    return read_json(FILE, {"events": [], "offered": {}})


def visit_times() -> dict[str, list[str]]:
    """{'weekday': ['16:30', '17:30'], 'saturday': [...]} from notes.md."""
    line = next((l for l in read_notes().splitlines() if l.lower().lstrip("- ").startswith("measuring visits:")), "")
    out = {"weekday": [], "saturday": [], "sunday": []}
    for part in re.split(r",\s*(?=[A-Z][a-z]+days?\b)|;", line.split(":", 1)[-1]):
        times = re.findall(r"\b(\d{1,2}:\d{2})\b", part)
        p = part.lower()
        if "weekday" in p:
            out["weekday"] += times
        elif "saturday" in p:
            out["saturday"] += times
        elif "sunday" in p and "never" not in p:
            out["sunday"] += times
    return out


def clock(hhmm: str) -> str:
    hh, mm = (int(x) for x in hhmm.split(":"))
    return f"{hh - 12 if hh > 12 else hh}:{mm:02d} {'pm' if hh >= 12 else 'am'}"


def label(e: dict) -> str:
    """A visit as people say it: 'Friday, Jan 8 at 4:30 pm'."""
    d = date.fromisoformat(e["date"])
    return f"{d:%A}, {d:%b} {d.day} at {clock(e['time'])}"


def _hm(t: str) -> str:
    """"9:30" and "09:30" are one time."""
    hh, mm = t.split(":")
    return f"{int(hh):02d}:{mm}"


def _busy(day: date) -> list[dict]:
    return [e for e in load()["events"] if e["date"] == day.isoformat()]


def free_slots(n: int = 3, start: date | None = None, horizon: int = 10) -> list[dict]:
    """The next n free visit slots, at most one a day so the client gets a real choice."""
    start = start or date.today() + timedelta(days=1)
    rules = visit_times()
    out = []
    for i in range(horizon):
        d = start + timedelta(days=i)
        times = rules["saturday"] if d.weekday() == 5 else rules["sunday"] if d.weekday() == 6 else rules["weekday"]
        taken = {_hm(e["time"]) for e in _busy(d) if e.get("time")}
        if any(e.get("all_day_visits_off") for e in _busy(d)):
            continue
        free = [t for t in times if _hm(t) not in taken]
        if free:
            out.append({"date": d.isoformat(), "time": free[0], "label": f"{d:%A}, {d:%b} {d.day} at {clock(free[0])}"})
        if len(out) >= n:
            break
    return out


def offer(addr: str, slots: list[dict]) -> None:
    """Times this person may answer with. Earlier offers still count until their day comes: a newer draft may never be
    sent, and the letter they hold names the older ones."""
    if not slots:
        return   # nothing new is offered; what they were offered before stands
    with locked():
        cal = load()
        old = cal.setdefault("offered", {}).get(addr.lower()) or []
        new = {(s["date"], _hm(s["time"])) for s in slots}
        cal["offered"][addr.lower()] = slots + [s for s in old if (s["date"], _hm(s["time"])) not in new and s["date"] > date.today().isoformat()]
        write_json(FILE, cal)


def match_pick(addr: str, text: str, written: date | None = None) -> dict | None:
    """Which offered slot did they pick? Code reads the weekday and the time; anything vaguer stays unbooked.
    written: the day of a letter read late, whose "Monday" is the Monday after it, not the one after today."""
    offered = load().get("offered", {}).get(addr.lower()) or []
    t = own_words(text).lower().replace("\u2019", "'")
    hits = []
    for s in offered:
        d = datetime.fromisoformat(s["date"]).date()
        names = (WEEKDAYS[d.weekday()], f"{d:%b} {d.day}".lower(), f"{d:%B} {d.day}".lower())
        # the day has to be named in a clause that doesn't turn it down: "Wednesday doesn't work" is a no
        clauses = [c for c in _clauses(t) if any(re.search(rf"\b{n}(?!\d)", c) for n in names)  # "Jan 1" is not in "Jan 14"
                   and not _another_day(c, d, names) and not (written and (d - written).days > 7 and not any(n in c for n in names[1:]))]
        if clauses and not all(_declines(c) for c in clauses):
            yes = [c for c in clauses if not _declines(c)]
            hits.append((any(re.search(rf"\b{n}(?!\d)", c) for n in names[1:] for c in yes), any(_time_named(c, s["time"]) for c in yes), s))
    if any(h[0] for h in hits):   # "Thursday, Jan 14" is that Thursday, not every Thursday they were offered
        hits = [h for h in hits if h[0]]
    if not hits:
        return None
    hits.sort(key=lambda x: not x[1])
    return hits[0][2] if (hits[0][1] or len(hits) == 1) else None


def _another_day(clause: str, d: date, names: tuple) -> bool:
    """"Monday, May 10" is not Monday the 17th, though both are Mondays: a date they name has to be this one."""
    if any(re.search(rf"\b{n}(?!\d)", clause) for n in names[1:]):
        return False
    said = [int(x) for x in re.findall(r"\b(\d{1,2})(?:st|nd|rd|th)\b", clause)]
    return bool(dates_in(clause, d)) or bool(said and d.day not in said)


DECLINE = re.compile(r"\b(not|no|never|can't|cannot|can not|won't|couldn't|wouldn't|doesn't|don't|isn't|unable|"
                     r"busy|away|out of town|tied up|other time|another time|unfortunately|sadly)\b")


def _clauses(t: str) -> list[str]:
    """Split on sentence ends and on "but" and ";" so "Wednesday is out, but Thursday works" is two clauses."""
    return [c.strip() for c in re.split(r"[.!?;\n]+|,?\s+\b(?:but|although|though)\b\s+", t) if c and c.strip()]


def _declines(clause: str) -> bool:
    # "no problem" / "no worries" are a yes
    return bool(DECLINE.search(re.sub(r"\bno (?:problem|worries)\b", "", clause)))


def _time_named(t: str, hhmm: str) -> bool:
    hh, mm = (int(x) for x in hhmm.split(":"))
    h12 = hh - 12 if hh > 12 else hh
    suffix = "pm" if hh >= 12 else "am"
    if any(re.search(rf"(?<!\d){x}(?!\d)", t) for x in (hhmm, f"{h12}:{mm:02d}")):
        return True
    return mm == 0 and bool(re.search(rf"\b{h12}\s*{suffix}\b", t))


def _repair(x: dict) -> bool:
    """A repair and a measuring visit are two errands. "visit" and "measuring visit" are one: which of the two words is
    used depends on how the model read that email."""
    return "repair" in (x.get("for") or "").lower()


def book(slot: dict, who: str, addr: str, what: str) -> dict | None:
    """Book it, or None when it can't be: the same times are offered to several clients, and between the offer and
    the answer another client may have taken this one, the day may have passed, or the owner may have closed it."""
    with locked():
        cal = load()
        if slot["date"] < date.today().isoformat():
            return None
        for e in _busy(date.fromisoformat(slot["date"])):
            if e.get("all_day_visits_off"):
                return None
            if e.get("time") and _hm(e["time"]) == _hm(slot["time"]):
                # the same client saying yes again already has it
                return e if (e.get("contact") or "").lower() == addr.lower() else None
        # a second pick for the same thing is a change of mind, not a second visit: Alex would drive to both
        old = next((e for e in cal["events"] if e.get("kind") == "visit" and (e.get("contact") or "").lower() == addr.lower()
                    and e["date"] >= date.today().isoformat() and _repair(e) == _repair(slot)), None)
        if old:
            cal["events"].remove(old)
        ev = {"id": uuid.uuid4().hex[:8], "date": slot["date"], "time": slot["time"], "kind": "visit",
              "who": who, "contact": addr.lower(), "what": what, "booked": now_iso(), "for": slot.get("for", "")}
        if old:
            was = date.fromisoformat(old["date"])
            ev["moved_from"] = f"{was:%A}, {was:%b} {was.day} at {clock(old['time'])}"
        cal["events"].append(ev)
        cal.get("offered", {}).pop(addr.lower(), None)
        write_json(FILE, cal)
    journal(f"Booked a measuring visit: {who}, {slot['label']} ({what})")
    from . import ledger
    if old:
        for r in ledger.items("open"):
            # Alex's own row and theirs ("Dana attends the visit on Monday")
            if re.search(r"\bvisit\b", r["text"], re.I) and (r.get("contact") or "").lower() == addr.lower() and r.get("due") == old["date"]:
                ledger.close(r["id"], "dropped", f"they picked another time: {slot['label']}")
    ledger.add(f"Measuring visit at {who.split(' ')[0]}'s kitchen, {slot['time']}", who=who, contact=addr,
               due=slot["date"], origin="calendar", direction="i_owe", quote=slot["label"])
    return ev


def upcoming(days: int = 14) -> list[dict]:
    today = date.today().isoformat()
    end = (date.today() + timedelta(days=days)).isoformat()
    return sorted([e for e in load()["events"] if today <= e["date"] <= end], key=lambda e: (e["date"], e.get("time", "")))
