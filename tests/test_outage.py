"""The model service is out. Kept says whose problem that is, keeps unread mail unread, and doesn't keep people waiting."""
import httpx
import openai
import pytest
from fastapi.testclient import TestClient

from kept import agent, llm
from kept.llm import ModelDown, NebiusBackend, router
from kept.store import read_json, write_json
from kept.web import app


class Dead:
    def __init__(self, answers=()):
        self.answers, self.asked = dict(answers), 0

    def models(self):
        return []

    def complete(self, model, messages, *a):
        self.asked += 1
        for key, text in self.answers.items():
            if key in messages[-1]["content"]:
                return text, 10, 5
        raise ModelDown("the model service answered HTTP 503")


@pytest.fixture
def dead(monkeypatch):
    def use(**answers):
        b = Dead({k.replace("_", " "): v for k, v in answers.items()})
        monkeypatch.setattr(router, "backend", b)
        return b
    return use


def web():
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize("who", ["maria", "new"])
def test_a_visitors_email_is_not_blamed_and_not_kept_twice(dead, who):
    dead()
    before = read_json("inbox.json", [])
    r = web().post("/api/demo/mail", json={"who": who, "name": "Jo", "email": "jo@x.example",
                                           "subject": "Fronts", "body": "We would like new cabinet fronts, please."})
    assert r.status_code == 503
    assert "Nebius" in r.json()["detail"] and "isn't on your side" in r.json()["detail"]
    assert read_json("inbox.json", []) == before
    assert not read_json("abstained.json", [])       # no check failed: there was nothing to check


MAILS = [{"id": f"m{i}", "from": f"P{i} <p{i}@x.example>", "subject": f"S{i}", "date": "2026-10-20", "body": f"Body {i}"}
         for i in (1, 2)]


def test_an_outage_between_sorting_and_reading_keeps_the_email_unread(dead):
    # the sorter answered, the promise reader didn't: marking it seen would lose the promise for good
    write_json("inbox.json", MAILS[:1])
    write_json("seen_mail.json", [])
    dead(Classify_this_email='{"kind": "lead", "needs_reply": true, "one_line": "hi"}')
    with pytest.raises(ModelDown):
        agent.triage_inbox()
    assert read_json("seen_mail.json", []) == []


def test_mail_read_before_the_outage_is_kept(dead):
    write_json("inbox.json", MAILS)
    write_json("seen_mail.json", [])
    dead(**{"Body 1": '{"kind": "noise", "needs_reply": false, "one_line": "hi"}'})
    with pytest.raises(ModelDown):
        agent.triage_inbox()
    assert read_json("seen_mail.json", []) == ["m1"]


def test_running_the_morning_puts_the_recorded_one_back(dead):
    # the real snapshot: starting the run wipes it, together with the mark that says it was there
    from kept import approvals, snapshot
    snapshot.restore()
    waiting = len(approvals.pending())
    assert waiting
    b = dead()
    r = web().post("/api/run/day").json()["result"]
    assert r["triage"].startswith("stopped: the model service") and "money" not in r and b.asked
    assert len(approvals.pending()) == waiting


def _client(monkeypatch, error):
    monkeypatch.setattr(llm.settings, "nebius_api_key", "x")
    naps, tries = [], []
    monkeypatch.setattr("time.sleep", naps.append)
    b = NebiusBackend()

    def create(**kw):
        tries.append(1)
        raise error
    monkeypatch.setattr(b.client.chat.completions, "create", create)
    return b, naps, tries


REQ = httpx.Request("POST", "http://x")


def status(code):
    return openai.APIStatusError("no", response=httpx.Response(code, request=REQ), body=None)


@pytest.mark.parametrize("error, tries", [(status(503), 3), (status(429), 3), (openai.APIConnectionError(request=REQ), 3),
                                          (openai.APITimeoutError(REQ), 1), (status(404), 1), (status(401), 1)])
def test_the_demo_gives_up_in_seconds_and_calls_it_an_outage(monkeypatch, error, tries):
    b, naps, made = _client(monkeypatch, error)
    with pytest.raises(ModelDown):
        b.complete("m", [], 10, 0.2, False)
    assert len(made) == tries and sum(naps) < 10


def test_the_owners_own_kept_waits_longer(monkeypatch):
    monkeypatch.setattr(llm.settings, "demo", False)
    b, naps, made = _client(monkeypatch, status(503))
    with pytest.raises(ModelDown):
        b.complete("m", [], 10, 0.2, False)
    assert len(made) == 6 and sum(naps) >= 60


def test_a_request_the_service_rejects_is_not_an_outage(monkeypatch):
    b, _, made = _client(monkeypatch, status(400))
    with pytest.raises(openai.APIStatusError):
        b.complete("m", [], 10, 0.2, False)
    assert len(made) == 1
