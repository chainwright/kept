"""A draft waits, and the world goes on. Random weeks (weeks_walk) and the cases they found, one by one."""
from datetime import date, timedelta

import pytest

from kept import approvals, democlock, goodbye, ledger, schedule, still_true, web
from kept.seed import NOTES
from kept.store import data_dir, read_json, write_json
from kept.tools import mail
from tests import weeks_walk

MONDAY = date(2027, 5, 3)
DANA = "dana@reed.example"


@pytest.fixture
def day():
    (data_dir() / "notes.md").write_text(NOTES)
    write_json("inbox.json", [])
    democlock.install()
    democlock.set_today(MONDAY)
    yield lambda n: democlock.set_today(MONDAY + timedelta(days=n))
    democlock.uninstall()


def writes(i, body, sort=True, who="Dana Reed", addr=DANA):
    m = {"id": i, "from": f"{who} <{addr}>", "subject": "Kitchen", "date": democlock.DemoDate.today().isoformat(), "body": body}
    write_json("inbox.json", read_json("inbox.json", []) + [m])
    if sort:
        still_true.look()
        write_json("seen_mail.json", [x["id"] for x in read_json("inbox.json", [])])
    return m


def draft(body, to=DANA, **k):
    return approvals.propose("send_email", {"to": to, "subject": "Re", "body": body}, summary=f"to {to}", why="x", **k)


def outbox():
    return list((data_dir() / "outbox").iterdir())


@pytest.mark.parametrize("seed", range(1, 13))
def test_random_weeks(seed):
    why, log = weeks_walk.walk(seed, 20)
    assert not why, "\n".join([why, *log])


def test_a_time_that_has_passed_is_not_offered(day):
    s = schedule.free_slots(1)[0]
    writes("m1", "What would a kitchen cost?")
    a = draft(f"Hi Dana, I can come {s['label']}.", answers="m1", about={"slots": [s]})
    day(4)
    done = approvals.decide(a["id"], True)
    assert done["status"] == "replaced" and "has passed" in done["note"] and not outbox()
    assert still_true.refresh() == ["m1"] and still_true.refresh() == []   # to be answered again, once


def test_a_time_another_client_took_is_not_offered(day):
    s = schedule.free_slots(1)[0]
    a = draft(f"Hi Dana, I can come {s['label']}.", about={"slots": [s]})
    schedule.book(s, "Tom Baker", "tom@baker.example", "measuring visit")
    assert "Tom Baker has that time now" in approvals.decide(a["id"], True)["note"] and not outbox()


@pytest.mark.parametrize("body", ["It will arrive today.", "I'll call you tomorrow.", "Could you pay by Tuesday, May 4?", "The invoice is 9 days overdue."])
def test_yesterdays_words_do_not_go_out_later(day, body):
    a = draft(body)
    day(3)
    assert approvals.decide(a["id"], True)["status"] == "replaced" and not outbox()


def test_words_that_stay_true_do_go_out_later(day):
    a = draft("Hi Dana, how is the new kitchen holding up? I can call on Friday, May 14.")
    day(3)
    assert approvals.decide(a["id"], True)["status"] == "done" and len(outbox()) == 1


def test_a_letter_that_came_since_the_last_sort_is_noticed_at_yes(day):
    writes("m1", "What would a kitchen cost?")
    a = draft("Hi Dana, about $20,000.", answers="m1")
    writes("m2", "Forget the kitchen, just the counter please.", sort=False)
    assert approvals.decide(a["id"], True)["note"] == "they have written since" and not outbox()


def test_a_mailbox_that_does_not_answer_does_not_hold_the_yes_back(day, monkeypatch):
    a = draft("Hi Dana, thank you.")
    monkeypatch.setattr(mail, "inbox", lambda *a, fresh=False: (_ for _ in ()).throw(OSError("timed out")) if fresh else [])
    assert approvals.decide(a["id"], True)["status"] == "done"


def test_two_letters_in_one_second_leave_two_copies(day):
    for to in ("info@one.example", "info@two.example"):
        approvals.decide(draft("Thank you.", to=to)["id"], True)
    assert len(outbox()) == 2


def booked():
    s = schedule.free_slots(1)[0]
    schedule.book(s, "Dana Reed", DANA, "measuring visit")
    return ledger.add("Send Dana the drawings", who="Dana Reed", contact=DANA, due=s["date"])


def test_hired_someone_else_one_yes_clears_the_calendar_and_the_list(day):
    booked()
    ledger.add("Dana pays invoice #7", who="Dana Reed", contact=DANA, direction="owed_to_me")
    writes("m1", "Hi Alex, thank you for your time. We went with someone else.")
    [a] = goodbye.ask()
    assert goodbye.ask() == [] and schedule.upcoming() and "went with someone else" in a["why"]   # asked once, nothing changed yet
    assert draft("Sorry for the wait. It will arrive today.") is None
    assert approvals.decide(a["id"], True)["status"] == "done"
    assert schedule.upcoming() == [] and [r["text"] for r in ledger.items("open")] == ["Dana pays invoice #7"] and not outbox()


def test_alex_says_that_was_not_a_goodbye(day):
    booked()
    writes("m1", "We went with a different tile, the green one.")
    approvals.decide(goodbye.ask()[0]["id"], False)
    assert len(schedule.upcoming()) == 1 and len(ledger.items("open")) == 2 and goodbye.ask() == [] and draft("Green it is.")


def test_a_goodbye_with_a_question_is_a_conversation(day):
    booked()
    writes("m1", "We went with someone else for the counter. Could you still fix the hinge?")
    assert goodbye.ask() == [] and draft("Of course.")


def test_monday_the_tenth_is_not_monday_the_seventeenth(day):
    write_json("calendar.json", {"events": [], "offered": {DANA: [{"date": "2027-05-17", "time": "16:30", "label": "x"}]}})
    pick = lambda t, **k: schedule.match_pick(DANA, t, **k)
    assert not pick("Monday, May 10 at 4:30 pm works.") and not pick("Monday the 10th at 4:30 works.")
    assert pick("Monday, May 17 at 4:30 pm works.") and pick("Monday the 17th works.") and pick("Monday works.")
    assert not pick("Monday works.", written=date(2027, 5, 8)) and pick("Monday works.", written=date(2027, 5, 12))


def test_yes_to_a_stale_reply_writes_it_again(day, monkeypatch):
    from fastapi import BackgroundTasks

    from kept import reply
    writes("m1", "What would a kitchen cost?")
    a = draft("It will arrive today.", answers="m1")
    day(1)
    again, later = [], BackgroundTasks()
    monkeypatch.setattr(reply, "answer_new", lambda ids: again.append(ids))
    assert web.decide(a["id"], "yes", later)["status"] == "replaced"
    for t in later.tasks:
        t.func(*t.args)
    assert again == [["m1"]]


def test_the_morning_takes_back_what_is_no_longer_true(day, fake):
    from kept import agent
    a = draft("Sorry for the wait. It will arrive today.")
    day(1)
    fake([])
    agent.run_day()
    assert approvals.get(a["id"])["status"] == "replaced"   # else it blocks every other letter to Dana


def test_one_reply_answers_both_letters(day, fake):
    from kept import reply
    writes("m1", "Do you work with walnut?")
    writes("m2", "And what would a new kitchen cost?")
    write_json("labels.json", {i: {"kind": "lead", "needs_reply": True} for i in ("m1", "m2")})
    model = fake([("You draft replies for", {"subject": "Re", "body": "Hi Dana,\n\nYes, I do.\n\nAlex"})])
    assert reply.answer_new()["considered"] == 1
    p = next((p for _, p in model.calls if "You draft replies for" in p), "")
    assert "Do you work with walnut?" in p and "what would a new kitchen cost?" in p


def test_someone_with_a_visit_is_not_offered_three_more(day, fake):
    from kept import intake
    booked()
    fake([("say what job it is", {"job": "full_kitchen", "what": "a kitchen", "sizes": {"cabinet_run_ft": 20}})])
    plan = intake.assess(writes("m1", "What would a new kitchen with 20 feet of cabinets cost?"))
    assert not plan.get("slots") and plan["visit"] == schedule.label(schedule.upcoming()[0])
    assert "already booked" in intake.reply_rules(plan)[0]


def test_a_goodbye_that_says_kitchen_is_not_a_new_enquiry(day, fake):
    from kept import intake
    fake([("say what job it is", {"job": "full_kitchen"})])
    plan = intake.assess(writes("m1", "We went with someone else for the new kitchen."))
    assert not plan.get("slots") and "No price, no visit times" in intake.reply_rules(plan)[0]
