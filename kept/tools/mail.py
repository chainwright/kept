"""Mail in and out.

Inbox: real IMAP if configured, otherwise the demo inbox in data/inbox.json.
Outbox: sending is a guarded action. In demo mode the message is written to
data/outbox/ instead of leaving the machine, so pressing Yes is always safe.
"""
from __future__ import annotations

import email
import html
import imaplib
import json
import re
import smtplib
import threading
import time
import uuid
from email.header import decode_header
from email.mime.text import MIMEText
from email.utils import parsedate_to_datetime
from datetime import timezone
from pathlib import Path

from ..approvals import action
from ..config import settings
from ..store import data_dir, local_day, now_iso, whole
from ..validators import own_words


def _decode(h: str | None) -> str:
    if not h:
        return ""
    return "".join(p.decode(c or "utf-8", "ignore") if isinstance(p, bytes) else p
                   for p, c in decode_header(h))


def _when(raw: str | None) -> dict:
    """{date, ts} from a mail header ("Fri, 25 Dec 2026 08:12:00 -0800"). The rest of Kept reads days as YYYY-MM-DD:
    with the raw header no real email was ever recent enough to answer."""
    try:
        t = parsedate_to_datetime(raw or "")
    except (TypeError, ValueError):
        return {"date": raw or ""}
    ts = (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat(timespec="seconds")
    return {"date": local_day(ts), "ts": ts}


def _text(part) -> str:
    raw = part.get_payload(decode=True) or b""
    try:
        return raw.decode(part.get_content_charset() or "utf-8", "ignore")
    except LookupError:   # a charset Python has never heard of
        return raw.decode("utf-8", "ignore")


def _from_html(page: str) -> str:
    """The words of a letter that came as HTML only (about one in ten in a real mailbox), without what it quotes."""
    def words(x: str) -> str:
        x = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h\d)>", "\n", re.sub(r"\s+", " ", x))
        x = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"(?i)</t[dh]>", " ", x))).replace("\xa0", " ")
        return re.sub(r"\n{3,}", "\n\n", "\n".join(re.sub(r" +", " ", line).strip() for line in x.split("\n"))).strip()

    page = re.sub(r"(?is)<(style|script|head|title)\b.*?</\1>|<!--.*?-->", " ", page)
    mine, n = page, 1
    while n:   # quotes sit inside quotes
        mine, n = re.subn(r"(?is)<blockquote\b(?:(?!<blockquote\b).)*?</blockquote>", "<br>&gt;<br>", mine)
    return own_words(words(mine)) if words(mine).strip("> \n") else words(page)


def read_letter(uid: str, raw: bytes) -> dict:
    """One email as Kept keeps it: what this person wrote, without the older letters quoted under it."""
    msg = email.message_from_bytes(raw)
    parts = [p for p in msg.walk() if not p.is_multipart() and p.get_content_disposition() != "attachment"]
    body = next((x for p in parts if p.get_content_type() == "text/plain" and (x := _text(p)).strip()), "") \
        or next((x for p in parts if p.get_content_type() == "text/html" and (x := _from_html(_text(p))).strip()), "")
    body = body.replace("\r\n", "\n")
    forwarded = re.match(r"\s*fwd?:", _decode(msg["Subject"]), re.I)   # there the older letter is the point
    return {"id": f"uid:{uid}", "from": _decode(msg["From"]), "subject": _decode(msg["Subject"]), **_when(msg["Date"]),
            "body": (body if forwarded else own_words(body)).strip()[:6000]}


_box = {"lock": threading.RLock(), "key": None, "letters": {}, "uids": [], "at": 0.0}
LOOK_EVERY_S = 30          # one job asks for the mail many times over; it doesn't change under its hands
LETTER_BYTES = 200_000     # the words come first in an email; the photos after them stay on the server


def _real_inbox(limit: int, fresh: bool) -> list[dict]:
    """An email never changes, so each is fetched once. Reading 200 one by one took 53 s, for every question asked."""
    with _box["lock"]:
        known = _box["letters"]
        if fresh or time.monotonic() - _box["at"] > LOOK_EVERY_S or not _box["at"] or any(u not in known for u in _box["uids"][-limit:]):
            m = imaplib.IMAP4_SSL(settings.smtp_host.replace("smtp.", "imap."), timeout=30)
            try:
                m.login(settings.smtp_user, settings.smtp_password)
                m.select("INBOX", readonly=True)
                key = (settings.smtp_host, settings.smtp_user, str(m.response("UIDVALIDITY")[1]))
                if key != _box["key"]:   # another mailbox, or its numbers were dealt again
                    known.clear()
                    _box["key"] = key
                _, data = m.uid("search", None, "ALL")  # a uid stays with its email; a sequence number shifts when one is deleted
                uids = [u.decode() for u in (data[0] or b"").split()]
                new = [u for u in uids[-limit:] if u not in known]
                for i in range(0, len(new), 50):
                    _, got = m.uid("fetch", ",".join(new[i:i + 50]), f"(UID BODY.PEEK[]<0.{LETTER_BYTES}>)")
                    for k, x in enumerate(got or []):
                        if isinstance(x, tuple):   # the uid stands before the letter, or after it on some servers
                            after = got[k + 1] if k + 1 < len(got) and isinstance(got[k + 1], bytes) else b""
                            if n := re.search(rb"UID (\d+)", x[0]) or re.search(rb"UID (\d+)", after):
                                known[n[1].decode()] = read_letter(n[1].decode(), x[1])
                _box["uids"], _box["at"] = uids, time.monotonic()
            finally:
                try:
                    m.logout()
                except (OSError, imaplib.IMAP4.error):
                    pass
        return [dict(known[u]) for u in _box["uids"][-limit:] if u in known]


def inbox(limit: int = 20, fresh: bool = False) -> list[dict]:
    """[{id, from, subject, date, body}] newest last. fresh: ask the mailbox even if it was asked a moment ago."""
    demo = data_dir() / "inbox.json"
    if settings.demo or not settings.smtp_host:
        return json.loads(demo.read_text())[-limit:] if demo.exists() else []
    return _real_inbox(limit, fresh)


@action("send_email", needs_approval=True)
def send_email(args: dict) -> str:
    to, subject, body = args["to"], args["subject"], args["body"]
    result = _deliver(to, subject, body)
    if args.get("invoice"):  # a payment reminder: remember which step of the ladder went out
        from ..money import mark_reminded
        mark_reminded(args["invoice"], args.get("step", ""))
    return result


def _deliver(to: str, subject: str, body: str) -> str:
    if settings.demo or not settings.smtp_host:
        # two people can share the part before the @ ("info@"), and two letters can go out in one second
        out = data_dir() / "outbox" / f"{now_iso().replace(':', '-')}_{to.split('@')[0]}_{uuid.uuid4().hex[:6]}.json"
        whole(out, json.dumps({"to": to, "subject": subject, "body": body, "ts": now_iso(),
                                   "note": "demo mode: written to outbox, not sent"}, indent=1))
        return f"demo: saved to outbox/{out.name}"
    msg = MIMEText(body)
    msg["From"], msg["To"], msg["Subject"] = settings.smtp_user, to, subject
    with smtplib.SMTP_SSL(settings.smtp_host, 465) as s:
        s.login(settings.smtp_user, settings.smtp_password)
        s.sendmail(settings.smtp_user, [to], msg.as_string())
    return f"sent to {to}"
