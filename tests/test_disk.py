"""The disk is full while Kept works. First random weeks of it (tests/weeks_walk.py), then the cases one by one: a letter that
went out is never called unsent, one that can't be noted is never sent, and the owner is told which of the two it is."""
import builtins
import os

import httpx
import pytest
from fastapi.testclient import TestClient

from kept import approvals, ledger, store, web
from kept.store import append_audit, data_dir, read_audit, read_json, write_json
from kept.tools import mail, notify
from tests import weeks_walk


@pytest.mark.parametrize("seed", range(1, 7))
def test_random_weeks_on_a_disk_that_comes_and_goes(seed):
    why, log = weeks_walk.walk(seed, 15, disk=True)
    assert not why, f"number {seed}: {why}\n" + "\n".join(log[-25:])
    assert any("can't save" in x or "disk" in x for x in log) or seed != 1       # and it did get in the way


@pytest.fixture
def disk(monkeypatch):
    store.wiped()
    d = weeks_walk.Disk()
    monkeypatch.setattr(builtins, "open", d.opens)
    monkeypatch.setattr(os, "fdopen", d.fdopens)
    yield d
    d.full = False
    store.wiped()


def draft(to="dana@reed.example"):
    return approvals.propose("send_email", {"to": to, "subject": "Re", "body": "Hi Dana,\n\nThank you.\n\nAlex"}, summary=f"to {to}", why="x")["id"]


def outbox():
    return list((data_dir() / "outbox").iterdir())


def test_a_yes_that_cannot_be_noted_sends_nothing_and_can_be_said_again(disk):
    a, c = draft(), TestClient(web.app)
    disk.full = True
    r = c.post(f"/api/approvals/{a}/yes")
    assert r.status_code == 503 and "nothing was sent" in r.json()["detail"] and not outbox()
    disk.full = False
    assert c.post(f"/api/approvals/{a}/yes").json()["status"] == "done" and len(outbox()) == 1


def test_a_letter_that_went_out_is_never_called_unsent(disk, monkeypatch):
    def out(to, subject, body):
        disk.full = True                     # the letter has left, and now the disk fills up
        return f"sent to {to}"
    monkeypatch.setattr(mail, "_deliver", out)
    a, c = draft(), TestClient(web.app)
    r = c.post(f"/api/approvals/{a}/yes")
    assert r.status_code == 200 and r.json()["status"] == "done"
    assert c.get("/api/state").json()["decided"][0]["status"] == "done"          # shown so, though the disk doesn't know yet
    assert c.post(f"/api/approvals/{a}/yes").status_code == 409                   # and never twice
    disk.full = False
    append_audit("x")
    store.wiped()
    assert approvals.get(a)["status"] == "done"                                   # written as soon as it could be


def test_stopped_halfway_the_owner_is_sent_to_the_mailbox(disk):
    a = draft()
    rows = read_json(approvals.FILE, [])
    rows[-1]["status"] = "approved"          # the Yes was noted, then the machine went off
    write_json(approvals.FILE, rows)
    approvals.after_restart()
    row = approvals.get(a)
    assert row["status"] == "failed" and "Sent folder" in row["result"] and not outbox()


def test_a_promise_he_types_in_is_kept_or_refused(disk):
    c = TestClient(web.app)
    disk.full = True
    r = c.post("/api/ledger", json={"text": "Call Dana", "who": "Dana"})
    assert r.status_code == 503 and "can't save" in r.json()["detail"] and not ledger.items()


def test_half_a_line_does_not_shut_the_log(disk):
    append_audit("one")
    disk.full = True
    append_audit("llm", usd=.4, paid_day="2027-01-05")
    assert [a["kind"] for a in read_audit()] == ["one", "llm"]                    # money spent counts at once
    disk.full = False
    append_audit("three")
    store.wiped()
    assert [a["kind"] for a in read_audit()] == ["one", "llm", "three"]
    with open(data_dir() / "audit.jsonl", "a") as f:
        f.write('{"ts": "20')                # a power cut
    assert len(read_audit()) == 3


def test_a_late_yes_on_the_phone_still_counts(monkeypatch):
    """Telegram refuses to confirm a press after a few minutes. That used to stop every later press as well."""
    monkeypatch.setattr(notify, "enabled", lambda: True)
    chat = {"id": notify.settings.telegram_chat_id}

    def call(method, **k):
        if method == "answerCallbackQuery":
            raise httpx.HTTPStatusError("query is too old", request=httpx.Request("POST", "https://t.example"), response=httpx.Response(400))
        return {"result": [{"update_id": 7, "callback_query": {"id": "q", "data": "yes:abc", "message": {"chat": chat}}}]}
    monkeypatch.setattr(notify, "_call", call)
    assert notify.poll_decisions(0) == ([("abc", True)], 8)


def test_a_yes_on_the_phone_that_could_not_be_saved_is_told_there(disk, monkeypatch):
    said = []
    monkeypatch.setattr(notify, "tell", said.append)
    a = draft()
    disk.full = True
    web._from_phone(a, True)
    assert "nothing was sent" in said[0] and "still work" in said[0] and not outbox()
    disk.full = False
    web._from_phone(a, True)
    assert len(outbox()) == 1 and len(said) == 1
