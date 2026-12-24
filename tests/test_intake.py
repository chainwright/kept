from datetime import date, timedelta

import pytest

from kept import intake, ledger, schedule
from kept.seed import seed


def _m(body, frm="Jo Rivera <jo@example.com>"):
    return {"id": "you:t1", "from": frm, "subject": "Kitchen", "date": date.today().isoformat(), "body": body}


def test_visit_slots_skip_sundays_and_taken_times():
    seed(force=True)
    slots = schedule.free_slots(3)
    assert len(slots) == 3 and all(date.fromisoformat(s["date"]).weekday() != 6 for s in slots)
    taken = {(e["date"], e.get("time")) for e in schedule.load()["events"] if e.get("time")}
    assert not any((s["date"], s["time"]) in taken for s in slots)


def test_small_repair_is_priced_now_by_code_with_the_minimum(fake):
    seed(force=True)
    fake([("say what job it is", {"job": "small_repair", "what": "loose hinge", "repair_hours": 0.5})])
    plan = intake.assess(_m("A cabinet door hangs from one hinge, can you fix it?"))
    assert plan["price"] == 170 and plan["hours"] == 2 and len(plan["slots"]) == 3  # times for the repair, no measuring
    rules, allowed, must = intake.reply_rules(plan)
    assert allowed == {170} and "170" in must and "SLOTS" in must and "matched" in rules and "2-hour minimum" in rules


def test_new_fronts_need_a_visit_and_the_pick_is_booked_by_code(fake):
    seed(force=True)
    fake([("say what job it is", {"job": "fronts", "what": "new fronts", "picked_time": ""})])
    plan = intake.assess(_m("We'd like new doors on our old cabinets."))
    assert plan["from_price"] == 4500 and len(plan["slots"]) == 3
    s = plan["slots"][1]
    day = s["label"].split(",")[0]
    fake([("say what job it is", {"job": "fronts", "what": "new fronts", "picked_time": f"{day} at {schedule.clock(s['time'])}"})])
    plan2 = intake.assess(_m(f"{day} at {schedule.clock(s['time'])} works for us!"))
    assert plan2["booked_label"] == s["label"]
    assert any(r["text"].startswith("Measuring visit at Jo's kitchen") for r in ledger.items("open"))
    assert s["date"] in [e["date"] for e in schedule.upcoming() if e.get("who") == "Jo Rivera"]


def test_estimate_comes_from_sizes_and_the_price_guide_and_a_no_gets_a_payment_plan(fake):
    seed(force=True)
    photo = {"shows": "a 1990s kitchen", "scope": "full_kitchen",
             "rough_sizes": {"cabinet_run_ft": 12, "countertop_sqft": 25, "backsplash_sqft": 30}}
    fake([("say what job it is", {"job": "full_kitchen", "what": "new kitchen", "sizes": {}, "material": ""})])
    plan = intake.assess(_m("We'd like a whole new kitchen, photo attached."), photo)
    est = plan["estimate"]
    assert est["mid"] == 12 * 1100 + 25 * 95 + 30 * 35 + 1200 + 600 and est["sizes_from"].startswith("your photo")
    rules, allowed, must = intake.reply_rules(plan)
    assert est["low"] in allowed and "PRELIMINARY" in rules
    fake([("say what job it is", {"job": "full_kitchen", "what": "too expensive", "price_objection": True})])
    plan2 = intake.assess(_m("That's way more than we can afford right now."))
    pp = plan2["payment_plan"]
    assert 0 <= pp["deposit"] - est["mid"] * 0.3 < 12 and pp["months"] == 12
    assert pp["deposit"] + pp["monthly"] * 12 == est["mid"]
    rules2, allowed2, must2 = intake.reply_rules(plan2)
    assert pp["monthly"] in allowed2 and "payment plan" in rules2


def test_their_own_numbers_beat_the_photo(fake):
    seed(force=True)
    photo = {"shows": "kitchen", "scope": "refresh", "rough_sizes": {"doors_and_drawers": 10}}
    fake([("say what job it is", {"job": "fronts", "what": "new fronts", "sizes": {"doors_and_drawers": 18}, "material": "solid wood"})])
    plan = intake.assess(_m("New solid wood doors please, we have 18 doors and drawers."), photo)
    assert plan["estimate"]["mid"] == 18 * 380 and plan["estimate"]["sizes_from"] == "your numbers"


def test_a_repair_for_a_client_under_contract_is_not_priced_separately(fake):
    seed(force=True)
    fake([("say what job it is", {"job": "small_repair", "what": "pantry door", "repair_hours": 1})])
    plan = intake.assess(_m("The pantry door doesn't close.", frm="Maria Lopez <maria@lopezhome.example>"), has_contract=True)
    assert plan.get("on_site") and "price" not in plan
    rules, allowed, must = intake.reply_rules(plan)
    assert not allowed and "don't put a price" in rules


def test_sizes_written_as_words_dont_crash_and_counts_add_up():
    from kept import estimate
    seed(force=True)
    assert estimate._num("8 upper doors, 6 lower doors, 4 drawers", add_up=True) == 18
    assert estimate._num("about 12 ft") == 12
    assert estimate._num("not sure") is None
    est = estimate.preliminary("fronts", {"doors_and_drawers": "8 upper doors, 6 lower doors, 4 drawers"})
    assert est["mid"] == 18 * 250


def _two_estimates(fake):
    """One customer, a $9,000 countertop, then a $5,000 backsplash. Both are over the $4,500 a payment plan starts from."""
    from kept import estimate
    seed(force=True)
    for mid, job in ((9000, "countertop"), (5000, "backsplash")):
        estimate.remember("jo@example.com", {"low": mid - 50, "high": mid + 50, "mid": mid, "lines": []}, job)
    # the model names the wrong project on purpose: it must not matter
    fake([("say what job it is", {"job": "backsplash", "what": "payment plan", "price_objection": True})])


@pytest.mark.parametrize("body,total", [
    ("Could we have a payment plan for the countertop?", 9000),
    ("The counters are too expensive for us at once, can we pay monthly?", 9000),
])
def test_a_payment_plan_is_for_the_project_they_name(fake, body, total):
    _two_estimates(fake)
    plan = intake.assess(_m(body))
    assert plan["estimate"]["mid"] == total and plan["payment_plan"]["total"] == total


@pytest.mark.parametrize("body", [
    "That's too much for us right now.",
    "The countertop and the backsplash together are too much for us.",
    "The new cabinet fronts are too expensive.",
    "We can't handle that price, it's too much.",
])
def test_when_the_project_is_not_certain_kept_asks_and_names_no_amount(fake, body):
    _two_estimates(fake)
    plan = intake.assess(_m(body))
    assert "payment_plan" not in plan and "estimate" not in plan and set(plan["which_estimate"]) == {"countertop", "backsplash"}
    rules, allowed, must = intake.reply_rules(plan)
    assert not allowed and "the countertop" in rules and "the backsplash" in rules and "$" not in rules


def test_the_subject_names_the_project_when_the_email_does_not(fake):
    _two_estimates(fake)
    plan = intake.assess({**_m("That's too much for us right now."), "subject": "Re: your countertop estimate"})
    assert plan["estimate"]["mid"] == 9000


def test_one_estimate_is_not_used_for_another_project_but_a_whole_kitchen_covers_its_parts(fake):
    from kept import estimate
    seed(force=True)
    fake([("say what job it is", {"job": "countertop", "what": "too much", "price_objection": True})])
    estimate.remember("jo@example.com", {"low": 550, "high": 650, "mid": 600, "lines": []}, "backsplash")
    assert intake.assess(_m("The countertop is too expensive."))["which_estimate"] == ["backsplash"]
    estimate.remember("ann@example.com", {"low": 11500, "high": 14100, "mid": 12800, "lines": []}, "full_kitchen")
    assert intake.assess(_m("The countertop is too expensive.", "Ann <ann@example.com>"))["payment_plan"]["total"] == 12800


def test_estimates_saved_before_the_change_still_work(fake):
    from kept import estimate
    from kept.store import write_json
    seed(force=True)
    fake([("say what job it is", {"job": "countertop", "what": "too much", "price_objection": True})])
    write_json(estimate.FILE, {"jo@example.com": {"low": 8900, "high": 9100, "mid": 9000, "lines": [], "job": "countertop", "ts": "2026-12-20T10:00:00"}})
    assert intake.assess(_m("Too much for us."))["payment_plan"]["total"] == 9000
    estimate.remember("jo@example.com", {"low": 550, "high": 650, "mid": 600, "lines": []}, "backsplash")
    assert intake.assess(_m("The countertop is too much."))["payment_plan"]["total"] == 9000
