"""What a real mailbox does and the demo's doesn't: quotes under a reply, HTML-only letters, other charsets, 200 letters at once."""
from datetime import date, timedelta
from email.message import EmailMessage

import pytest

from kept import goodbye, schedule
from kept.store import write_json
from kept.tools import mail
from kept.validators import own_words

QUOTE = "Hi Dana,\nI can come Monday, May 10 at 4:30 pm or Tuesday, May 11 at 4:30 pm.\nWe went with someone else for the tiles.\nAlex"
GMAIL = "\n\nOn Fri, May 7, 2027 at 9:12 AM Alex Moreno <alex@x.example>\nwrote:\n\n" + "\n".join("> " + x for x in QUOTE.split("\n"))
SPANISH = "\n\nEl vie, 7 may 2027 a las 9:12, Alex (<alex@x.example>) escribió:\n\n" + "\n".join("> " + x for x in QUOTE.split("\n"))
OUTLOOK = "\n\n________________________________\nFrom: Alex <alex@x.example>\nSent: Friday, May 7, 2027 9:12 AM\nTo: Dana\nSubject: Kitchen\n\n" + QUOTE


def raw(body="", page="", subject="Re: Kitchen", charset="utf-8", who="Dana Reed <dana@x.example>"):
    m = EmailMessage()
    m["From"], m["Subject"], m["Date"] = who, subject, "Fri, 07 May 2027 10:00:00 -0700"
    if body:
        m.set_content(body, charset=charset)
    if page:
        (m.add_alternative if body else m.set_content)(page, subtype="html")
    return m.as_bytes()


@pytest.mark.parametrize("quote", [GMAIL, SPANISH, OUTLOOK])
def test_quoted_words_are_not_theirs(quote):
    assert mail.read_letter("1", raw("Tuesday works, thanks!" + quote))["body"] == "Tuesday works, thanks!"
    d = [date.today() + timedelta(days=i) for i in (3, 4)]
    write_json("calendar.json", {"events": [], "offered": {"dana@x.example": [{"date": x.isoformat(), "time": "16:30", "label": ""} for x in d]}})
    older = "\n".join(f"{x:%A}, {x:%b} {x.day} at 4:30 pm" for x in d)
    for text, want in ((f"{d[1]:%A} works.", d[1].isoformat()), ("Thanks, I'll think about it.", None)):
        got = schedule.match_pick("dana@x.example", text + quote.replace("Hi Dana,", "Hi Dana,\n> " + older.replace("\n", "\n> ") if ">" in quote else older))
        assert (got or {}).get("date") == want
    assert not goodbye.turned_down({"body": "Tuesday works." + quote})


def test_answers_under_and_between_the_quotes_stay():
    assert own_words("On Fri, May 7, 2027 Alex wrote:\n> Which day?\n\nTuesday.\n> And the colour?\nGreen.").split() == ["Tuesday.", "Green."]


def test_a_letter_without_quotes_is_left_alone():
    for x in ("Hi Alex,\n\nTwo things:\nthe sink and the tap.\n\nDana", "From: my side all is fine.\nDana", "> all quote"):
        assert own_words(x) == x


def test_a_forward_keeps_what_it_forwards():
    assert "Tuesday, May 11" in mail.read_letter("1", raw("See below" + OUTLOOK, subject="Fwd: Kitchen"))["body"]


def test_a_letter_in_html_only_is_read():
    page = ("<html><head><style>p{color:red}</style></head><body><div>Hi Alex,</div><div>we&#39;d like a <b>new kitchen</b>.<br>Dana</div>"
            "<div>On Fri, May 7, 2027 at 9:12 AM Alex wrote:</div><blockquote>Monday?<blockquote>older</blockquote></blockquote></body></html>")
    assert mail.read_letter("1", raw(page=page))["body"] == "Hi Alex,\nwe'd like a new kitchen.\nDana"


def test_an_old_charset_keeps_its_letters():
    assert mail.read_letter("1", raw("Una cocina más pequeña", charset="iso-8859-1"))["body"] == "Una cocina más pequeña"


class Server:
    """An IMAP server with 120 letters that counts what it is asked."""
    letters = {i: raw(f"Letter {i}") for i in range(1, 121)}
    logins = fetched = 0
    late_uid = False

    def __init__(self, *a, timeout): Server.logins += 1
    def login(self, *a): pass
    def select(self, *a, **k): assert k == {"readonly": True}
    def response(self, what): return what, [b"7"]
    def logout(self): pass

    def uid(self, what, a, b):
        if what == "search":
            return "OK", [" ".join(map(str, Server.letters)).encode()]
        assert "PEEK" in b   # reading must not mark Alex's mail as read
        out = []
        for u in map(int, a.split(",")):
            Server.fetched += 1
            out += [(b"9 (BODY[]<0> {9}", Server.letters[u]), b" UID %d)" % u] if self.late_uid else [(b"9 (UID %d BODY[]<0> {9}" % u, Server.letters[u]), b")"]
        return "OK", out


@pytest.mark.parametrize("late", [False, True])
def test_each_letter_is_fetched_once(monkeypatch, late):
    monkeypatch.setattr(mail.imaplib, "IMAP4_SSL", Server)
    monkeypatch.setattr(mail.settings, "demo", False)
    monkeypatch.setattr(mail.settings, "smtp_host", f"smtp.{late}.example")
    monkeypatch.setitem(mail._box, "at", 0.0)
    Server.logins, Server.fetched, Server.late_uid, Server.letters = 0, 0, late, dict(Server.letters)
    first = mail.inbox(100)
    assert [m["id"] for m in first][::99] == ["uid:21", "uid:120"] and first[0]["body"] == "Letter 21"
    first[0]["body"] = "scribbled on"
    for _ in range(20):
        mail.inbox(100)
    assert (Server.logins, Server.fetched) == (1, 100) and mail.inbox(100)[0]["body"] == "Letter 21"
    Server.letters[121] = raw("New one")
    assert mail.inbox(100, fresh=True)[-1]["body"] == "New one" and (Server.logins, Server.fetched) == (2, 101)
    assert len(mail.inbox(500)) == 121 and Server.fetched == 121   # the older ones when somebody needs them
    Server.letters.pop(121)
