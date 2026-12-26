"""Weeks of Alex's life, at random. Clients write, pick times, change their minds, pay late and hire somebody else; Alex says
Yes, No, or nothing for days; the model talks nonsense now and then, or is out. Every letter is held to the day it is SENT, not
the day it was drafted, and every evening the calendar, the promises, the money and the letters must tell one story.

python -m tests.weeks_walk <first number> <how many> [days] [disk]    disk: for spells, the disk is full while Kept works"""
import builtins
import contextlib
import errno
import hashlib
import json
import os
import random
import re
import sys
import tempfile
from datetime import date, timedelta

if "KEPT_DATA_DIR" not in os.environ:
    os.environ.update(KEPT_DATA_DIR=tempfile.mkdtemp(prefix="kept-walk-"), KEPT_DEMO="1")
from kept import approvals, democlock, estimate, followups, ledger, llm, money, reply, schedule, tryit  # noqa: E402
from kept.config import settings  # noqa: E402
from kept.store import data_dir, now_iso, read_json, write_json  # noqa: E402

LABEL = r"((?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day), (\w{3}) (\d{1,2}) at (\d{1,2}):(\d\d) (am|pm)"
MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
NAMES = ["Dana Reed", "Sam Lee", "Sam Lee", "Omar Haddad", "Ivy Chen", "Rosa Marin", "Tom Baker", "Nina Ellis"]


class Quick:
    """A month is thousands of small writes; indented JSON is written by slow Python code, plain JSON by C."""
    loads = staticmethod(json.loads)
    dumps = staticmethod(json.dumps)

    @staticmethod
    def dump(value, f, **k):
        f.write(json.dumps(value, ensure_ascii=False))


class Wrong(AssertionError):
    pass


class Disk:
    """When it is full: a file opened for writing is emptied, one line gets half way, and then the write fails."""
    def __init__(self):
        self.full, self.open, self.fdopen = False, builtins.open, os.fdopen

    def fail(self):
        raise OSError(errno.ENOSPC, "No space left on device")

    def opens(self, p, mode="r", *a, **k):
        f = self.open(p, mode, *a, **k)
        if self.full and mode[0] in "wa" and str(p).startswith(str(data_dir())):
            half = "{\"ts\": \"20"
            f.write(half.encode() if "b" in mode else half)
            f.close()
            self.fail()
        return f

    def fdopens(self, fd, *a, **k):
        f = self.fdopen(fd, *a, **k)
        if self.full:
            f.close()
            self.fail()
        return f

    @contextlib.contextmanager
    def fine(self):
        """The world outside writes what it writes; only Kept meets the full disk."""
        was, self.full = self.full, False
        try:
            yield
        finally:
            self.full = was


def day_words(d):
    return f"{d:%A}, {d:%b} {d.day}"


class Model:
    """Knows what each letter really means (the walk wrote it) and answers every kind of question Kept asks."""
    def __init__(self, seed):
        self.seed, self.truth, self.n, self.nonsense, self.out = seed, {}, 0, .04, False

    def models(self):
        return ["nvidia/Nemotron-3_5-Lightning", "nvidia/Nemotron-3.5-Super-VL"]

    def complete(self, model, messages, max_tokens, temperature, json_mode, thinking=True):
        p = messages[-1]["content"]
        if self.out:
            raise llm.ModelDown("no answer")
        z = int(hashlib.md5(f"{self.seed}{democlock.DemoDate.today()}{p}".encode()).hexdigest(), 16) % 1000 / 1000
        a = {} if z < self.nonsense else self.answer(p)
        return (a if isinstance(a, str) else json.dumps(a)), 1, 1

    def letter(self, p):
        return max(((p.rfind(b), t) for b, t in self.truth.items() if b in p), default=(0, None), key=lambda x: x[0])[1]   # the newest stands last

    def answer(self, p):
        t = self.letter(p) or {}
        who = lambda rx: (re.search(rx, p) or [None, "there"])[1]
        note = lambda first, text, subject="About it": {"subject": subject, "body": f"Hi {first},\n\n{text}\n\nAlex"}
        if "'s morning brief for" in p:
            return {"headline": "Today", "lines": [], "plan": []}
        if "Classify this email" in p:
            return {"kind": t.get("kind", "noise"), "needs_reply": t.get("needs", False), "one_line": "a letter"}
        if "Find two kinds of promise" in p:
            return {"mine": t.get("mine", []), "theirs": t.get("theirs", [])}
        if "say what job it is" in p:
            return {"job": t.get("job", "other"), "what": "a kitchen", "repair_hours": 2, "sizes": t.get("sizes", {}), "material": "", "price_objection": False}
        if "List every promise" in p:
            body = p.split("Message:\n")[-1]
            return {"promises": [{"text": s.strip(), "due": None, "when_words": m[0], "quote": s.strip()} for s in re.split(r"(?<=[.!?])\s+|\n+", body)
                                 if (m := re.search(r"\bby \w+day\b", s)) and re.search(r"I'll", s)]}
        if "Rewrite this message" in p:
            text = p.split("Message:\n")[-1]
            for old, new in re.findall(r"- change '(.+?)' so the promise lands on (.+)", p):
                text = text.replace(old, f"by {new.split(',')[0]}, {new.split(', ')[1]}")
            return {"text": text}
        if "You draft replies for" in p:
            first = who(r"reply to (\w+)")
            rules = p.split("HOW ALEX HANDLES THIS KIND OF JOB (follow it): ")[-1].split("\nTHEIR NEW EMAIL")[0] if "HOW ALEX HANDLES" in p else ""
            said = []
            if m := re.search(r"confirm it plainly \((.+?)\)", rules):
                said.append(f"{m[1]} it is. I'll measure everything then.")
            if m := re.search(r"ALSO CONFIRM THEIR VISIT, exactly as written: (.+)|already booked for (.+?)(?::|;)", p):
                said.append(f"Your visit is {m[1] or m[2]}.")
            if m := re.search(r"PRELIMINARY estimate of (\$\d[\d,]*\d) to (\$\d[\d,]*\d)|preliminary estimate for this: (\$\d[\d,]*\d) to (\$\d[\d,]*\d)", rules):
                said.append(f"A preliminary estimate is {m[1] or m[3]} to {m[2] or m[4]}; the exact price comes after a visit.")
            elif m := re.search(r"Give the price now: (\$\d+)", rules):
                said.append(f"That is {m[1]} plus hardware.")
            if "no longer free" in rules:
                said.append("Sorry, that time is gone.")
            slots = re.findall(LABEL, rules.split("exactly as written")[-1]) if "exactly as written" in rules else []
            if slots:
                said.append("I can come " + " or ".join(f"{a}, {b} {c} at {d}:{e} {f}" for a, b, c, d, e, f in slots) + ". Which one suits you?")
            if t.get("wants_file"):
                said.append(f"I'll send the {t['wants_file']} by {t['day']}.")
            return note(first, " ".join(said) or "Thank you for writing. I'll check and come back to you.")
        if "now " in p and "days overdue. Greet" in p:
            num, amt = re.search(r"invoice #(\w+) for (\$[\d,.]+\d)", p).groups()
            week = democlock.DemoDate.today() + timedelta(days=7)
            tail = f" Could you pay it by {day_words(week)}?" if "gives a specific date" in p else ""
            return note(who(r"Greet (\w+) by"), f"Invoice #{num} for {amt} is still open.{tail}")
        if "Write a short, warm email FROM" in p:                       # a promise that is due
            mine = "it will arrive today" in p
            return note(who(r"Greet (\w+) by"), "Sorry for the wait. It will arrive today." if mine else "When should I expect it?")
        if "Write a short, warm check-in (3 or 4" in p:
            first, price = who(r"Greet (\w+), sign"), re.search(r"estimate of (.+?) \(", p)[1]
            slots = re.findall(LABEL, p.split("exactly as written:")[-1]) if "exactly as written:" in p else []
            when = " I could measure for free " + " or ".join(f"{a}, {b} {c} at {d}:{e} {f}" for a, b, c, d, e, f in slots) + "." if slots else ""
            return note(first, f"How is your thinking going about the {price} estimate?{when} If the timing isn't right, no problem.")
        if "Write a short, warm check-in email FROM" in p:
            return note(who(r"Greet (\w+), sign"), "How is the work holding up?")
        if "Pick the ONE whose" in p:
            rid, due = re.search(r"- \[(\w+)\].*?\| due (\S+)", p).groups()
            to = re.search(rf"- \[{rid}\].*?owed to (\w+)", p)[1]
            new = max(date.fromisoformat(due[:10]), democlock.DemoDate.today()) + timedelta(days=4)
            return {"move_id": rid, "new_due": new.isoformat(), "reason": "it can wait", **note(to, f"Could we make it {day_words(new)}?")}
        if "decide whether a seasonal offer" in p:
            out = []
            for c in json.loads(p[p.rindex('\n\n[{') + 2:]):
                o = c["occasions"][0]
                out.append({"client": c["client"], "make_offer": True, "occasion_id": o["id"], "what": "a new shelf", "price": 950, "discount_pct": 0,
                            "book_by": (democlock.DemoDate.today() + timedelta(days=6)).isoformat(), "why": "x"})
            return {"offers": out}
        if ", a past client, ahead of" in p:
            return note(who(r"Greet (\w+), sign"), f"A new shelf for $950, if booked by {re.search(r'if booked by (.+?)[.] Tie', p)[1]}.")
        if "clearly delighted" in p:
            return {"delighted": bool(t.get("delight")), "quote": t.get("delight", "")}
        if "leave a short review" in p:
            return note(who(r"Greet (\w+), sign"), "Thank you! Would you leave a short review?")
        return {}


class Walk:
    def __init__(self, seed, disk=None):
        self.r, self.model, self.log, self.n = random.Random(seed), Model(seed), [], 0
        self.disk = disk
        r = self.r
        import shutil
        for x in data_dir().iterdir():
            shutil.rmtree(x) if x.is_dir() else x.unlink()
        from kept.seed import NOTES
        (data_dir() / "notes.md").write_text(NOTES)
        self.day = date(2027, 1, 4) + timedelta(days=r.randrange(320))
        democlock.set_today(self.day)
        names = r.sample(NAMES, 6)
        self.people = [{"name": n, "addr": f"{r.choice(['hello', n.split()[0].lower()])}@{n.replace(' ', '').lower()}{i}.example", "say": "new"} for i, n in enumerate(names)]
        inv = []
        for i, p in enumerate(self.people[:3]):
            for k in range(r.choice([0, 1, 2])):
                due = self.day + timedelta(days=r.randrange(-60, 12))
                paid = due + timedelta(days=r.randrange(0, 15)) if r.random() < .5 else None
                inv.append({"number": str(100 + 10 * i + k), "client": p["name"], "contact": p["addr"], "amount": r.choice([240, 850, 850.5, 3200]),
                            "issued": (due - timedelta(days=14)).isoformat(), "due": due.isoformat(), "paid_on": paid.isoformat() if paid and paid <= self.day else None})
        write_json("inbox.json", [])
        write_json("money.json", {"balance": 1500.0, "as_of": self.day.isoformat(), "invoices": inv, "bills": [{"payee": "Rent", "amount": 900, "due": (self.day + timedelta(days=9)).isoformat(), "recurring": "monthly"}]})
        self.mailed = {}

    # ---- the clients ----
    def write(self, p, body, subject="The kitchen", **truth):
        self.n += 1
        body = f"Hi Alex,\n\n{body}\n\n{p['name'].split()[0]} ({self.n})"
        m = {"id": f"m{self.n}", "from": f"{p['name']} <{p['addr']}>", "subject": subject, "date": self.day.isoformat(), "ts": now_iso(), "body": body}
        self.model.truth[body] = truth
        write_json("inbox.json", read_json("inbox.json", []) + [m])
        self.mailed[m["id"]] = {"who": p, "day": self.day, "before": {a["id"] for a in approvals.recent(10 ** 6)}, **truth}
        self.log.append(f"{self.day} {p['name']} <{p['addr']}>: {body[10:110]!r}")
        return m

    def somebody_writes(self):
        r, p = self.r, self.r.choice(self.people)
        got = [t for t in reply.thread(p["addr"]) if t["dir"] == "out"]
        offered = re.findall(LABEL, got[-1]["body"]) if got else []
        mine = [i for i in money.load()["invoices"] if i["contact"] == p["addr"] and not i.get("paid_on")]
        kind = "client" if any(i["contact"] == p["addr"] for i in money.load()["invoices"]) else "lead"
        z = r.random()
        if offered and z < .5 and p["say"] != "no":
            a, b, c, d, e, f = r.choice(offered)
            self.write(p, f"{a}, {b} {c} at {d}:{e} {f} works for me.", kind=kind, needs=True, job="full_kitchen")
        elif mine and z < .75:
            d = self.day + timedelta(days=r.randrange(1, 6))
            i = r.choice(mine)
            said = f"I'll pay invoice #{i['number']} by {day_words(d)}."
            self.write(p, said, "Invoice", kind="client", needs=r.random() < .5, theirs=[{"text": f"{p['name']} pays invoice #{i['number']}", "due": d.isoformat(), "quote": said}])
        elif got and z < .6 and kind == "lead":
            p["say"] = "no"
            self.write(p, "Thanks for your time. We went with someone else for the kitchen.", kind="lead", needs=r.random() < .3, job="other")
        elif z < .7:
            d = self.day + timedelta(days=r.randrange(1, 6))
            f = r.choice(["revised drawings", "paint samples list", "hardware catalogue"])
            said = f"You said you'd send me the {f} by {day_words(d)}."
            self.write(p, said, "Papers", kind=kind, needs=r.random() < .6, job="question", mine=[{"text": f"Send {p['name'].split()[0]} the {f}", "due": d.isoformat(), "quote": said}])
        elif p["say"] != "no":
            p["say"] = "asked"
            ft = r.choice([None, 12, 20])
            self.write(p, "We want a new kitchen" + (f" with {ft} feet of cabinets" if ft else "") + ". What would it cost?", kind=kind, needs=True, job="full_kitchen", sizes={"cabinet_run_ft": ft})

    def somebody_pays(self):
        b = money.load()
        l = [i for i in b["invoices"] if not i.get("paid_on")]
        if l:
            i = self.r.choice(l)
            row = next((x for x in ledger.items("open") if money._about(x, i)), None)
            if row and self.r.random() < .5:
                ledger.close(row["id"], "done", "the money arrived")
            else:
                i["paid_on"] = self.day.isoformat()
                write_json("money.json", b)
            self.log.append(f"{self.day} #{i['number']} is paid")

    # ---- Alex ----
    def alex_decides(self):
        l = approvals.pending()
        if l:
            a = self.r.choice(l)
            yes = self.r.random() < .8
            before = {f.name for f in (data_dir() / "outbox").iterdir()}
            try:
                done = approvals.decide(a["id"], yes)
            except ValueError as e:                                           # the disk is full: he is told, and nothing has gone
                if not (self.disk and self.disk.full and "can't save" in str(e)):
                    raise
                if {f.name for f in (data_dir() / "outbox").iterdir()} != before or approvals.get(a["id"])["status"] != "pending":
                    raise Wrong("told that nothing was sent, and it was") from None
                self.log.append(f"{self.day} Yes to {a['summary']!r}: {e}")
                return
            self.log.append(f"{self.day} {'Yes' if yes else 'No'} to {a['summary']!r} drafted {a['created'][:10]} -> {done['status']} {done.get('note', '')}")
            if yes and done["status"] == "done" and a["kind"] == "send_email":
                if len({f.name for f in (data_dir() / "outbox").iterdir()} - before) != 1:
                    raise Wrong("a letter that went out left no copy")
                self.letter_is_true(done)
            elif yes and done["status"] == "failed" and not (self.disk and self.disk.full):
                raise Wrong(f"sending failed: {done['result']}")

    def alex_does_it(self):
        l = [x for x in ledger.items("open") if ledger.direction(x) == "i_owe"]
        if l:
            x = self.r.choice(l)
            ledger.close(x["id"], "done", "did it today")
            self.log.append(f"{self.day} Alex did {x['text']!r}")

    def letter_is_true(self, a):
        """Is what this letter says true today, now that it is on its way?"""
        g, body, to = a["args"], a["args"]["body"], a["args"]["to"].lower()
        today, was = self.day, date.fromisoformat(a["created"][:10])
        at = f"({a['summary']}, drafted {was}, sent {today}): {body!r}"
        cal = schedule.load()["events"]
        for wd, mon, d, h, mi, ap in re.findall(LABEL, body):
            day = min((date(y, MON.index(mon) + 1, int(d)) for y in (today.year - 1, today.year, today.year + 1)), key=lambda x: abs((x - today).days))
            hhmm = f"{int(h) % 12 + (12 if ap == 'pm' else 0):02d}:{mi}"
            if day < today:
                raise Wrong(f"names a visit on a day that is gone {at}")
            own = next((e for e in cal if e.get("contact") == to and e["date"] >= today.isoformat()), None)
            if own and (own["date"], own["time"]) != (day.isoformat(), hhmm):
                raise Wrong(f"offers a visit to someone who has one on {own['date']} {at}")
            taken = next((e for e in cal if e["date"] == day.isoformat() and e.get("time") == hhmm and e.get("contact") != to), None)
            if taken:
                raise Wrong(f"offers a time that is {taken['who']}'s {at}")
        if today != was and re.search(r"\b(today|tomorrow)\b", body, re.I):
            raise Wrong(f"'today' was another day {at}")
        for d in re.findall(r"by (?:\w+day, )?(\w{3,9} \d{1,2})", body):
            from kept.validators import dates_in
            if any(x < today for x in dates_in(d, today)):
                raise Wrong(f"asks for something by a day that is gone {at}")
        if g.get("invoice"):
            i = next(x for x in money.load()["invoices"] if str(x["number"]) == g["invoice"])
            said = money.promised_day(i)
            if i.get("paid_on"):
                raise Wrong(f"a reminder for a paid invoice {at}")
            if said and said >= today:
                raise Wrong(f"a reminder before the day they named, {said} {at}")
        since = [t for t in reply.thread(to) if t["dir"] == "in" and a["id"] in self.mailed.get(t["id"], {}).get("before", ())]
        if any("went with someone else" in t["body"] for t in since):
            raise Wrong(f"a letter to someone who said no since {at}")
        last = next((x["id"] for x in reply.thread(to)[::-1] if x["dir"] == "in"), "")
        if not g.get("invoice") and self.said_no(to) and (g.get("in_reply_to") != last or re.search(LABEL + r"|\$", body)):   # a goodbye is all right
            raise Wrong(f"a letter to someone who has hired somebody else {at}")
        if m := re.search(r"(\$\d[\d,]*\d) to (\$\d[\d,]*\d)", body):
            est = estimate.last_for(to) or {}
            if est.get("lines") and (m[1], m[2]) != (f"${int(est['low']):,}", f"${int(est['high']):,}"):
                raise Wrong(f"an estimate that has changed to {est['low']}-{est['high']} {at}")

    def said_no(self, addr):
        """Their last word is a no, and Alex hasn't told Kept that it isn't one."""
        theirs = [t for t in reply.thread(addr) if t["dir"] == "in"]
        return bool(theirs) and "went with someone else" in theirs[-1]["body"] and not any(
            a["kind"] == "close_lead" and a["status"] == "rejected" and a["args"]["letter"] == theirs[-1]["id"] for a in approvals.recent(10 ** 6))

    # ---- the clock ----
    def hour(self):
        from kept.agent import triage_inbox
        try:
            ids = list(triage_inbox().get("labels", {}))
            try:
                from kept import still_true
                ids += still_true.refresh()
            except ImportError:   # the build before 25 Dec had nothing of the kind
                pass
            reply.answer_new(ids)
        except (llm.ModelDown, llm.BudgetExceeded):
            pass

    def run(self, days):
        from kept.agent import run_day
        for _ in range(days):
            self.model.out = self.r.random() < .05
            rep = run_day()
            if any(str(v).startswith("failed") for v in rep.values()):
                raise Wrong(f"a job failed: {[(k, v) for k, v in rep.items() if str(v).startswith('failed')]}")
            for _ in range(self.r.randrange(1, 8)):
                go = self.r.choices([self.somebody_writes, self.somebody_pays, self.alex_decides, self.alex_does_it, self.hour], [6, 1, 6, 1, 3])[0]
                if self.disk and self.r.random() < .3:
                    self.disk.full = not self.disk.full
                with self.disk.fine() if self.disk and go in (self.somebody_writes, self.somebody_pays) else contextlib.nullcontext():
                    go()
            self.model.out = False
            self.hour()
            self.evening()
            self.day += timedelta(days=self.r.choice([1, 1, 1, 1, 2, 3]))
            democlock.set_today(self.day)

    def evening(self):
        cal, rows = schedule.load()["events"], ledger.items()
        today = self.day.isoformat()
        seen = set()
        for e in cal:
            k = (e["date"], schedule._hm(e["time"]))
            if k in seen:
                raise Wrong(f"two visits at one time {k}")
            seen.add(k)
        coming = [e for e in cal if e["date"] >= today]
        for p in self.people:
            v = [e for e in coming if e["contact"] == p["addr"]]
            if v and self.said_no(p["addr"]) and not any(a["kind"] == "close_lead" and a["args"]["contact"] == p["addr"] for a in approvals.pending()):
                raise Wrong(f"a visit stays in the calendar for someone who has hired somebody else: {v}")
            if len(v) > 1:
                raise Wrong(f"two visits to {p['addr']}: {v}")
            mine = [r for r in rows if r["status"] == "open" and r.get("origin") == "calendar" and r["contact"] == p["addr"] and r["due"] >= today]
            if sorted(r["due"] for r in mine) != sorted(e["date"] for e in v) and not any(r["status"] == "done" and r.get("origin") == "calendar" and r["contact"] == p["addr"] for r in rows):
                raise Wrong(f"the calendar and the promises differ for {p['addr']}: {[e['date'] for e in v]} {[r['due'] for r in mine]}")
        to = [a["args"]["to"].lower() for a in approvals.pending() if a["kind"] == "send_email"]
        if len(to) != len(set(to)):
            raise Wrong(f"two letters wait for one person: {to}")
        sent = [a for a in approvals.recent(10 ** 6) if a["status"] == "done" and a["kind"] == "send_email"]
        if len(sent) != len(list((data_dir() / "outbox").iterdir())):
            raise Wrong("letters sent and copies kept differ")
        # nobody who asked is forgotten: an answer went out, or waits, or Kept said it held it back, or Alex said No
        held = {h["subject"] for h in read_json("abstained.json", [])}
        for mid, t in self.mailed.items():
            if t.get("needs") and (self.day - t["day"]).days >= 4 and mid not in getattr(self, "excused", set()):
                th = reply.thread(t["who"]["addr"])
                m = next(x for x in th if x["id"] == mid)
                later = [x["body"] for x in th[th.index(m) + 1:] if x["dir"] == "in"]
                if any("went with someone else" in b for b in later):
                    continue   # they have found somebody else since: a price and visit times would only bother them
                if not any(x["dir"] != "in" and x["ts"] >= m["ts"] for x in th) and not any(m["subject"] in h for h in held):
                    raise Wrong(f"{t['who']['name']} wrote on {t['day']} and nobody answered: {m['body']!r}; thread {[(x['dir'], x['ts'][:10], x['subject']) for x in th]}")


def walk(seed, days=30, disk=False):
    from kept import research, store
    from kept.tools import search
    settings_was, backend = settings.daily_budget_usd, llm.router.backend
    d = Disk() if disk else None
    if hasattr(store, "wiped"):
        store.wiped()
    stubs = ([(builtins, "open", d.opens), (os, "fdopen", d.fdopens)] if d else []) + [(store, "json", Quick), (search, "search", lambda *a, **k: []), (research, "look_up", lambda *a, **k: None)]
    kept_ = [(m, k, getattr(m, k)) for m, k, _ in stubs]
    democlock.install()
    object.__setattr__(settings, "daily_budget_usd", 1e9)
    w = None
    try:
        for m, k, v in stubs:
            setattr(m, k, v)
        w = Walk(seed, d)
        llm.router.backend = w.model
        llm.router._resolved.clear()
        w.run(days)
        return "", w.log
    except Wrong as e:
        return str(e), w.log
    except (OSError, KeyError, TypeError, ValueError, AttributeError) as e:   # out of our own code
        if not d:
            raise
        import traceback
        return f"a crash in Kept: {type(e).__name__}", (w.log if w else []) + [traceback.format_exc()]
    finally:
        if d:
            d.full = False
        llm.router.backend = backend
        llm.router._resolved.clear()
        object.__setattr__(settings, "daily_budget_usd", settings_was)
        for m, k, v in kept_:
            setattr(m, k, v)
        democlock.uninstall()


if __name__ == "__main__":
    disk = "disk" in sys.argv
    a, n, days = (int(x) for x in ([x for x in sys.argv[1:] if x.isdigit()] + ["30"])[:3])
    bad = {}
    for s in range(a, a + n):
        why, log = walk(s, days, disk)
        if why:
            bad.setdefault(re.split(r"[(:<\[]", why)[0][:60], []).append((s, why, log))
    for k, v in sorted(bad.items(), key=lambda x: -len(x[1])):
        print(f"{len(v):4} {v[0][1][:420]}   numbers {[x[0] for x in v[:6]]}")
    if n == 1 and bad:
        print("\n".join(next(iter(bad.values()))[0][2]))
    print(f"{n - sum(map(len, bad.values()))} of {n} walks agree, {n * days} days")
    sys.exit(bool(bad))
