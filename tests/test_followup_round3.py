"""Third round of fixes (Dec 2026): a shared finish word priced quartz as laminate, two clients got one visit slot, an
overdue bill fell out of the forecast. The rest are the same kinds of slip, found next to them."""
from datetime import date, timedelta

import pytest

from kept import estimate, money, schedule
from kept.store import data_dir, write_json

GUIDE = """## Price guide
- Countertop, laminate, polished: $40 per square foot
- Countertop, quartz, polished: $120 per square foot
- Countertop, granite, honed: $150 per square foot
- Backsplash, tile: $35.50 per square foot

## Payment plans
- For jobs from $4,500: 30% up front, the rest in 12 equal monthly payments

## Calendar
- Measuring visits: Weekdays at 9:30 and 16:30
"""


@pytest.fixture(autouse=True)
def notes():
    (data_dir() / "notes.md").write_text(GUIDE)


def _slot(days=3, time="16:30"):
    d = date.today() + timedelta(days=days)
    return {"date": d.isoformat(), "time": time, "label": f"{d:%A}, {d:%b} {d.day} at {time}"}


# ---- prices
@pytest.mark.parametrize("material,price", [
    ("polished quartz", 120), ("quartz, polished finish", 120), ("Quartz", 120), ("polished laminate", 40),
    ("polished granite", 150),   # granite only comes honed here: the material decides, not the finish
    ("polished", 40), ("", 40), ("something nice", 40),
])
def test_the_material_decides_not_a_word_two_rows_share(material, price):
    est = estimate.preliminary("countertop", {"countertop_sqft": 60}, material)
    assert est["mid"] == 60 * price


def test_a_price_keeps_its_cents():
    assert estimate.preliminary("backsplash", {"backsplash_sqft": 100}, "tile")["mid"] == 3550


@pytest.mark.parametrize("said,size", [("1,200 sq ft", 1200), ("about 12 ft", 12), ("24.6", 24.6), ("12, 14", 12)])
def test_a_thousands_comma_is_not_a_list(said, size):
    assert estimate._num(said) == size


def test_doors_and_drawers_still_add_up():
    assert estimate._num("8 upper doors, 6 lower doors, 4 drawers", add_up=True) == 18


@pytest.mark.parametrize("total", [4500, 4501, 7230, 9999, 18750, 31111])
def test_a_payment_plan_adds_up_to_the_price(total):
    p = estimate.payment_plan(total)
    assert p["deposit"] + p["monthly"] * p["months"] == total
    assert 0 <= p["deposit"] - total * 0.30 < p["months"]


def test_a_tiny_job_is_not_free():
    assert estimate.preliminary("countertop", {"countertop_sqft": 2}, "laminate")["low"] > 0


# ---- visits
def test_one_slot_one_client():
    s = _slot()
    for a in ("ann@x.example", "bob@x.example"):
        schedule.offer(a, [s])
    assert schedule.book(s, "Ann", "ann@x.example", "visit")
    assert schedule.book(s, "Bob", "bob@x.example", "visit") is None
    assert [e["who"] for e in schedule.load()["events"]] == ["Ann"]


def test_saying_yes_twice_books_once():
    s = _slot()
    first = schedule.book(s, "Ann", "ann@x.example", "visit")
    assert schedule.book(s, "Ann", "ann@x.example", "visit") == first
    assert len(schedule.load()["events"]) == 1


def test_a_day_that_has_gone_or_was_closed_is_not_booked():
    assert schedule.book(_slot(-2), "Ann", "ann@x.example", "visit") is None
    s = _slot()
    write_json("calendar.json", {"events": [{"date": s["date"], "all_day_visits_off": True}], "offered": {}})
    assert schedule.book(s, "Ann", "ann@x.example", "visit") is None


def test_a_leading_zero_is_the_same_time():
    s = _slot(time="9:30")
    write_json("calendar.json", {"events": [{"date": s["date"], "time": "09:30"}], "offered": {}})
    assert ("9:30", s["date"]) not in {(x["time"], x["date"]) for x in schedule.free_slots(9)}
    assert schedule.book(s, "Ann", "ann@x.example", "visit") is None


def test_january_14_is_not_january_1():
    slots = [{"date": "2027-01-01", "time": "16:30", "label": "Jan 1"}, {"date": "2027-01-04", "time": "16:30", "label": "Jan 4"}]
    schedule.offer("ann@x.example", slots)
    assert schedule.match_pick("ann@x.example", "January 14 at 4:30 works") is None
    assert schedule.match_pick("ann@x.example", "January 1 at 4:30 works") == slots[0]
    assert schedule.match_pick("ann@x.example", "Jan 1st works") == slots[0]


def test_half_past_two_is_not_half_past_four():
    assert not schedule._time_named("monday at 14:30", "4:30")
    assert schedule._time_named("monday at 4:30", "16:30")


def test_the_second_client_is_told_and_offered_other_times(fake):
    from kept import intake
    fake([("say what job it is", {"job": "countertop", "what": "new counter"})])
    s = _slot()
    for a in ("ann@x.example", "bob@x.example"):
        schedule.offer(a, [s])
    schedule.book(s, "Ann", "ann@x.example", "visit")
    plan = intake.assess({"id": "m1", "from": "Bob <bob@x.example>", "subject": "Visit", "body": f"{s['label'].split(',')[0]} works for me!"})
    assert "booked_label" not in plan and plan["slot_taken"] == s["label"]
    assert plan["slots"] and s["label"] not in [x["label"] for x in plan["slots"]]
    rules, _, must = intake.reply_rules(plan)
    assert "no longer free" in rules and "SLOTS" in must


# ---- cash
def _bills(balance, *bills):
    write_json("money.json", {"balance": balance, "invoices": [], "bills": list(bills)})
    return money.forecast(30, date(2027, 1, 10))


def test_an_overdue_unpaid_bill_is_still_owed():
    f = _bills(400, {"payee": "Lumber", "amount": 500, "due": "2027-01-05"})
    assert f["short"]["date"] == "2027-01-10" and f["short"]["gap"] == 100
    assert len(f["timeline"]) == 1


def test_a_paid_overdue_bill_is_not():
    assert _bills(400, {"payee": "Lumber", "amount": 500, "due": "2027-01-05", "paid": True})["timeline"] == []


def test_already_below_zero_is_short_today():
    assert _bills(-200)["short"] == {"date": "2027-01-10", "gap": 200, "because": "the balance today"}
