"""Propose, verify, or abstain.

The model proposes; plain code decides whether the proposal is fit to use.
Nothing here asks a model for its opinion of itself. If a check fails, Kept
does not act. It records the reason and tells the owner what it could not verify.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Iterable


@dataclass
class Verdict:
    ok: bool
    problems: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return self.ok

    def add(self, problem: str) -> None:
        self.ok = False
        self.problems.append(problem)

    def merge(self, other: "Verdict") -> "Verdict":
        for p in other.problems:
            self.add(p)
        return self


def shape(obj: Any, required: dict[str, type]) -> Verdict:
    """Required keys are present and have the expected type."""
    v = Verdict(True)
    if not isinstance(obj, dict):
        v.add(f"expected an object, got {type(obj).__name__}")
        return v
    for key, typ in required.items():
        if key not in obj:
            v.add(f"missing field '{key}'")
        elif not isinstance(obj[key], typ):
            v.add(f"field '{key}' should be {typ.__name__}, got {type(obj[key]).__name__}")
    return v


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[“”\"'’‘]", "", s)).strip().lower()


def source_id(raw, sources: dict) -> str:
    """The id a model cited, as Kept stored it: models write '[web:1a2b]', '<web:1a2b>', '1a2b' or 'WEB:1A2B'."""
    sid = str(raw or "").strip().strip("[]<>").strip()
    for cand in (sid, f"web:{sid}", sid.lower(), f"web:{sid.lower()}"):
        if cand in sources:
            return cand
    return sid


def grounded(claims: Iterable[dict], sources: dict[str, str]) -> Verdict:
    """Every claim must point at a source we actually fetched, and quote it.

    claims:  [{"text": ..., "source": "<source id>", "quote": "<exact words from it>"}]
    sources: {"<source id>": "<full text we fetched>"}
    The quote has to appear in the source text (whitespace and quote marks aside).
    That one rule kills most invented facts: a model can't quote a page it never saw.
    """
    v = Verdict(True)
    for i, c in enumerate(claims):
        # models write "[web:1a2b]" when the listing showed the id in brackets; same source
        sid, quote = source_id(c.get("source"), sources), str(c.get("quote", ""))
        if sid not in sources:
            v.add(f"claim {i + 1} cites '{sid}', which Kept never fetched")
            continue
        if len(_norm(quote)) < 12:
            v.add(f"claim {i + 1} has no usable quote from its source")
            continue
        # a quote may skip words with "..." (two places on one page); then every piece must be on the page
        page = _norm(sources[sid])
        pieces = [p for p in (_norm(x) for x in re.split(r"\.\.\.|…", quote)) if len(p) >= 8]
        if not pieces or any(p not in page for p in pieces):
            v.add(f"claim {i + 1}: the quoted words are not in source '{sid}'")
    return v


_PLACEHOLDER = re.compile(r"\[(?:name|company|date|your name|insert[^\]]*)\]|\{\{.*?\}\}|lorem ipsum|TODO", re.I)


def sendable_text(text: str, *, max_chars: int = 1500, must_mention: Iterable[str] = ()) -> Verdict:
    """A message a human will receive: no template holes, sane length, right person."""
    v = Verdict(True)
    t = text.strip()
    if not t:
        v.add("the draft is empty")
        return v
    if len(t) > max_chars:
        v.add(f"the draft is {len(t)} characters; the limit is {max_chars}")
    m = _PLACEHOLDER.search(t)
    if m:
        v.add(f"the draft still has a template hole: '{m.group(0)}'")
    for word in must_mention:
        if word and word.lower() not in t.lower():
            v.add(f"the draft never mentions '{word}'")
    return v


def plausible_due(value: str | None, *, today: date | None = None, horizon_days: int = 400) -> Verdict:
    """A due date the model extracted must parse and be within a sane window."""
    v = Verdict(True)
    if value in (None, "", "none"):
        return v
    today = today or date.today()
    try:
        d = datetime.fromisoformat(str(value)[:10]).date()
    except ValueError:
        v.add(f"due date '{value}' is not a date")
        return v
    if d < today - timedelta(days=60):
        v.add(f"due date {d} is long past; probably misread")
    if d > today + timedelta(days=horizon_days):
        v.add(f"due date {d} is more than {horizon_days} days away; probably misread")
    return v


def one_of(value: Any, allowed: Iterable[str], field_name: str) -> Verdict:
    v = Verdict(True)
    allowed = list(allowed)
    if value not in allowed:
        v.add(f"{field_name} '{value}' is not one of {allowed}")
    return v


_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                       "nov", "dec"], start=1)}


_ODD_SPACES = re.compile(r"[\u00a0\u2000-\u200b\u202f\u205f\u3000]")


def plain(text: str) -> str:
    """Models write 'October\u202f23' and '5:30\u00a0pm'; every check reads ordinary spaces."""
    return _ODD_SPACES.sub(" ", text or "")


def near_day(month: int, day: int, today: date) -> date:
    """A day written without its year is the nearest one: "January 4" said on December 29 is next week, not last
    January, and "December 20" said on January 3 was two weeks ago. Raises ValueError when no such day exists."""
    days = []
    for y in (today.year - 1, today.year, today.year + 1):
        try:
            days.append(date(y, month, day))
        except ValueError:  # February 29
            pass
    if not days:
        raise ValueError(f"no day {month}/{day}")
    return min(days, key=lambda d: abs((d - today).days))


_OUTLOOK = re.compile(r"^[ \t]*(?:-{2,}\s*Original Message\s*-{2,}|_{10,}\s*From:|From:[^\n]*\n\s*(?:Sent|Date):)", re.I | re.M)
_WROTE = re.compile(r"^(?!>)[^\n]*\b20\d\d\b[^\n]*(?:\n(?!>)[^\n]+)?:[ \t]*\n+(?=[ \t]*>)", re.M)   # "On Fri, Dec 25, 2026 ... wrote:"


def own_words(text: str) -> str:
    """What this person wrote, without the older letters quoted around it. A reply carries Alex's own letter along:
    "Tuesday works" came with "Monday, Tuesday or Wednesday" below it, and Monday was booked. A letter that is nothing
    but a quote stays as it is."""
    text = text or ""
    m = _OUTLOOK.search(text)   # everything under this header is older
    mine = text[:m.start()] if m and text[:m.start()].strip() else text
    mine = "\n".join(x for x in _WROTE.sub("\n", mine).splitlines() if not x.lstrip().startswith(">"))
    return mine.strip() or text.strip()


def dates_in(text: str, today: date) -> list[date]:
    text = plain(text)
    found = []
    for y, m, d in re.findall(r"\b(20\d\d)-(\d\d)-(\d\d)\b", text):
        try:
            found.append(date(int(y), int(m), int(d)))
        except ValueError:
            pass
    # whole month names or their abbreviations only: Spanish "martes 27" is a Tuesday, not March 27
    for mon, d in re.findall(r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
                             r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.? (\d{1,2})\b", text, re.I):
        try:
            found.append(near_day(_MONTHS[mon.lower()[:3]], int(d), today))
        except ValueError:
            pass
    return found


def honest_email(text: str, *, recipient_first: str, owner_first: str, today: date | None = None,
                 allowed_dates: set | None = None) -> Verdict:
    """Catches the mistakes we saw in live runs: greeting the owner instead of the client,
    and promising a date that has already passed."""
    today = today or date.today()
    v = Verdict(True)
    first_line = text.strip().splitlines()[0] if text.strip() else ""
    # the greeting is the opening clause ("Hi Maria,"), not a one-line email's sign-off ("Thanks, Alex")
    greeting = re.split(r"[,!:\u2014\-]", first_line, maxsplit=1)[0][:40]
    if owner_first and re.search(rf"\b{re.escape(owner_first)}\b", greeting, re.I) and \
            owner_first.lower() != recipient_first.lower():
        v.add(f"the greeting addresses {owner_first}, the sender, instead of {recipient_first}")
    if recipient_first and recipient_first.lower() not in text.lower():
        v.add(f"the draft never mentions '{recipient_first}'")
    past = [d for d in dates_in(text, today) if d < today and d not in (allowed_dates or set())]
    if past:
        v.add(f"the draft mentions {past[0].isoformat()}, which has already passed")
    # every email goes through here, so the calendar checks live here too (15 Dec: a payment reminder asked
    # for payment by "Friday, December 20", a Sunday; only replies and scope emails checked weekdays)
    for w in wrong_weekdays(text, today):
        v.add(f"the draft gets a weekday wrong: {w}")
    if iso_dates(text):
        v.add(f"write dates the way people do (e.g. 'Monday, Oct 26'), not {iso_dates(text)[0]}")
    return v


_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def resolve_when(words: str, today: date) -> date | None:
    """Turn 'by Friday', 'tomorrow', 'end of the week', 'next week', 'Oct 30' into a date.
    Models are unreliable at calendar arithmetic (live run: 'Friday' -> a Tuesday), so code does it."""
    w = (words or "").lower()
    if not w.strip():
        return None
    if "today" in w or "tonight" in w or "end of day" in w or "eod" in w:
        return today
    if "tomorrow" in w:
        return today + timedelta(days=1)
    # a written date wins over the weekday next to it: "Thursday, December 17" said on Dec 3 is the 17th,
    # not the coming Thursday (16 Dec live check: the weekday branch moved it a week early)
    hits = dates_in(w, today) + _numeric_dates(w, today)
    if hits:
        d = hits[0]
        return d if d >= today - timedelta(days=60) else d.replace(year=d.year + 1)
    day_n = re.search(r"\b(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)\b", w)
    if day_n and 1 <= int(day_n.group(1)) <= 31:
        # "Monday the 21st": the next 21st, preferring one that falls on the named weekday
        n, named = int(day_n.group(1)), [i for i, name in enumerate(_WEEKDAYS) if re.search(rf"\b{name}\b", w)]
        days = [today + timedelta(days=k) for k in range(0, 93)]
        cands = [d for d in days if d.day == n]
        match = [d for d in cands if d.weekday() in named]
        if match or cands:
            return (match or cands)[0]
    nxt = "next week" in w or ("next" in w and any(d in w for d in _WEEKDAYS))
    for i, name in enumerate(_WEEKDAYS):
        if re.search(rf"\b{name}\b", w):
            ahead = (i - today.weekday()) % 7 or 7
            d = today + timedelta(days=ahead)
            if "next" in w and ahead < 7 and today.weekday() < i:
                d += timedelta(days=7)  # "next Friday" said on a Tuesday means the Friday after this one
            return d
    if "end of the week" in w or "end of week" in w or "this week" in w:
        return today + timedelta(days=(4 - today.weekday()) % 7)
    if nxt:  # "next week": the Friday of next week, the latest day it can still mean
        return today + timedelta(days=(7 - today.weekday())) + timedelta(days=4)
    return None


def _numeric_dates(words: str, today: date) -> list[date]:
    """'12/22' in a promise's time words, read the US way (month/day)."""
    out = []
    for m, d in re.findall(r"\b(\d{1,2})/(\d{1,2})\b", words or ""):
        try:
            out.append(near_day(int(m), int(d), today))
        except ValueError:
            pass
    return out


_NUM = r"\d{1,3}(?:[ ,\u00a0\u202f]\d{3})+(?:\.\d\d)?|\d+(?:\.\d\d)?"
_DOLLARS = re.compile(rf"\$\s?({_NUM})|({_NUM})\s?(?:\$|USD\b|dollars?\b|долл)", re.I)


def dollar_amounts(text: str) -> set[int]:
    """Every dollar figure in a text, written the way people write them in any language:
    "$4,500", "$4 500", "4 500 $", "4500 USD". Used to make sure a draft names no price
    that didn't come from the owner's records."""
    out = set()
    for a, b in _DOLLARS.findall(text or ""):
        raw = re.sub(r"[ ,\u00a0\u202f]", "", a or b)
        try:
            out.add(int(round(float(raw))))
        except ValueError:
            pass
    return out


_STOP = {"es": r"\b(el|la|los|las|que|para|con|por|una|gracias|hola|usted|cocina)\b",
         "fr": r"\b(le|la|les|des|que|pour|avec|une|merci|bonjour|vous|cuisine|est)\b",
         "de": r"\b(der|die|das|und|ist|nicht|mit|für|danke|hallo|ihre|küche)\b",
         "pt": r"\b(o|os|que|para|com|uma|obrigad[oa]|olá|você|cozinha)\b",
         "en": r"\b(the|and|you|your|for|with|is|are|to|of|thanks|hi)\b"}


def language_of(text: str) -> str:
    """A rough guess, enough to notice a reply in English to a client who wrote in French."""
    t = text or ""
    cyr = len(re.findall(r"[а-яёіїєґ]", t, re.I))
    lat = len(re.findall(r"[a-z]", t, re.I))
    if cyr > lat:
        return "uk" if re.search(r"[іїєґ]", t, re.I) else "ru"
    scores = {k: len(re.findall(rx, t, re.I)) for k, rx in _STOP.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] >= 2 else "en"


_WD = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_TIME_NAMED = re.compile(r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday),?\s+(?:[a-z]{3,9}\.?\s+\d{1,2},?\s+)?"
                         r"(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", re.I)


def times_not_offered(body: str, slots: list[dict]) -> list[str]:
    """Visit times the reply names that aren't among the ones Alex's calendar offered."""
    offered = set()
    for s in slots or []:
        d = date.fromisoformat(s["date"])
        offered.add((_WD[d.weekday()], s["time"]))
    bad = []
    for wd, hh, mm, ap in _TIME_NAMED.findall(plain(body)):
        h = int(hh) % 12 + (12 if ap.lower() == "pm" else 0)
        if (wd.lower(), f"{h:02d}:{int(mm or 0):02d}") not in offered:
            bad.append(f"{wd} {hh}:{mm or '00'} {ap}")
    return bad


_MONTH_N = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_WD_DATE = re.compile(r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday),?\s+(?:the\s+)?"
                      r"(?:(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})|(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?"
                      r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*|(20\d\d-\d\d-\d\d))", re.I)


def wrong_weekdays(text: str, today: date) -> list[str]:
    """'Sunday, Oct 26' when Oct 26 is a Monday. Models guess weekdays; code knows them."""
    bad = []
    for m in _WD_DATE.finditer(plain(text)):
        wd = m.group(1).lower()
        try:
            if m.group(6):
                d = date.fromisoformat(m.group(6))
            else:
                mon = (m.group(2) or m.group(5)).lower()[:3]
                d = near_day(_MONTH_N[mon], int(m.group(3) or m.group(4)), today)
        except ValueError:
            continue
        if d.strftime("%A").lower() != wd:
            bad.append(f"{m.group(0)} (it's a {d:%A})")
    return bad


def iso_dates(text: str) -> list[str]:
    """'2026-10-26' in a letter to a person reads like a database; people write 'Monday, Oct 26'."""
    return re.findall(r"\b20\d\d-\d\d-\d\d\b", text or "")


def calendar_line(today: date, days: int = 14) -> str:
    """The next two weeks, spelled out, so a model never has to work out a weekday."""
    from datetime import timedelta
    return "; ".join(f"{d:%a %b} {d.day}" for d in (today + timedelta(days=i) for i in range(days)))
