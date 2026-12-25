"""Preliminary estimates: from sizes and a material, never from the air.

Alex's price guide in notes.md lists installed prices per unit (per foot of cabinets, per front,
per square foot of countertop or backsplash). Sizes come from the client's own numbers, or, failing
that, from what Nemotron VL estimated in their photo. Code multiplies and adds; the reply shows the
sizes and material it used and says plainly that the real price comes after the measuring visit.
A payment plan, when someone says it's too much, is computed from the same estimate.
"""
from __future__ import annotations

import math
import re

from .store import locked, now_iso, read_json, read_notes, write_json

FILE = "estimates.json"


def _price(raw: str) -> int | float:
    v = float(raw.replace(",", ""))
    return int(v) if v == int(v) else v


def usd(v: int | float) -> str:
    """$1,200 for whole dollars, $35.50 when the price has cents."""
    return f"${v:,}" if v == int(v) else f"${v:,.2f}"


def guide() -> dict[str, int | float]:
    """{'cabinets, mid-range painted mdf': 1100, ...} from the '## Price guide' section."""
    sec = read_notes().split("## Price guide")[-1].split("\n## ")[0] if "## Price guide" in read_notes() else ""
    out = {}
    for line in sec.splitlines():
        m = re.match(r"-\s*(.+?):\s*\$(\d[\d,]*(?:\.\d+)?)", line.strip())
        if m:
            out[m.group(1).strip().lower()] = _price(m.group(2))
    return out


def _pick(g: dict, prefix: str, material: str) -> tuple[str, int | float] | None:
    """The row their material names. A word that several rows share ("polished") says little and a word only one
    row has ("quartz") says a lot, so each match weighs one over the number of rows it appears in."""
    rows = [(k, v) for k, v in g.items() if k.startswith(prefix)]
    if not rows:
        return None
    said = set(re.findall(r"[a-z]{3,}", (material or "").lower()))

    def same(a: str, b: str) -> bool:  # tile / tiles, paint / painted
        return a == b or (min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a)))

    words = {k: set(re.findall(r"[a-z]{3,}", k)) for k, _ in rows}
    hits = {w: [k for k in words if any(same(w, x) for x in words[k])] for w in said}
    score = {k: sum(1 / len(ks) for ks in hits.values() if k in ks) for k in words}
    # max() keeps the first of equals, and the first line in each group is the mid-range default
    return max(rows, key=lambda r: score[r[0]])


def _num(x, add_up: bool = False) -> float | None:
    """A size from a model or an email: 12, "12", "about 12 ft", or "8 upper doors, 6 lower doors, 4 drawers"
    (counts add up). Anything else is None, never a crash."""
    if isinstance(x, (int, float)):
        return float(x) if x > 0 else None
    nums = [float(n.replace(",", "")) for n in re.findall(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?", str(x or ""))]
    if not nums:
        return None
    v = sum(nums) if add_up else nums[0]
    return v if v > 0 else None


def preliminary(job: str, sizes: dict, material: str = "", counter: str = "", splash: str = "") -> dict | None:
    """Returns {low, high, mid, lines: [...], used: {...}} or None when the sizes it needs are missing."""
    g = guide()
    run, fronts = _num(sizes.get("cabinet_run_ft")), _num(sizes.get("doors_and_drawers"), add_up=True)
    ctop, bsp = _num(sizes.get("countertop_sqft")), _num(sizes.get("backsplash_sqft"))
    lines = []

    def add(label, unit_key, qty, unit_word):
        # the client's own size, to a tenth: 24.6 sq ft is billed as 24.6, not 25
        q = round(qty, 1)
        q = int(q) if q == int(q) else q
        lines.append({"what": label, "qty": q, "unit": unit_word, "price": g[unit_key],
                      "total": int(round(q * g[unit_key])), "basis": unit_key})

    if job == "fronts":
        if not fronts:
            return None
        k, _ = _pick(g, "cabinet fronts", material)
        add(f"New fronts ({k.split(', ')[1]})", k, fronts, "fronts")
    elif job == "countertop":
        if not ctop:
            return None
        k, _ = _pick(g, "countertop", counter or material)
        add(f"Countertop ({k.split(', ')[1]})", k, ctop, "sq ft")
    elif job == "backsplash":
        if not bsp:
            return None
        k, _ = _pick(g, "backsplash", splash or material)
        add(f"Backsplash ({k.split(', ')[1]})", k, bsp, "sq ft")
    elif job == "full_kitchen":
        if not run:
            return None
        k, _ = _pick(g, "cabinets", material)
        add(f"Cabinets ({k.split(', ')[1]})", k, run, "ft of wall")
        if ctop:
            k2, _ = _pick(g, "countertop", counter or "quartz")
            add(f"Countertop ({k2.split(', ')[1]})", k2, ctop, "sq ft")
        if bsp:
            k3, _ = _pick(g, "backsplash", splash or "ceramic")
            add(f"Backsplash ({k3.split(', ')[1]})", k3, bsp, "sq ft")
        for fixed in ("taking out the old kitchen", "sink and faucet hookup"):
            if fixed in g:
                lines.append({"what": fixed.capitalize(), "qty": 1, "unit": "", "price": g[fixed], "total": g[fixed], "basis": fixed})
    else:
        return None
    mid = sum(l["total"] for l in lines)
    step = 100 if mid >= 1000 else 10  # to the nearest hundred, but a $80 job doesn't start "from $0"
    low, high = int(math.floor(mid * 0.9 / step) * step), int(math.ceil(mid * 1.1 / step) * step)
    return {"low": low, "high": high, "mid": mid, "lines": lines,
            "used": {k: _num(sizes.get(k), add_up=(k == "doors_and_drawers")) for k in
                     ("cabinet_run_ft", "doors_and_drawers", "countertop_sqft", "backsplash_sqft")
                     if _num(sizes.get(k), add_up=(k == "doors_and_drawers"))}}


def plan_terms() -> dict | None:
    line = next((l for l in read_notes().splitlines() if "up front" in l.lower() and "monthly" in l.lower()), "")
    m_from = re.search(r"from \$([\d,]+)", line)
    m_pct = re.search(r"(\d+)%\s*up front", line)
    m_n = re.search(r"(\d+)\s+equal monthly", line)
    if not (m_pct and m_n):
        return None
    return {"min": int(m_from.group(1).replace(",", "")) if m_from else 0, "pct": int(m_pct.group(1)), "months": int(m_n.group(1))}


def payment_plan(total: int) -> dict | None:
    t = plan_terms()
    if not t or total < t["min"]:
        return None
    # equal monthly payments in whole dollars; the few dollars that don't divide go up front, so the plan
    # adds up to the price and never to more
    monthly = int((total - math.ceil(total * t["pct"] / 100)) // t["months"])
    deposit = total - monthly * t["months"]
    return {"total": total, "deposit": deposit, "monthly": monthly, "months": t["months"], "pct": t["pct"]}


def remember(addr: str, est: dict, job: str) -> None:
    with locked():
        rows = read_json(FILE, {})
        new = {**est, "job": job, "ts": now_iso()}
        # one estimate per project: a backsplash priced later must not stand in for the countertop
        rows[addr.lower()] = {**new, "by_job": {**_by_job(rows.get(addr.lower())), job: new}}
        write_json(FILE, rows)


def _by_job(row: dict | None) -> dict:
    if not row:
        return {}
    return row.get("by_job") or {row.get("job", ""): row}  # rows written before estimates were kept per project


def worked_out(addr: str, job: str) -> dict | None:
    """The estimate for this project that came from real sizes, not Alex's starting price."""
    est = _by_job(last_for(addr)).get(job)
    return est if est and est.get("lines") else None


def last_for(addr: str) -> dict | None:
    return read_json(FILE, {}).get(addr.lower())


def for_project(addr: str, named: set[str]) -> tuple[dict | None, list[str]]:
    """The estimate this email is about, or (None, projects on file) when it isn't certain which one.
    `named` holds the projects their own words name; nothing named is only clear when one estimate exists."""
    on_file = _by_job(last_for(addr))
    if len(on_file) == 1:
        (job, est), = on_file.items()
        # a whole kitchen (or a cafe) includes its counter and backsplash; a backsplash doesn't include the counter
        if not named or named == {job} or job in ("full_kitchen", "commercial"):
            return est, []
    elif len(named) == 1 and (job := next(iter(named))) in on_file:
        return on_file[job], []
    return None, list(on_file)
