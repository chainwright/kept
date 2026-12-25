"""Every part right, the whole wrong: a sound price kept from the wrong email, a true invoice reminded after it was
paid, a promise to quote read as a promise to do the work. Each test follows two jobs that have to agree."""
from datetime import date, datetime, timedelta, timezone
import json, pytest
from kept import approvals, checkins, estimate, followups, intake, ledger, money, offers, reply, rescue, schedule, scope, agent, growth, calibration, still_true
from kept.seed import NOTES
from kept.store import data_dir, write_json, read_json
from kept.tools import mail

T = date.today()
D = lambda n: (T + timedelta(days=n)).isoformat()
@pytest.fixture(autouse=True)
def base():
    (data_dir()/"notes.md").write_text(NOTES); write_json("inbox.json", [])
def inv(n="118", c="Priya Shah", a="priya@x.example", amt=850, due=-2, paid=None, issued=-16):
    return {"number": n, "client": c, "contact": a, "amount": amt, "issued": D(issued), "due": D(due), "paid_on": D(paid) if paid is not None else None}
def book(invoices=(), bills=(), balance=1000.0, as_of=0):
    write_json("money.json", {"balance": balance, "as_of": D(as_of), "invoices": list(invoices), "bills": list(bills)})
def letter(i, who, addr, body, days=0, subject="Kitchen"):
    m = {"id": i, "from": f"{who} <{addr}>", "subject": subject, "date": D(days), "body": body}
    write_json("inbox.json", read_json("inbox.json", []) + [m]); still_true.heard(m); return m
def sent(to, days, subject="Re", body="hi", status="done", **extra):
    ts = datetime.now(timezone.utc) + timedelta(days=days)
    write_json("approvals.json", read_json("approvals.json", []) + [{"id": f"s{len(read_json('approvals.json', []))}", "kind": "send_email",
      "args": {"to": to, "subject": subject, "body": body, **extra}, "summary": subject, "why": "", "status": status, "created": ts.isoformat(), "finished": ts.isoformat()}])
MAIL = {"subject": "About it", "body": "Hi Priya, invoice #118 for $850 is still open. Could you take a look?\n\nAlex"}

def test_estimate_not_overwritten_by_starting_price(fake):
    r = [("say what job it is", lambda p: {"job": "full_kitchen", "what": "k", "sizes": {"cabinet_run_ft": 20 if "20 feet" in p else None}, "material": ""})]
    fake(r)
    intake.assess(letter("a", "Dev", "dev@x.example", "New kitchen please, 20 feet of cabinets."))
    first = estimate.last_for("dev@x.example")["mid"]
    intake.assess(letter("b", "Dev", "dev@x.example", "Any news about the new kitchen?"))
    assert estimate.last_for("dev@x.example")["mid"] == first, (first, estimate.last_for("dev@x.example")["mid"])

def test_quote_promise_is_not_a_promise_to_do_it(fake):
    (data_dir()/"contracts").mkdir(exist_ok=True); (data_dir()/"contracts"/"maria@x.example.md").write_text("Laminate countertops. Not included: backsplash tile.")
    ledger.add("Send Maria the quote for the backsplash tile", who="Maria", contact="maria@x.example", source="old")
    q = {"request": "Tile the backsplash behind the stove", "verdict": "out_of_scope", "agreement_quote": "Not included: backsplash tile", "email_quote": "tile the backsplash behind the stove", "reason": "x", "hours_low": 4, "hours_high": 6}
    fake([("List each piece of WORK", {"requests": [q]}), ("explain in one sentence", {"subject": "s", "body": "Hi Maria, that is $425.\n\nAlex"})])
    res = scope.review(letter("n", "Maria", "maria@x.example", "Could you tile the backsplash behind the stove?"))
    assert res["requests"][0]["owes_quote"] and res["requests"][0]["verdict"] == "unclear" and not res["proposal"]

def test_gap_is_the_deepest_not_the_first():
    book(bills=[{"payee": "A", "amount": 1050, "due": D(3)}, {"payee": "B", "amount": 2000, "due": D(10)}])
    f = money.forecast(); assert f["short"]["gap"] >= 2050 or f["deepest"] == {"gap": 2050, "date": D(10)}

def test_long_overdue_money_is_not_expected_tomorrow():
    book([inv(due=-90, amt=5000)], [{"payee": "Rent", "amount": 1500, "due": D(5)}])
    assert money.forecast()["short"], "a 90-day-late invoice is counted as arriving tomorrow"

def test_client_said_a_date_forecast_uses_it():
    book([inv(due=-5, amt=5000)], [{"payee": "Rent", "amount": 1500, "due": D(5)}])
    ledger.add("Priya pays invoice #118", who="Priya Shah", contact="priya@x.example", due=D(12), direction="owed_to_me")
    assert money.forecast()["short"], "she said day 12, forecast has it tomorrow"

def test_no_reminder_before_the_day_they_named(fake):
    fake([("invoice #118", MAIL)]); book([inv(due=-5)])
    ledger.add("Priya pays invoice #118", who="Priya Shah", contact="priya@x.example", due=D(3), direction="owed_to_me")
    assert money.chase() == []

def test_paid_before_yes_reminder_does_not_go(fake):
    fake([("invoice #118", MAIL)]); book([inv(due=-5)]); req = money.chase()[0]
    book([inv(due=-5, paid=0)])
    r = approvals.decide(req["id"], True); assert r["status"] != "done"

def test_closing_her_payment_promise_stops_reminders(fake):
    fake([("invoice #118", MAIL)]); book([inv(due=-5)])
    row = ledger.add("Priya pays invoice #118", who="Priya Shah", contact="priya@x.example", due=D(-1), direction="owed_to_me")
    ledger.close(row["id"], "done", "she paid by check"); assert money.chase() == []

def test_paid_invoice_leaves_no_open_payment_promise():
    book([inv(due=-5, paid=-1)])
    ledger.add("Priya pays invoice #118", who="Priya Shah", contact="priya@x.example", due=D(-3), direction="owed_to_me")
    ledger.add("Priya sends the floor plan", who="Priya Shah", contact="priya@x.example", direction="owed_to_me")
    assert reply.facts_about("priya@x.example", "Priya")["they_owe_alex"] == ["Priya sends the floor plan"]

def test_two_promises_about_one_invoice_stay_two():
    ledger.add("Send Priya the W-9 for invoice #118", who="Priya", contact="priya@x.example", due=D(1))
    ledger.add("Send Priya photos of the cabinets for invoice #118", who="Priya", contact="priya@x.example", due=D(4))
    assert len(ledger.items("open")) == 2

def test_moved_deadline_moves_in_the_ledger(fake):
    letter("m", "Maria", "maria@x.example", "please send it")
    rows = [ledger.add(t, who=w, contact=c, due=D(0), source=s) for t, w, c, s in [("Send Maria the layout", "Maria", "maria@x.example", "m"), ("Call Bob back", "Bob", "b@x.example", ""), ("Order the sink", "Al", "al@x.example", "")]]
    fake([("Pick the ONE whose", {"move_id": rows[0]["id"], "new_due": D(4), "reason": "r", "subject": "s", "body": "Hi Maria, could I send the layout a few days later?\n\nAlex"})])
    req = agent.weigh_overload(); approvals.decide(req["id"], True)
    assert ledger.get(rows[0]["id"])["due"] == D(4)

def test_nudge_not_every_morning(fake):
    letter("m", "Maria", "maria@x.example", "I'll send the colours")
    ledger.add("Maria sends the colours", who="Maria", contact="maria@x.example", due=D(-2), source="m", direction="owed_to_me")
    fake([("Write a short, warm email", {"subject": "s", "body": "Hi Maria, when could you send the colours?\n\nAlex"})])
    a = agent.follow_ups(); approvals.decide(a[0]["id"], True); assert agent.follow_ups() == []

def test_no_means_no_reminder_again_tomorrow(fake):
    fake([("invoice #118", MAIL)]); book([inv(due=-3)]); r = money.chase()[0]; approvals.decide(r["id"], False)
    assert money.chase() == []

def test_promise_in_own_email_enters_ledger(fake):
    fake([("You draft replies for", {"subject": "Re", "body": "Hi Maria, I'll send the colour samples by Friday.\n\nAlex"}),
          ("List every promise", {"promises": [{"text": "send the colour samples", "due": None, "when_words": "by Friday", "quote": "I'll send the colour samples by Friday"}]})])
    m = letter("m", "Maria", "maria@x.example", "Could you send colour samples?")
    r = reply.draft_reply(m, {"one_line": "x"}, None); approvals.decide(r["approval"]["id"], True)
    assert any("colour samples" in x["text"].lower() for x in ledger.items("open"))

def test_rescheduled_visit_frees_the_old_one():
    s = lambda n: {"date": D(n), "time": "16:30", "label": f"{T+timedelta(days=n):%A}", "for": "measuring visit"}
    schedule.book(s(3), "Dev", "dev@x.example", "measure"); schedule.book(s(5), "Dev", "dev@x.example", "measure")
    assert len([e for e in schedule.load()["events"] if e["contact"] == "dev@x.example"]) == 1

def test_signed_client_is_not_a_quiet_lead():
    letter("m", "Dev", "dev@x.example", "New kitchen", -12); sent("dev@x.example", -9); estimate.remember("dev@x.example", {"low": 1, "high": 2, "mid": 2}, "full_kitchen")
    (data_dir()/"contracts").mkdir(exist_ok=True); (data_dir()/"contracts"/"dev@x.example.md").write_text("Agreement"); assert followups.candidates()[0] == []

def test_someone_who_said_no_is_not_nudged():
    letter("m", "Dev", "dev@x.example", "New kitchen", -14); letter("m2", "Dev", "dev@x.example", "Thanks, but we went with someone else.", -10); sent("dev@x.example", -9)
    estimate.remember("dev@x.example", {"low": 1, "high": 2, "mid": 2}, "full_kitchen"); assert followups.candidates()[0] == []

def test_nudge_topic_matches_its_estimate():
    letter("m", "Dev", "dev@x.example", "backsplash", -20, "Backsplash idea"); letter("m2", "Dev", "dev@x.example", "And a countertop", -10, "Countertop too"); sent("dev@x.example", -9)
    estimate.remember("dev@x.example", {"low": 1, "high": 2, "mid": 2}, "countertop"); assert followups.candidates()[0][0]["topic"] == "Countertop too"

def test_past_visit_does_not_block_nudge():
    letter("m", "Dev", "dev@x.example", "New kitchen", -30); sent("dev@x.example", -9); estimate.remember("dev@x.example", {"low": 1, "high": 2, "mid": 2}, "full_kitchen")
    write_json("calendar.json", {"events": [{"date": D(-20), "time": "16:30", "kind": "visit", "contact": "dev@x.example"}], "offered": {}}); assert followups.candidates()[0]

def test_two_sam_lees_are_two_clients():
    book([inv("1", "Sam Lee", "sam@a.example", 1400, -100, -100, -120), inv("2", "Sam Lee", "sam@b.example", 1400, -90, -90, -110)])
    ok, sk = offers.candidates(T); assert {x["contact"] for x in ok + sk} == {"sam@a.example", "sam@b.example"}

def test_cents_do_not_block_a_reminder(fake):
    fake([("invoice #118", lambda p: {"subject": "s", "body": "Hi Priya, invoice #118 for " + ("$850.50" if "$850.50" in p else "$850") + " is still open.\n\nAlex"})])
    book([inv(due=-3, amt=850.5)]); assert money.chase()

def test_payment_after_the_balance_date_counts():
    book([inv(due=-2, paid=-1, amt=850)], [], 1000, -3); assert money.forecast()["start"] == 1850

def test_monthly_bill_since_the_balance_date_counts():
    book([], [{"payee": "Rent", "amount": 900, "due": D(-2), "recurring": "monthly"}], 800, -5); f = money.forecast(10); assert f["short"]["gap"] == 100 and f["timeline"][0]["date"] == D(0)

def test_evening_is_still_the_same_day(monkeypatch):
    import time; monkeypatch.setenv("TZ", "America/Los_Angeles"); time.tzset()
    row = {"status": "done", "due": "2026-12-04", "closed": "2026-12-05T02:30:00+00:00"}  # 6:30 pm on the 4th in Portland
    assert calibration.slip_days(row) == 0

def test_a_real_mailbox_is_answered(fake, monkeypatch):
    """The header says "Fri, 25 Dec 2026 08:12:00 -0800"; the rest of Kept reads days as YYYY-MM-DD."""
    now = datetime.now(timezone.utc)
    head = lambda d: d.strftime("%a, %d %b %Y %H:%M:%S +0000")
    raw = {b"41": f"From: Dev <dev@x.example>\nSubject: Kitchen\nDate: {head(now)}\n\nNew kitchen please".encode(),
           b"57": f"From: Ann <ann@x.example>\nSubject: Kitchen\nDate: {head(now - timedelta(days=20))}\n\nOld one".encode()}

    class Box:
        def __init__(self, *a, timeout): pass
        def login(self, *a): pass
        def select(self, *a, **k): pass
        def logout(self): pass
        def response(self, what): return what, [b"1"]
        def uid(self, what, a, b): return "OK", ([b"41 57"] if what == "search" else [(b"1 (UID %s BODY[]<0> {9}" % n.encode(), raw[n.encode()]) for n in a.split(",")])
    monkeypatch.setattr(mail.imaplib, "IMAP4_SSL", Box)
    monkeypatch.setattr(mail.settings, "demo", False)
    monkeypatch.setattr(mail.settings, "smtp_host", "smtp.x.example")
    got = mail.inbox()
    assert [m["id"] for m in got] == ["uid:41", "uid:57"] and got[0]["date"] == D(0)
    write_json("labels.json", {i: {"kind": "lead", "needs_reply": True} for i in ("uid:41", "uid:57")})
    fake([])
    sent("dev@x.example", 0)  # our answer to their morning email doesn't answer the one they sent after it
    rows = read_json("approvals.json", [])
    rows[0]["finished"] = (now - timedelta(hours=1)).isoformat(timespec="seconds")
    write_json("approvals.json", rows)
    assert reply.answer_new()["considered"] == 1

def test_guarantee_that_ran_out_is_not_free_work(fake):
    (data_dir()/"contracts").mkdir(exist_ok=True); (data_dir()/"contracts"/"j@x.example.md").write_text("Fixing leaks or defects in the delivered work for 60 days after completion.")
    write_json("ledger.json", [{"id": "z", "text": "Install Jordan's countertop and sink", "who": "J", "contact": "j@x.example", "due": D(-200), "closed": D(-200)+"T16:00:00+00:00", "status": "done", "direction": "i_owe", "created": D(-210), "source": ""}])
    q = {"request": "Fix the leak", "verdict": "in_scope", "agreement_quote": "Fixing leaks or defects in the delivered work for 60 days after completion", "email_quote": "fix the leak under the sink", "reason": "covered"}
    fake([("List each piece of WORK", {"requests": [q]})]); r = scope.review(letter("n", "J", "j@x.example", "Could you fix the leak under the sink?")); assert r["requests"][0]["verdict"] != "in_scope"

def test_a_small_invoice_is_not_called_the_fix():
    book([inv("9", "Lia", "l@x.example", 1600, -90, -80), inv("10", "Lia", "l@x.example", 60, 1)], [{"payee": "Rent", "amount": 3000, "due": D(2)}])
    f = money.forecast(); assert [x["amount"] for x in f["fix"]] == [60] and f["fix_closes"] is False


# ---- the other side of each rule: what must keep working
def test_a_client_who_is_only_a_little_late_is_still_expected():
    book([inv("1", due=-60, paid=-48), inv(due=-2)]); assert [e["date"] for e in money.forecast()["timeline"]] == [D(10)]

def test_half_an_invoice_is_not_the_invoice():
    book([inv(due=-5)])
    r = ledger.add("Priya pays half of invoice #118", who="Priya Shah", contact="priya@x.example", due=D(1), direction="owed_to_me")
    r2 = ledger.add("Priya pays the rest of invoice #118", who="Priya Shah", contact="priya@x.example", due=D(20), direction="owed_to_me")
    assert r["id"] != r2["id"]; ledger.close(r["id"], "done", "half arrived"); assert not money.load()["invoices"][0]["paid_on"]

def test_the_same_payment_said_twice_is_one_promise():
    a = ledger.add("Pay invoice #118", who="Priya", contact="priya@x.example", due=D(1), direction="owed_to_me")
    assert ledger.add("Priya pays invoice #118", who="Priya", contact="priya@x.example", due=D(4), direction="owed_to_me")["id"] == a["id"]

def test_this_months_rent_paid_next_months_is_not():
    book([], [{"payee": "Rent", "amount": 900, "due": D(0), "recurring": "monthly", "paid": True}], 500); f = money.forecast(35)
    assert len(f["timeline"]) == 1 and f["short"]["gap"] == 400

def test_a_guarantee_still_running_stays_covered():
    for ago, over in ((20, False), (61, True)):
        write_json("ledger.json", [{"id": "z", "text": "Install the countertop", "who": "J", "contact": "", "due": D(-ago), "closed": D(-ago) + "T18:00:00+00:00", "status": "done"}])
        assert bool(scope._guarantee_ended("Fixing leaks", "Included:\n- Fixing leaks or defects for 60 days after completion.", "j@x.example", "J")) is over
    write_json("ledger.json", []); assert not scope._guarantee_ended("Fixing leaks", "- Fixing leaks for 60 days after completion.", "j@x.example", "J")

def test_a_repair_visit_and_a_measuring_visit_are_two():
    s = lambda n, f: {"date": D(n), "time": "16:30", "label": "x", "for": f}
    schedule.book(s(3, "repair visit"), "Dev", "dev@x.example", "hinge"); schedule.book(s(5, "measuring visit"), "Dev", "dev@x.example", "counter")
    assert len(schedule.load()["events"]) == 2

def test_a_day_in_a_reply_updates_the_promise_it_is_about():
    a = ledger.add("Send Maria the revised quote with the quartz countertop", who="Maria Lopez", contact="maria@x.example", due=D(1))
    ledger.promised_in_reply("send the quartz countertop quote", who="Maria Lopez", contact="maria@x.example", due=D(4), source="m", quote="q")
    assert [(r["id"], r["due"]) for r in ledger.items("open")] == [(a["id"], D(4))]

def test_a_closed_promise_is_not_apologised_for():
    r = ledger.add("Send Maria the layout", who="Maria", contact="maria@x.example", due=D(0))
    q = approvals.propose("send_email", {"to": "maria@x.example", "subject": "s", "body": "Sorry, today"}, summary="s", why="w", ledger_id=r["id"])
    ledger.close(r["id"], "done", "handed it over in person"); assert approvals.decide(q["id"], True)["status"] == "replaced"

def test_the_reminder_ladder_goes_on_after_a_no(fake):
    fake([("invoice #118", MAIL)]); book([inv(due=-3)]); approvals.decide(money.chase()[0]["id"], False)
    book([inv(due=-9)]); assert money.chase()[0]["args"]["step"] == "firm"

def test_a_lead_visited_and_quiet_is_not_offered_another_measuring(fake):
    letter("m", "Dev", "dev@x.example", "New kitchen", -30); sent("dev@x.example", -12)
    estimate.remember("dev@x.example", {"low": 1000, "high": 2000, "mid": 1500}, "full_kitchen")
    write_json("calendar.json", {"events": [{"date": D(-9), "time": "16:30", "kind": "visit", "contact": "dev@x.example"}], "offered": {}})
    fb = fake([("Write a short, warm check-in", {"subject": "s", "body": "Hi Dev, how is your thinking going? No rush at all.\n\nAlex"})])
    assert followups.propose()["drafted"] and "don't offer a visit" in fb.calls[-1][1]

def test_a_no_to_moving_a_deadline_is_not_asked_again_tomorrow(fake):
    rows = [ledger.add(t, who=w, contact=c, due=D(0)) for t, w, c in [("Send Maria the layout", "Maria", "maria@x.example"), ("Call Bob back", "Bob", ""), ("Order the sink", "Al", "")]]
    fake([("Pick the ONE whose", {"move_id": rows[0]["id"], "new_due": D(4), "reason": "r", "subject": "s", "body": "Hi Maria, could I send the layout a few days later?\n\nAlex"})])
    approvals.decide(agent.weigh_overload()["id"], False)
    assert ledger.get(rows[0]["id"])["due"] == D(0) and agent.weigh_overload() is None

def test_money_that_came_today_does_not_vanish():
    book([inv(due=-2)], [{"payee": "Rent", "amount": 1200, "due": D(3)}], 1000)
    r = ledger.add("Priya pays invoice #118", who="Priya Shah", contact="priya@x.example", due=D(0), direction="owed_to_me")
    ledger.close(r["id"], "done", "she paid by check"); f = money.forecast()
    assert f["start"] == 1850 and not f["short"]
    book([inv(due=-2, paid=0)], [], 1000); assert money.forecast()["start"] == 1000  # the owner wrote both down today


# ---- the same rules on the words real models used (live run, 25 Dec)
@pytest.mark.parametrize("quote,due,yes", [
    ("I'll send the revised quote by Wednesday, October 28.", "2026-10-28", True),
    ("I will send you the colour samples tomorrow.", "2026-10-25", True),
    ("I'm late on the revised quote; you'll have it by Monday, Oct 26.", "2026-10-26", True),
    ("Monday, November 2 I can send you a written quote for the full remodel.", "2026-11-02", True),
    ("I can do a free measuring visit Monday, Oct 26 at 5:30 pm, Tuesday, Oct 27 at 4:30 pm.", "2026-10-26", False),
    ("I have these times: Tuesday, Oct 27 at 4:30 pm or Thursday, Oct 29 at 4:30 pm. Let me know which works, and I'll confirm.", "2026-10-27", False),
    ("If you have measurements, send them along by Monday, November 2 and I'll tighten up the number.", "2026-11-02", False),
])
def test_only_a_day_alex_gives_himself_is_a_promise(quote, due, yes):
    assert reply._gives_a_day({"quote": quote, "due": due, "when_words": "tomorrow" if "tomorrow" in quote else ""}, "Hi Dana, " + quote + " Alex", date(2026, 10, 24)) is yes

def test_a_visit_moves_whatever_the_model_called_it():
    s = lambda n, f: {"date": D(n), "time": "16:30", "label": "x", "for": f}
    schedule.book(s(3, "measuring visit"), "Dana", "dana@x.example", "kitchen"); ledger.add("Dana attends the visit", who="Dana", contact="dana@x.example", due=D(3), direction="owed_to_me")
    ev = schedule.book(s(6, "visit"), "Dana", "dana@x.example", "question")
    assert ev["moved_from"] and [e["date"] for e in schedule.load()["events"]] == [D(6)] and {r["due"] for r in ledger.items("open")} == {D(6)}

def test_the_quote_they_wait_for_is_one_row_however_it_is_called():
    a = ledger.add("Send Maria the revised quote with the quartz countertop option", who="Maria Lopez", contact="maria@x.example", due=D(-1))
    ledger.promised_in_reply("I'm behind on the revised quote and will send it by Monday", who="Maria Lopez", contact="maria@x.example", due=D(4), source="m", quote="q")
    assert [(r["id"], r["due"]) for r in ledger.items("open")] == [(a["id"], D(4))]


# ---- the turn of the year: from mid-December every visit offered in January read as last January and was held back
def test_january_in_december_is_next_week():
    from kept import validators as v
    t = date(2026, 12, 29)
    say = lambda s: v.honest_email(f"Hi Dana, {s}\n\nAlex", recipient_first="Dana", owner_first="Alex", today=t)
    assert say("I can come Monday, January 4 at 4:30 pm.") and say("I'll send the quote by 1/5.")
    assert not say("I'll send it by December 20.")          # that one has passed
    assert not say("I'll come Tuesday, January 5th, or Friday, January 5.")  # the 5th is a Tuesday
    assert v.resolve_when("by Jan 4", t) == date(2027, 1, 4) and v.resolve_when("by 1/5", t) == date(2027, 1, 5)
    assert v.dates_in("since December 20", date(2027, 1, 3)) == [date(2026, 12, 20)]

def test_a_signed_client_asking_for_more_is_checked_against_the_agreement(fake):
    (data_dir()/"contracts").mkdir(exist_ok=True); (data_dir()/"contracts"/"maria@x.example.md").write_text("Laminate countertops. Not included: backsplash tile.")
    q = {"request": "Tile the backsplash behind the stove", "verdict": "out_of_scope", "agreement_quote": "Not included: backsplash tile", "email_quote": "tile the backsplash behind the stove", "reason": "x", "hours_low": 4, "hours_high": 6}
    fake([("Classify this email", {"kind": "lead", "needs_reply": True, "one_line": "wants a backsplash"}), ("List each piece of WORK", {"requests": [q]}),
          ("Find two kinds of promise", {"mine": [{"text": "Tile Maria's backsplash behind the stove", "due": None, "quote": "tile the backsplash behind the stove"}], "theirs": []})])
    one = agent._triage_one(letter("n", "Maria", "maria@x.example", "Could you tile the backsplash behind the stove?"))
    assert one["cls"]["kind"] == "client" and one["scope"]["requests"][0]["verdict"] == "out_of_scope" and ledger.items("open") == []

def test_it_is_the_quote_named_earlier_in_the_sentence(fake):
    a = ledger.add("Send Maria the revised quote", who="Maria", contact="maria@x.example", due=D(-1)); d = T + timedelta(days=3)
    said = f"I'll send it by {d:%A}, {d:%b} {d.day}"
    fake([("You draft replies for", {"subject": "Re", "body": f"Hi Maria, sorry, I'm late on the revised quote; {said}.\n\nAlex"}),
          ("List every promise", {"promises": [{"text": said, "due": d.isoformat(), "when_words": f"by {d:%A}, {d:%b} {d.day}", "quote": said}]})])
    r = reply.draft_reply(letter("m", "Maria", "maria@x.example", "How is the quote coming along?"), {"one_line": "x"}, None)
    approvals.decide(r["approval"]["id"], True)
    assert [(x["id"], x["due"]) for x in ledger.items("open")] == [(a["id"], d.isoformat())]
