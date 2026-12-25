"""Answering someone who just wrote: a draft reply that only says what Alex can stand behind.

Super writes the reply from facts code gathers (the thread so far, Alex's rates and hours, what
the signed agreement says, open promises both ways, unpaid invoices). Code then checks it:
the right name, no prices that didn't come from Alex's records, no dates that have passed, and
every promised date is run through "Before you send", so a reply never commits Alex to a day
history says Alex won't hit. The draft waits for Yes like everything else.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from . import approvals, estimate, ledger, money, precheck, schedule, still_true
from .agent import _abstain, _msgs, business, read_notes_owner, sender
from .llm import router
from .store import journal, locked, now_iso, read_json, read_notes
from .tools import mail, notify
from .validators import (Verdict, calendar_line, dates_in, dollar_amounts, honest_email, language_of, plain,
                         sendable_text, shape, times_not_offered)


def _rate() -> int | None:
    m = re.search(r"hourly rate:\s*\$?\s*(\d+)", read_notes(), re.I)
    return int(m.group(1)) if m else None


def _names_a_slot(body: str, slots: list[dict]) -> bool:
    """An offered time is named if its weekday is there (English), or its day of the month and its
    hour are (any language: "26 октября в 17:30")."""
    from datetime import date as _date
    from .validators import plain
    body = re.sub(r"\b(\d{1,2})\s?h\s?(\d{2})\b", r"\1:\2", plain(body))   # French "17 h 30" is 17:30
    low = body.lower()
    for s in slots:
        d = _date.fromisoformat(s["date"])
        hh, mm = (int(x) for x in s["time"].split(":"))
        h12 = hh - 12 if hh > 12 else hh
        if f"{d:%A}".lower() in low:
            return True
        if re.search(rf"\b{d.day}\b", body) and (s["time"] in body or f"{h12}:{mm:02d}" in body):
            return True
    return False


_DAY = (r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday|tomorrow|the end of|end of|"
        r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\.? \d{1,2})")
QUOTE_BY_DAY = re.compile(rf"\b(quote|estimate|price)\b[^.\n]{{0,60}}\b(by|before)\s+{_DAY}|\b(by|before)\s+{_DAY}[^.\n]{{0,60}}\b(quote|estimate)\b"
                          rf"|\b(quote|estimate)\b[^.\n]{{0,25}}\bon\s+{_DAY}", re.I)


def _sentence(p: dict, body: str) -> str:
    return next((s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", body) if p["quote"][:40].lower() in s.lower()), p["quote"])


def _gives_a_day(p: dict, body: str, today: date) -> bool:
    """"I'll send the quote by Tuesday" is a promise with a day. Offering visit times isn't ("I can come Monday or
    Tuesday"), and neither is the day the client has ("send the photos by Friday and I'll take a look")."""
    said = _sentence(p, body)
    mine = re.search(r"\b(?:(?:I|we)(?:(?:'|\u2019)ll| will| can (?:send|have|get|finish|deliver|bring))|"
                     r"you(?:(?:'|\u2019)ll| will) (?:have|get|receive)|(?:it|they)(?:(?:'|\u2019)ll| will) be)\b(.*)", said, re.I | re.S)
    if not mine or re.search(r"\b(visit|measure|measuring|come by|stop by|see you|which (?:time|day|one)|let me know)\b", said, re.I):
        return False
    lead = said[:mine.start()].strip()  # "Monday, November 2 I can send you the quote"
    return p["due"][:10] in {d.isoformat() for d in dates_in(mine.group(1) + (" " + lead if len(lead) < 30 else ""), today)} or \
        bool(p.get("when_words")) and p["when_words"].lower() in mine.group(1).lower()


def thread(addr: str) -> list[dict]:
    """Every message between Alex and this address: theirs, Alex's sent replies, drafts waiting."""
    addr = addr.lower()
    out = []
    for m in mail.inbox(500):
        if sender(m)[1] == addr:
            out.append({"dir": "in", "id": m["id"], "subject": m["subject"], "body": m["body"],
                        "ts": m.get("ts") or f"{m['date']}T08:00:00+00:00"})
    for a in approvals.recent(10000):
        if a["kind"] == "send_email" and a["args"].get("to", "").lower() == addr:
            state = {"pending": "draft", "done": "out", "approved": "out"}.get(a["status"], a["status"])
            out.append({"dir": state, "id": a["id"], "subject": a["args"].get("subject", ""),
                        "body": a["args"].get("body", ""), "ts": a.get("finished") or a["created"]})
    return sorted(out, key=lambda x: x["ts"])


def facts_about(addr: str, name: str, exclude_source: str = "") -> dict:
    """exclude_source: leave out promises read from the email being answered; otherwise the reply
    treats the client's own request as something Alex already agreed to."""
    addr = addr.lower()
    book = money.load()
    here = lambda r: (r.get("contact") or "").lower() == addr and (not exclude_source or r.get("source") != exclude_source)
    invs = [i for i in book["invoices"] if i["contact"].lower() == addr]
    today = date.today().isoformat()
    from .scope import contract_for
    return {
        "unpaid_invoices": [{"number": i["number"], "amount": i["amount"], "due": i["due"],
                             "overdue": i["due"] < today} for i in invs if not i.get("paid_on")],
        "pays_late_by_days": money.payment_habit(invs[-1], book).get("typical_days_late") if invs else None,
        "has_signed_agreement": bool(contract_for(addr)),
        "alex_owes_them": [r["text"] for r in ledger.open_sorted(which="i_owe") if here(r)],
        "they_owe_alex": [r["text"] for r in ledger.open_sorted(which="owed_to_me")
                          if here(r) and not money.paid_already(r, book)],
    }


def supersede(addr: str, newer: str) -> list[str]:
    """A newer email from the same person makes an unsent draft to them stale, and an answer to their letter goes before
    anything else to them. Mark it replaced (never deleted) so the one-message-per-person rule leaves room for the reply."""
    replaced = []
    with locked():
        rows = read_json(approvals.FILE, [])
        for a in rows:
            if a["status"] == "pending" and a["kind"] == "send_email" and a["args"].get("to", "").lower() == addr.lower():
                a["status"], a["decided"], a["by"] = "replaced", now_iso(), "kept"
                a["note"] = f"they wrote ({newer}); the reply to that goes first"
                replaced.append(a["id"])
        if replaced:
            from .store import write_json
            write_json(approvals.FILE, rows)
    return replaced


def _unanswered(addr: str, m: dict) -> list[dict]:
    """Their other letters that no answer has gone out to: this reply has to answer them too."""
    sent = [a for a in approvals.recent(10000) if a["status"] == "done" and a["kind"] == "send_email"
            and a["args"].get("to", "").lower() == addr]
    since = max((a.get("finished") or a["created"] for a in sent if "letter" not in a), default="")   # sent before letters were counted
    return [x for x in mail.inbox(200) if x["id"] != m["id"] and sender(x)[1] == addr and (x.get("ts") or x["date"]) > since
            and _age(x) <= FORGET_AFTER_DAYS and not any(still_true.answers(a, x, addr) for a in sent)]


def _unconfirmed(addr: str) -> dict | None:
    """A visit in the calendar that no letter to them has confirmed yet."""
    e = next((e for e in schedule.upcoming(60) if e.get("kind") == "visit" and (e.get("contact") or "").lower() == addr), None)
    if not e or any(t["dir"] == "out" and t["ts"] >= e.get("booked", "") and _names_a_slot(t["body"], [e]) for t in thread(addr)):
        return None
    return e


def draft_reply(m: dict, label: dict, scope_res: dict | None, web: dict | None = None,
                photo: dict | None = None, plan: dict | None = None, supersede_old: bool = True,
                memory: dict | None = None) -> dict:
    """Returns {"approval": ..., "held": ..., "dates": [...], "replaced": [...]}"""
    still_true.heard(m)
    name, addr = sender(m)
    first = name.split(" ")[0]
    owner = read_notes_owner()
    rate = _rate()
    facts = facts_about(addr, name, exclude_source=m["id"])
    scope_lines = []
    allowed = {rate} if rate else set()
    if rate:
        mh = re.search(r"(\d+)-hour minimum", read_notes(), re.I)
        allowed.add(rate * int(mh.group(1)) if mh else rate * 2)   # the minimum charge, from Alex's own notes
    for r in (scope_res or {}).get("requests", []):
        meaning = {"in_scope": "covered by the agreement, no extra charge, never quote a price for it",
                   "out_of_scope": "not in the agreement", "unclear": "the agreement doesn't settle it; Alex will check",
                   "already_promised": "Alex already promised this"}.get(r["verdict"], r["verdict"])
        if r.get("owes_quote"):
            meaning = "not in the agreement; Alex already promised a quote for it, so say the quote is coming, give no price and don't agree to the work"
        line = f"- '{r['request']}': {meaning}"
        if r.get("price"):
            line += f", price ${int(r['price'])} (computed from the hourly rate)"
            allowed.add(int(r["price"]))
        scope_lines.append(line)
    priced = [int(r["price"]) for r in (scope_res or {}).get("requests", []) if r.get("price")]
    if len(priced) > 1:
        allowed.add(sum(priced))
    allowed |= {int(i["amount"]) for i in facts["unpaid_invoices"]}
    # published prices in Alex's notes ("from $2,400", "$120 a month") are Alex's own words too
    allowed |= {int(x.replace(",", "")) for x in re.findall(r"\$([\d,]+)", read_notes().split("## Offers")[0])}
    leaving = (plan or {}).get("said_no")   # older questions and visit times don't matter to them any more
    also = [] if leaving else _unanswered(addr, m)
    booked = None if leaving else _unconfirmed(addr)
    if also:
        allowed |= {x for o in also for x in dollar_amounts(o["body"])}
        if est := estimate.last_for(addr):
            allowed |= {int(est[k]) for k in ("low", "high", "mid") if est.get(k)}
    from .intake import reply_rules
    rules_text, plan_amounts, must = reply_rules(plan or {})
    allowed |= plan_amounts
    allowed |= dollar_amounts(m["body"])   # their own numbers ("I'll only pay $500") may be repeated back to them
    if memory and memory.get("estimate"):
        allowed |= {memory["estimate"]["low"], memory["estimate"]["high"]}   # the estimate Kept already gave them
    convo = "\n\n".join(f"{'THEM' if t['dir'] == 'in' else owner.upper()} ({t['ts'][:10]}): {t['body'][:800]}"
                        for t in thread(addr)[-6:] if t["dir"] in ("in", "out") and t["id"] != m["id"])
    today = date.today()
    prompt = (f"Today is {today:%A, %B} {today.day}, {today.year}. The next two weeks: {calendar_line(today)}. "
        f"Write dates the way people do ('Monday, Oct 26'), never as 2026-10-26. You draft replies for {owner}, who runs {business()}. Write {owner}'s reply to {name} <{addr}>. Use ONLY these facts; if they ask something the facts "
        "don't answer, say Alex will check and come back, or ask them a short question. Never invent a total "
        "price for a new project: use only the prices in Alex's services, and offer the free intro call or a "
        "written quote. If extra work "
        "is outside the agreement, say so kindly, give the price listed below and ASK whether they want it; never say "
        "Alex will do extra work before they've said yes to its price. Don't agree to a deadline "
        "for new work that hasn't been scoped or priced yet: offer the call, a visit or the "
        "quote first. Small things (sending a quote, a file, a call) may get a day; name it plainly ('by "
        "Tuesday'). Never name visit times or dates for a visit except ones given below. Don't promise to send a "
        "written quote by a set day before the visit. Write in the language of their email. Greet them by first name exactly as their email writes it ("
        f"{first}), sign as Alex, under 140 words, plain text (no markdown). "
        'Reply JSON: {"subject": "...", "body": "..."}\n\n'
        f"ABOUT ALEX:\n{read_notes().split('## Offers')[0].strip()}\n\n"
        f"WHAT KEPT KNOWS ABOUT {name.upper()}: {facts}\n"
        + (f"\nSCOPE CHECK ON THIS EMAIL:\n" + "\n".join(scope_lines) + "\n" if scope_lines else "")
        + (f"\nEARLIER MESSAGES:\n{convo}\n" if convo else "")
        + (f"\nTHEY'VE WRITTEN BEFORE: first on {memory['since']} about '{memory['topic']}', last {memory['days']} day(s) ago"
           + (f"; Kept's preliminary estimate then: ${memory['estimate']['low']:,} to ${memory['estimate']['high']:,}" if memory.get('estimate') else "")
           + (f"; a visit is booked for {memory['visit']}" if memory.get('visit') else "")
           + ". Open by picking up where you left off, in one short natural sentence (for example, how their "
             "thinking on it is going), then answer their new email.\n" if memory and memory.get("days", 0) >= 2 else "")
        + ("\nTHEY ALSO WROTE THIS AND NOBODY HAS ANSWERED YET (answer it too, in a sentence each; the newest email wins where they differ):\n"
           + "\n".join(f"- ({x['date']}, {x['subject']}) {x['body'][:800]}" for x in also) + "\n" if also else "")
        + (f"\nALSO CONFIRM THEIR VISIT, exactly as written: {schedule.label(booked)}\n" if booked and not (plan or {}).get("booked_label") else "")
        + ("\nWHAT THE WEB SAYS ABOUT THEM (checked against the pages; mention at most one, only if it helps):\n"
           + "\n".join(f"- {f['text']}" for f in web["facts"]) + "\n" if web and web.get("facts") else "")
        + (f"\nTHEIR PHOTO, AS NEMOTRON VL SAW IT: {photo}\n" if photo else "")
        + (f"\nHOW ALEX HANDLES THIS KIND OF JOB (follow it): {rules_text}\n" if rules_text else "")
        + f"\nTHEIR NEW EMAIL (subject: {m['subject']}):\n{m['body']}")
    tries, problems = 0, []
    while True:
        tries += 1
        ask = prompt if not problems else (prompt + "\n\nYOUR LAST DRAFT FAILED ALEX'S CHECKS. Write it again and fix "
                                           "exactly these: " + "; ".join(problems))
        r = router.ask("draft", _msgs(ask, "follow_up"), purpose=f"reply to {m['id']}" + (" (second try)" if tries > 1 else ""),
                       json_mode=True, max_tokens=700)
        try:
            e = r.json()
        except Exception as ex:
            return {"held": _abstain("reply", m["subject"], Verdict(False, [f"model reply unusable: {ex}"]))}
        v = shape(e, {"subject": str, "body": str})
        dates, promised_days = [], []
        if v:
            body = plain(e["body"]).replace("**", "").strip()  # an email is plain text, with ordinary spaces
            if body and not re.search(rf"\b{re.escape(owner.split(' ')[0])}\b", body[-60:]):
                body += f"\n\n{owner.split(' ')[0]}"   # a short note still ends with Alex's name
            v.merge(sendable_text(body, max_chars=1200))
            v.merge(honest_email(body, recipient_first=first, owner_first=owner.split(" ")[0]))
            amounts = dollar_amounts(body)
            if amounts - allowed:
                v.add(f"the reply names amounts that aren't in Alex's records: {sorted(amounts - allowed)}")
            # a quote Alex already owes them (Maria's revised quote) has its own date, checked by Before you send
            owes_a_quote = any(re.search(r"\b(quote|estimate)\b", t, re.I) for t in facts["alex_owes_them"])
            if not (plan or {}).get("booked_label") and not (plan or {}).get("on_site") and not owes_a_quote \
                    and QUOTE_BY_DAY.search(plain(body)):
                v.add("the reply promises a written quote by a set day before the measuring visit; offer the visit first")
            asked_by = [d for d in dates_in(m["body"], today) if d >= today]
            if asked_by and not re.search(r"sorry|apolog|late|after the|instead of|is that ok|would that work|works for you|"
                                          r"hope that'?s ok|a (day|couple of days) later|can'?t make", body, re.I):
                from .validators import resolve_when
                promised = [resolve_when(x, today) for x in re.findall(r"\bby\s+(\w+(?:\s+\w+)?)", body, re.I)]
                later = [d for d in promised if d and d > max(asked_by)]
                if later:
                    v.add(f"they asked for it by {max(asked_by):%A, %b} {max(asked_by).day}; the reply moves it to "
                          f"{later[0]:%A, %b} {later[0].day} without saying so. Say it plainly and ask if that works")
            if booked and not _names_a_slot(body, [booked]):
                v.add(f"the reply doesn't confirm the visit in Alex's calendar: {schedule.label(booked)}")
            wrong = times_not_offered(body, (plan or {}).get("slots") + ([booked] if booked else [])) if (plan or {}).get("slots") else []
            if wrong:
                v.add(f"the reply names visit times Alex's calendar didn't offer: {', '.join(wrong)}")
            if (plan or {}).get("off_topic") and re.search(r"\b(I'?ll|I will|let me) (check|look|find out|get back)|"
                                                           r"get back to you|let you know", body, re.I):
                v.add("an off-topic reply promises to look something up; it should only steer back to Alex's work")
            theirs = language_of(m["body"])
            if theirs != "en" and language_of(body) != theirs:
                v.add(f"the reply isn't in the language they wrote in ({theirs})")
            for need in must:
                if need == "SLOTS":
                    if not _names_a_slot(body, (plan or {}).get("slots") or []):
                        v.add("the reply doesn't offer any of the visit times from Alex's calendar")
                    continue
                options = need.split("|")
                if not any(o.lower() in body.lower() for o in options):
                    v.add(f"the reply leaves out what the next step needs: {' or '.join(options)}")
            if v:
                # every date Alex commits to goes through Before you send
                given = {d.isoformat() for t in thread(addr) if t["dir"] == "out" for d in dates_in(t["body"], today)}
                pc = precheck.check(body, name, already_promised=given)
                for p in pc.get("promises", []):
                    if p.get("advice"):
                        dates.append({"promise": p["text"], "said": p["when_words"], "usual": p["advice"]["why"],
                                      "moved_to": p["advice"]["suggested"]})
                if dates:
                    rw = pc.get("rewrite") or {}
                    if rw.get("ok") and rw.get("text"):
                        body = rw["text"]
                        moved = {d["promise"]: d["moved_to"] for d in dates}
                        for p in pc["promises"]:
                            p["due"] = moved.get(p["text"], p.get("due"))
                    else:
                        v.add("the reply promises a date Alex usually misses, and the safer wording couldn't be checked")
                # the days this email gives go on Alex's list the moment it is sent (a booked visit already is)
                # ("I'm late on the revised quote; I'll send it by Monday": what "it" is stands earlier in the sentence)
                promised_days = [{"text": _sentence(p, body) if re.search(r"\b(it|them|that|this)\b", p["text"], re.I) else p["text"], "due": p["due"][:10], "quote": p["quote"], "who": name}
                                 for p in pc.get("promises", []) if p.get("due") and _gives_a_day(p, body, today)]
            e["body"] = body
        if v or tries >= 3:
            break
        # one second try with the checks' own words; the first failure stays in the record
        _abstain("reply", m["subject"] + " (first draft)", v, e)
        problems = v.problems
    if not v:
        return {"held": _abstain("reply", m["subject"], v, e)}
    replaced = supersede(addr, m["id"]) if supersede_old else []
    subject = e["subject"] if e["subject"].lower().startswith("re:") else f"Re: {m['subject']}"
    checks = [f"greets {first}, signed by {owner.split(' ')[0]}", "every price comes from Alex's records",
              "no dates that have passed"]
    if dates:
        checks.append("dates moved to when Alex usually delivers: " +
                      ", ".join(f"{d['said']} -> {date.fromisoformat(d['moved_to']):%a %b %-d}" for d in dates))
    req = approvals.propose(
        "send_email", {"to": addr, "subject": subject, "body": e["body"], "in_reply_to": m["id"]},
        summary=f"Reply to {name}: {subject}",
        why=f"{name} wrote: {label.get('one_line', m['subject'])}" if label else f"{name} wrote to you",
        checks=checks, reasoning=r.reasoning, model_label="Nemotron Super", promises=promised_days, answers=m["id"],
        about={k: v for k, v in (("slots", (plan or {}).get("slots")),
                                 ("booked", {"date": booked["date"], "time": booked["time"]} if booked else None)) if v})
    if req:
        notify.ask(req)
    return {"approval": req, "dates": dates, "replaced": replaced}


ANSWER_WITHIN_DAYS = 3
FORGET_AFTER_DAYS = 14   # an answer Kept took back, or a second question, is still owed this long


def _age(m: dict) -> int:
    try:
        return (date.today() - date.fromisoformat(str(m.get("date"))[:10])).days
    except ValueError:
        return 10 ** 6


def _to_answer(mail_ids: list[str] | None = None) -> list[tuple[dict, dict]]:
    """One letter a person: their newest that asks for a reply and has none. Older ones without an answer go into the
    same reply. A No from Alex is an answer (he'll write himself); a draft Kept took back isn't."""
    from .followups import SAID_NO
    labels = read_json("labels.json", {})
    rows = [a for a in approvals.recent(10000) if a["kind"] == "send_email"]
    by: dict[str, list[dict]] = {}
    for m in mail.inbox(200):
        by.setdefault(sender(m)[1], []).append(m)
    todo = []
    for addr, theirs in by.items():
        if mail_ids is not None and not any(m["id"] in mail_ids for m in theirs):
            continue
        mine = [a for a in rows if a["args"].get("to", "").lower() == addr]
        for k in range(len(theirs) - 1, -1, -1):
            m = theirs[k]
            lab = labels.get(m["id"]) or {}
            if lab.get("kind") not in ("lead", "client") or not lab.get("needs_reply"):
                continue
            tried = [a for a in mine if still_true.answers(a, m, addr)]
            if any(a["status"] in ("pending", "done", "approved", "rejected") for a in tried):
                break
            if any("letter" not in a and a["status"] == "done" and (a.get("finished") or a["created"]) > (m.get("ts") or m["date"]) for a in mine):
                break   # sent by a build that didn't note which letter it answered
            if _age(m) > (FORGET_AFTER_DAYS if tried else ANSWER_WITHIN_DAYS):
                break
            if any(SAID_NO.search(x["body"]) for x in theirs[k + 1:]):
                break   # they have found someone else since: no price and no visit times now
            todo.append((m, lab))
            break
    return todo


def answer_new(mail_ids: list[str] | None = None) -> dict:
    """Draft a reply to everyone whose email asks for one and has none. A reminder, an offer or a nudge waiting for the
    same person steps back: their question comes first, and tomorrow's jobs write the rest again if it still holds.
    Runs after the morning's other jobs, and after the hourly sort."""
    from .intake import assess
    from .parallel import pmap
    from .research import known
    from .scope import contract_for

    scopes = {s["mail"]: s for s in read_json("scope.json", [])}
    todo = _to_answer(mail_ids)

    def one(item):
        m, lab = item
        addr = sender(m)[1]
        from .goodbye import turned_down
        for old in [] if turned_down(m) else _unanswered(addr, m):   # "Friday at 4:30 works" and, an hour later, a question: the Friday is booked too
            if not schedule.match_pick(addr, m["body"]) and (pick := schedule.match_pick(addr, old["body"], date.today() - timedelta(days=_age(old)))):
                schedule.book(pick, sender(m)[0], addr, pick.get("for", "measuring visit"))
        plan = assess(m, None, has_contract=bool(contract_for(addr)), web=known(addr), kind=lab.get("kind") or "lead")
        return draft_reply(m, lab, scopes.get(m["id"]), web=known(addr), plan=plan)

    done = pmap(one, todo)
    drafted = [d["approval"]["id"] for d in done if d.get("approval")]
    journal(f"Answered new mail: {len(drafted)} replies drafted, {len(todo) - len(drafted)} held back")
    return {"considered": len(todo), "drafted": drafted}
