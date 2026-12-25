"""Second round of fixes (Dec 2026): one promise split in two by a name, a month-end bill that
broke the dashboard, and two customers with the same name sharing a payment habit. Synthetic data only."""
from datetime import date

import pytest

from kept import democlock, ledger, money, store


# --------------------------------------------------------------------------- one promise, one row
NINA = dict(who="Nina Ellis", contact="client@example.com", direction="owed_to_me")


def test_naming_the_owner_in_the_wording_does_not_split_one_promise():
    a = ledger.add("Nina Ellis sends the appliance dimensions", due="2026-11-08", **NINA)
    b = ledger.add("Nina Ellis sends Alex Rivera the appliance dimensions", due="2026-11-08", **NINA)
    assert b["id"] == a["id"]
    assert len(ledger.items("open")) == 1


def test_a_later_new_date_moves_the_one_promise_and_keeps_the_old_date_in_history():
    ledger.add("Nina Ellis sends the appliance dimensions", due="2026-11-08", **NINA)
    ledger.add("Nina Ellis sends Alex Rivera the appliance dimensions", due="2026-11-08", **NINA)
    ledger.add("Nina sends Alex the appliance dimensions", due="2026-12-21", **NINA)
    rows = ledger.items("open")
    assert len(rows) == 1 and rows[0]["due"] == "2026-12-21"
    assert "was 2026-11-08" in rows[0]["history"][-1]["event"]


def test_me_and_the_owners_name_are_the_same_recipient():
    a = ledger.add("Nina sends me the appliance dimensions", due="2026-11-08", **NINA)
    b = ledger.add("Nina Ellis sends Alex the appliance dimensions", due="2026-11-08", **NINA)
    c = ledger.add("Nina Ellis sends Alex's team the appliance dimensions", due="2026-11-08", **NINA)
    assert b["id"] == a["id"]
    assert c["id"] != a["id"]  # "team" is a word of the promise, not a name: kept apart on purpose


def test_two_different_promises_from_the_same_sender_stay_two():
    a = ledger.add("Nina Ellis sends the appliance dimensions", due="2026-11-08", **NINA)
    b = ledger.add("Nina Ellis sends Alex Rivera the cabinet dimensions", due="2026-11-08", **NINA)
    c = ledger.add("Nina Ellis sends the appliance dimensions to the electrician", due="2026-11-08", **NINA)
    assert len({a["id"], b["id"], c["id"]}) == 3


def test_a_third_persons_name_is_not_ignored():
    # sending something to someone else is a different promise, not a rewording
    a = ledger.add("Nina Ellis sends Alex Rivera the appliance dimensions", due="2026-11-08", **NINA)
    b = ledger.add("Nina Ellis sends Jo Park the appliance dimensions", due="2026-11-08", **NINA)
    assert a["id"] != b["id"]


def test_same_wording_from_another_address_or_direction_stays_separate():
    a = ledger.add("Nina Ellis sends the appliance dimensions", due="2026-11-08", **NINA)
    b = ledger.add("Nina Ellis sends Alex Rivera the appliance dimensions", due="2026-11-08",
                   who="Nina Ellis", contact="other@example.com", direction="owed_to_me")
    c = ledger.add("Send Nina Ellis the appliance dimensions", due="2026-11-08",
                   who="Nina Ellis", contact="client@example.com", direction="i_owe")
    assert len({a["id"], b["id"], c["id"]}) == 3


# --------------------------------------------------------------------------- month-end bills
def _rent(due: str, balance: float = 200, as_of: str = "2027-01-30", **extra):
    store.write_json("money.json", {"balance": balance, "as_of": as_of, "invoices": [],
                                    "bills": [{"payee": "Synthetic rent", "amount": 500, "due": due,
                                               "recurring": "monthly", **extra}]})


def _rent_days(f):
    return [e["date"] for e in f["timeline"] if e["what"] == "Synthetic rent"]


def test_a_monthly_bill_on_the_31st_does_not_crash_the_forecast():
    _rent("2027-01-31")
    f = money.forecast(30, today=date(2027, 1, 30))
    assert _rent_days(f) == ["2027-01-31", "2027-02-28"]
    assert f["short"] == {"date": "2027-01-31", "gap": 300.0, "because": "Synthetic rent"}
    assert _rent_days(money.forecast(1, today=date(2027, 1, 30))) == ["2027-01-31"]


def test_month_end_bill_keeps_its_billing_day_after_a_short_month():
    # Jan 31 -> Feb 28 -> Mar 31 -> Apr 30: the short month doesn't drag later months to the 28th
    _rent("2027-01-31")
    assert _rent_days(money.forecast(100, today=date(2027, 1, 30))) == \
        ["2027-01-31", "2027-02-28", "2027-03-31", "2027-04-30"]


def test_leap_year_february_gets_the_29th():
    _rent("2028-01-30", as_of="2028-01-15")
    assert _rent_days(money.forecast(75, today=date(2028, 1, 15))) == ["2028-01-30", "2028-02-29", "2028-03-30"]
    _rent("2027-01-29", as_of="2027-01-15")
    assert _rent_days(money.forecast(75, today=date(2027, 1, 15))) == ["2027-01-29", "2027-02-28", "2027-03-29"]


def test_an_old_month_end_bill_lands_inside_the_window_only():
    # first billed long ago; only the occurrences inside today..end are listed, December crosses the year
    _rent("2025-08-31", as_of="2026-11-20")
    assert _rent_days(money.forecast(45, today=date(2026, 11, 20))) == ["2026-11-30", "2026-12-31"]


def test_a_monthly_bill_marked_paid_is_paid_for_that_month_only():
    _rent("2027-01-31", paid=True)
    assert _rent_days(money.forecast(60, today=date(2027, 1, 30))) == ["2027-02-28", "2027-03-31"]


@pytest.fixture
def held_on_jan_30():
    democlock.install()
    democlock.set_today(date(2027, 1, 30))
    yield
    democlock.set_today(None)
    democlock.uninstall()


def test_the_dashboard_still_opens_with_a_month_end_bill(held_on_jan_30):
    from fastapi.testclient import TestClient
    from kept import web
    _rent("2027-01-31")
    r = TestClient(web.app, raise_server_exceptions=False).get("/api/state")  # no lifespan: nothing is scheduled, no model is called
    assert r.status_code == 200
    assert r.json()["cash"]["short"] == {"date": "2027-01-31", "gap": 300.0, "because": "Synthetic rent"}


# --------------------------------------------------------------------------- whose payment habit
def _two_customers(second_client="Synthetic Client", second_contact="two@example.com"):
    store.write_json("money.json", {
        "balance": 100, "as_of": "2027-01-01",
        "invoices": [
            {"number": "1", "client": "Synthetic Client", "amount": 500, "contact": "one@example.com",
             "issued": "2026-10-01", "due": "2026-11-01", "paid_on": "2026-12-11"},
            {"number": "2", "client": second_client, "amount": 500, "contact": second_contact,
             "issued": "2026-12-05", "due": "2027-01-05", "paid_on": None}],
        "bills": [{"payee": "Synthetic rent", "amount": 400, "due": "2027-01-06"}]})


def _receipt(f, number):
    return next(e["date"] for e in f["timeline"] if e.get("invoice") == number)


def test_two_customers_with_the_same_name_do_not_share_a_payment_habit():
    _two_customers()
    f = money.forecast(60, today=date(2027, 1, 1))
    assert _receipt(f, "2") == "2027-01-05"  # was Feb 14: customer one's 40 late days
    assert f["short"] is None
    inv2 = money.load()["invoices"][1]
    assert money.payment_habit(inv2) == {"paid": 0, "typical_days_late": 0}


def test_one_customer_who_changed_their_name_keeps_their_habit():
    _two_customers(second_client="Synthetic Client Ltd", second_contact="One@Example.com ")
    f = money.forecast(60, today=date(2027, 1, 1))
    assert _receipt(f, "2") == "2027-02-14"
    assert money.payment_habit(money.load()["invoices"][1])["typical_days_late"] == 40


def test_a_display_name_alone_answers_only_when_it_means_one_customer():
    _two_customers()
    assert money.payment_habit("Synthetic Client") == {"paid": 0, "typical_days_late": 0}  # two customers: no guess
    _two_customers(second_client="Other Client")
    assert money.payment_habit("Synthetic Client")["typical_days_late"] == 40


def test_invoices_without_an_address_fall_back_to_the_name():
    store.write_json("money.json", {"balance": 0, "as_of": "2027-01-01", "bills": [], "invoices": [
        {"number": "1", "client": "Cash Client", "amount": 100, "due": "2026-11-01", "paid_on": "2026-11-11"},
        {"number": "2", "client": "cash  client", "amount": 100, "contact": "", "due": "2027-01-05", "paid_on": None}]})
    assert money.payment_habit(money.load()["invoices"][1])["typical_days_late"] == 10


def test_the_dashboard_shows_each_invoice_its_own_customers_habit():
    from fastapi.testclient import TestClient
    from kept import web
    _two_customers()
    st = TestClient(web.app).get("/api/state").json()
    assert st["habits"]["1"]["typical_days_late"] == 40
    assert st["habits"]["2"] == {"paid": 0, "typical_days_late": 0}
