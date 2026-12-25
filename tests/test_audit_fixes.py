"""Two bugs from a long run (120 scenarios, Dec 2026):
a declined day was booked, and promises were matched by display name instead of address."""
from datetime import date, timedelta

import pytest

from kept import ledger, schedule

ADDR = "jo@example.com"


@pytest.fixture
def offered():
    d = date(2026, 12, 16)  # a Wednesday
    slots = [{"date": d.isoformat(), "time": "16:30", "label": "Wednesday, Dec 16 at 4:30 PM"},
             {"date": (d + timedelta(days=1)).isoformat(), "time": "17:30", "label": "Thursday, Dec 17 at 5:30 PM"}]
    schedule.offer(ADDR, slots)
    return slots


@pytest.mark.parametrize("text", [
    "Sorry, Wednesday doesn't work for me.",
    "Wednesday is no good, I'm away.",
    "I can't do Wednesday or Thursday.",
    "Unfortunately Thursday won't work either, and not Wednesday.",
    "I’m busy Wednesday.",
])
def test_decline_books_nothing(offered, text):
    assert schedule.match_pick(ADDR, text) is None


@pytest.mark.parametrize("text,want", [
    ("Wednesday works!", 0),
    ("Wednesday doesn't work, but Thursday at 5:30 is perfect.", 1),
    ("No problem, Thursday works for me.", 1),
    ("Let's do Thursday instead.", 1),
    ("Wednesday at 4:30 please", 0),
])
def test_accept_still_books(offered, text, want):
    assert schedule.match_pick(ADDR, text) == offered[want]


def test_same_name_two_addresses_keep_their_own_deadlines():
    a = ledger.add("Send the revised quote", who="Sam Lee", contact="sam@lee.example", due="2026-12-10")
    b = ledger.add("Send the revised quote", who="Sam Lee", contact="sam@other.example", due="2026-12-18")
    assert a["id"] != b["id"]
    rows = {r["id"]: r for r in ledger._all()}
    assert rows[a["id"]]["due"] == "2026-12-10"


def test_same_address_still_one_promise():
    a = ledger.add("Send the revised quote", who="Sam Lee", contact="sam@lee.example", due="2026-12-10")
    b = ledger.add("Send the revised quote", who="Sam", contact="SAM@lee.example", due="2026-12-12")
    assert a["id"] == b["id"] and b["due"] == "2026-12-12"


def test_nameless_info_addresses_are_different_people():
    a = ledger.add("Call back about the order", who="info", contact="info@cafe-one.example", due="2026-12-10")
    b = ledger.add("Call back about the order", who="info", contact="info@cafe-two.example", due="2026-12-20")
    assert a["id"] != b["id"]


from kept.intake import _counter_is_the_job  # noqa: E402


@pytest.mark.parametrize("said,counter", [
    ("We want new quartz countertops. We'll keep the existing tile backsplash.", True),
    ("Replace our countertops, the backsplash can stay", True),
    ("New backsplash behind the counters please", False),
    ("We'd like a new tile backsplash, counters stay as is", False),
    ("Looking at the backsplash", False),
    ("Could you replace the laminate counters and maybe the backsplash too", True),
])
def test_counter_or_splash(said, counter):
    assert _counter_is_the_job(said) is counter


def test_countertop_size_is_not_rounded_up_before_pricing():
    from kept import estimate
    from kept.seed import seed
    seed(force=True)
    e = estimate.preliminary("countertop", {"countertop_sqft": 24.6}, material="quartz")
    line = e["lines"][0]
    assert line["qty"] == 24.6 and line["total"] == round(24.6 * line["price"])
    whole = estimate.preliminary("countertop", {"countertop_sqft": 30}, material="quartz")["lines"][0]
    assert whole["qty"] == 30 and isinstance(whole["qty"], int)


def test_area_from_length_by_width_counts_as_their_number(fake):
    from kept import intake
    from kept.seed import seed
    seed(force=True)
    fake([("say what job it is", {"job": "countertop", "what": "new quartz counter",
                                  "sizes": {"countertop_sqft": 25}, "material": "quartz"})])
    m = {"id": "you:t9", "from": "Jo Rivera <jo@example.com>", "subject": "Counter", "date": "2026-12-09",
         "body": "We'd like a new quartz countertop, it's 10 ft by 2.5 ft."}
    plan = intake.assess(m)
    assert plan.get("estimate") and plan["estimate"]["sizes_from"] == "your numbers"
    assert plan["estimate"]["lines"][0]["qty"] == 25


def test_a_size_they_never_wrote_still_does_not_count(fake):
    from kept import intake
    from kept.seed import seed
    seed(force=True)
    fake([("say what job it is", {"job": "countertop", "what": "new counter", "sizes": {"countertop_sqft": 40}})])
    m = {"id": "you:t10", "from": "Jo Rivera <jo@example.com>", "subject": "Counter", "date": "2026-12-09",
         "body": "We'd like a new countertop, it's 10 ft by 2.5 ft."}
    assert not intake.assess(m).get("estimate")


def test_reworded_promise_from_the_same_address_is_one_row():
    a = ledger.add("Send Sam the revised quote", who="Sam Lee", contact="sam@lee.example", due="2026-12-10")
    b = ledger.add("Send Sam the updated quote", who="Sam Lee", contact="sam@lee.example", due="2026-12-11")
    assert a["id"] == b["id"]


def test_different_things_stay_separate_promises():
    a = ledger.add("Send Sam the revised quote", who="Sam Lee", contact="sam@lee.example", due="2026-12-10")
    b = ledger.add("Send Sam the revised drawings", who="Sam Lee", contact="sam@lee.example", due="2026-12-10")
    c = ledger.add("Send Sam the updated quote", who="Ana", contact="ana@ruiz.example", due="2026-12-10")
    assert len({a["id"], b["id"], c["id"]}) == 3


# 16 Dec live check: "on Friday, December 17" resolved to the coming Friday, and the UI said the words won
@pytest.mark.parametrize("words,want", [
    ("Thursday, December 17", date(2026, 12, 17)),
    ("by Thursday Dec 17", date(2026, 12, 17)),
    ("on Friday, December 17", date(2026, 12, 17)),
    ("Monday the 21st", date(2026, 12, 21)),
    ("Tuesday 12/22", date(2026, 12, 22)),
    ("by Friday", date(2026, 12, 4)),
    ("next Friday", date(2026, 12, 11)),
    ("Jan 5", date(2027, 1, 5)),
])
def test_written_date_beats_the_weekday_next_to_it(words, want):
    from kept.validators import resolve_when
    assert resolve_when(words, date(2026, 12, 3)) == want


def test_precheck_flags_a_weekday_that_does_not_match_the_date(fake, monkeypatch):
    from kept import precheck
    class Dec1(date):
        @classmethod
        def today(cls): return cls(2026, 12, 1)
    monkeypatch.setattr(precheck, "date", Dec1)
    fake([("List every promise", {"promises": [{
        "text": "Alex will measure the countertop", "due": "2026-12-17",
        "when_words": "on Friday, December 17",
        "quote": "I will be at your place on Friday, December 17 to measure the countertop"}]})])
    r = precheck.check("Hi Nina, I will be at your place on Friday, December 17 to measure the countertop.", "Nina")
    p = r["promises"][0]
    assert p["due"].endswith("-12-17")
    assert "Thursday" in p.get("weekday_wrong", "")
