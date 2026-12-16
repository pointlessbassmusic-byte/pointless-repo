"""Free rate-market references for the G10 decision recorder. Data only.

The decision rule rests on a deep rates market leading the bucket price, and
the record never logged that market. Its one G10 loss so far (RBNZ, October
2026) cannot be checked against what the rates market said at the fire. From
here on `cb_watch.record` stores the bank's reference as read at the moment
of a fire. It is stamped with the read time and the source's own date, and
it is never backfilled or updated: a later read knows the decision.

Sources (checked 2026-12-16):
* boe  — Bank of England daily OIS curve (zip of xlsx, published the next
         business day, so `as_of` trails the read by a day or more): the
         instantaneous forward one month ahead. The Bank licenses its
         statistics under the UK Open Government Licence v3 (reuse allowed,
         attribution: "Bank of England, Open Government Licence v3"). Its
         CDN answers 403 to a client that names itself python-requests, so
         the read sends a browser-like User-Agent, as the MLB Stats CDN read
         does (CLAUDE.md, compliance notes).
* rba  — ASX 30-day interbank cash rate futures (IB), the delayed quotes
         behind ASX's public rate-tracker page; answers a plain script.
* boc  — Montreal Exchange one-month CORRA futures (COA), the public delayed
         quote page. It also answers 403 to python-requests and is read with
         the same browser-like User-Agent, on the owner's decision of
         2026-12-16; its terms of use could not be found and read. One page
         per fire, a handful of reads a year.
For the two futures the stored rate is 100 - price of the contract for the
month AFTER the meeting, the first month that averages only post-decision
days (unless the bank meets again that month). The meeting month's own
contract is kept in `detail`.

No free machine-readable source was found for the ECB (Eurex pages are
script-rendered), the BoJ or the RBNZ: those rows store `none`. A source that fails stores
`failed` with the reason and no rate; neither blocks the fire.

Nothing here feeds a gate. The reference is a column for a later test.
"""
from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

BOE_URL = ("https://www.bankofengland.co.uk/-/media/boe/files/statistics/yield-curves/"
           "latest-yield-curve-data.zip")
MX_URL = "https://www.m-x.ca/en/trading/data/quotes?symbol=COA"
ASX_URL = ("https://asx.api.markitdigital.com/asx-research/1.0/derivatives/interest-rate/"
           "IB/futures?days=1&height=179&width=179")
BROWSER_UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126 Safari/537.36"}
TIMEOUT = 30

_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august",
           "september", "october", "november", "december"]


@dataclass
class RateRef:
    source: str            # boe_ois | mx_corra_1m | asx_ib | none | failed
    detail: str = ""
    rate: float | None = None      # implied policy-rate level, percent
    as_of: str = ""        # the source's own date for the number, when it gives one
    read_at: str = ""


def next_month(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    return f"{y + (m == 12)}-{m % 12 + 1:02d}"


def _price(bid: float | None, ask: float | None, last: float | None) -> tuple[float, str] | None:
    """Mid of a two-sided quote, else the settlement / last price."""
    if bid and ask and ask >= bid > 0:
        return (bid + ask) / 2, "mid"
    if last and last > 0:
        return last, "settle"
    return None


def _futures_ref(source: str, contracts: dict[str, tuple], meeting: str) -> RateRef:
    """contracts: 'YYYY-MM' -> (bid, ask, settle)."""
    parts, rate = [], None
    for ym in (meeting, next_month(meeting)):
        c = contracts.get(ym)
        p = _price(*c) if c else None
        if p is None:
            parts.append(f"{ym} no quote")
            continue
        parts.append(f"{ym} {p[0]:.4f} ({p[1]})")
        if ym != meeting:
            rate = round(100 - p[0], 4)
    if rate is None:
        return RateRef("failed", f"{source}: " + "; ".join(parts))
    return RateRef(source, "; ".join(parts), rate)


def parse_mx(html: str) -> dict[str, tuple]:
    """Rows of the Montreal Exchange quote table: Month, bid, ask, settle, ..."""
    cells = [re.sub(r"<[^>]+>", "", c).strip()
             for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", html, re.S)]
    out: dict[str, tuple] = {}
    for i, c in enumerate(cells):
        m = re.fullmatch(r"([A-Za-z]+) (\d{4})", c)
        if not m or m.group(1).lower() not in _MONTHS or i + 3 >= len(cells):
            continue
        try:
            bid, ask, settle = (float(x.replace(",", "")) for x in cells[i + 1:i + 4])
        except ValueError:
            continue
        ym = f"{m.group(2)}-{_MONTHS.index(m.group(1).lower()) + 1:02d}"
        out.setdefault(ym, (bid, ask, settle))
    return out


def parse_asx(payload: dict) -> dict[str, tuple]:
    out: dict[str, tuple] = {}
    for it in (payload.get("data") or {}).get("items") or []:
        exp = str(it.get("dateExpiry") or "")
        if len(exp) < 7:
            continue
        out.setdefault(exp[:7], (it.get("priceBid"), it.get("priceAsk"),
                                 it.get("pricePreviousSettlement") or it.get("priceLastTrade")))
    return out


def _col(ref: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group(0):
        n = n * 26 + ord(ch) - 64
    return n


def parse_boe(blob: bytes) -> tuple[str, float]:
    """(date, one-month-ahead instantaneous OIS forward in percent) from the
    latest row of the short-end forward sheet. Stdlib only: the sheet is read
    as XML, taking each cell's stored value."""
    outer = zipfile.ZipFile(io.BytesIO(blob))
    name = next(n for n in outer.namelist() if n.lower().startswith("ois") and n.endswith(".xlsx"))
    book = zipfile.ZipFile(io.BytesIO(outer.read(name)))
    wb = book.read("xl/workbook.xml").decode()
    rid = re.search(r'<sheet name="1\. fwds, short end"[^>]*r:id="([^"]+)"', wb).group(1)
    rels = book.read("xl/_rels/workbook.xml.rels").decode()
    rel = next(r for r in re.findall(r"<Relationship [^>]*>", rels) if f'Id="{rid}"' in r)
    target = re.search(r'Target="([^"]+)"', rel).group(1)
    sheet = book.read("xl/" + target.lstrip("/").removeprefix("xl/")).decode()
    latest = None
    for row in re.findall(r"<row [^>]*>(.*?)</row>", sheet, re.S):
        vals: dict[int, float] = {}
        for ref, attrs, body in re.findall(r'<c r="([A-Z]+\d+)"([^>]*?)(?:/>|>(.*?)</c>)', row, re.S):
            v = re.search(r"<v>([^<]*)</v>", body or "")
            if 't="' in attrs or not v:        # strings, errors and empty cells
                continue
            try:
                vals[_col(ref)] = float(v.group(1))
            except ValueError:
                pass
        # a data row: an Excel date serial in A, a rate in B (the 1-month column)
        if 30000 < vals.get(1, 0) < 80000 and 2 in vals:
            latest = (vals[1], vals[2])
    if latest is None:
        raise ValueError("no dated row in the OIS forward sheet")
    day = date(1899, 12, 30) + timedelta(days=int(latest[0]))
    return day.isoformat(), round(latest[1], 4)


def read(bank: str, meeting: str, http, now: datetime | None = None) -> RateRef:
    """The bank's reference right now. Never raises."""
    stamp = (now or datetime.now(timezone.utc)).isoformat()
    try:
        if bank == "boe":
            r = http.get(BOE_URL, headers=BROWSER_UA, timeout=TIMEOUT)
            r.raise_for_status()
            as_of, fwd = parse_boe(r.content)
            ref = RateRef("boe_ois", "instantaneous OIS forward, 1 month ahead", fwd, as_of)
        elif bank == "boc":
            r = http.get(MX_URL, headers=BROWSER_UA, timeout=TIMEOUT)
            r.raise_for_status()
            ref = _futures_ref("mx_corra_1m", parse_mx(r.text), meeting)
        elif bank == "rba":
            r = http.get(ASX_URL, timeout=TIMEOUT)
            r.raise_for_status()
            ref = _futures_ref("asx_ib", parse_asx(r.json()), meeting)
        else:
            ref = RateRef("none", "no free machine-readable reference found")
    except Exception as exc:  # noqa: BLE001 — a reference must never cost a fire
        ref = RateRef("failed", f"{type(exc).__name__}: {exc}"[:200])
    ref.read_at = stamp
    return ref
