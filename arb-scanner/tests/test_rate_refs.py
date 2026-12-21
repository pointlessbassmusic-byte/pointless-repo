"""Rate-market references logged at a fire: each source's parser, the choice
of contract, that a failed read never raises, and that the recorder writes the
reference once, at the insert, and never again."""
import io
import sqlite3
import zipfile
from datetime import datetime, timedelta, timezone

from src import rate_refs
from src.cb_watch import EXPORT_FIELDS, ensure_schema, evaluate, export_csv, record
from src.fed_watch import FedWatcher, restore_csv
from src.feeds import BinaryMarket
from src.rate_refs import RateRef

NOW = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)
CLOSE = datetime(2026, 11, 5, 11, 54, tzinfo=timezone.utc)
BOE_HIKE = "Bank of England increases interest rates by 25 bps after November 2026 meeting?"


def boe_markets(ask=0.92):
    mk = lambda plat, mid, q: BinaryMarket(  # noqa: E731
        platform=plat, market_id=mid, question=q, yes_bid=ask - 0.01, yes_ask=ask,
        no_bid=None, no_ask=None, volume=1e4, close_time=CLOSE)
    return [mk("kalshi", "KXCBDECISIONENGLAND-26NOV05-H25", ""), mk("polymarket", "tok", BOE_HIKE)]


MX_HTML = """<table><tr><th>Month</th><th>Bid price</th><th>Ask price</th><th>Settl. price</th>
<th>Net change</th><th>Open int.</th><th>Vol.</th></tr>
<tr><td>January 2027</td><td>97.2250</td><td>97.2350</td><td>97.2300</td><td>0</td><td>350</td><td>0</td></tr>
<tr><td> February 2027 </td><td>0</td><td>0</td><td>97.2050</td><td>0</td><td>1,200</td><td>0</td></tr>
</table>"""


def test_mx_table_and_the_month_after_the_meeting():
    c = rate_refs.parse_mx(MX_HTML)
    assert c == {"2027-01": (97.225, 97.235, 97.23), "2027-02": (0.0, 0.0, 97.205)}
    ref = rate_refs._futures_ref("mx_corra_1m", c, "2027-01")
    # February averages only post-decision days; no quote there, so the settle
    assert ref.source == "mx_corra_1m" and ref.rate == 2.795
    assert ref.detail == "2027-01 97.2300 (mid); 2027-02 97.2050 (settle)"


def test_asx_items_without_a_quote_fall_back_to_the_settlement():
    payload = {"data": {"items": [
        {"dateExpiry": "2027-02-25", "priceBid": 95.16, "priceAsk": 95.17,
         "pricePreviousSettlement": 95.2},
        {"dateExpiry": "2027-03-30", "pricePreviousSettlement": 95.195}]}}
    ref = rate_refs._futures_ref("asx_ib", rate_refs.parse_asx(payload), "2027-02")
    assert ref.rate == 4.805 and "(settle)" in ref.detail


def test_a_missing_post_meeting_contract_is_a_failed_read_not_a_guess():
    ref = rate_refs._futures_ref("asx_ib", {"2027-02": (95.1, 95.2, 95.15)}, "2027-02")
    assert ref.source == "failed" and ref.rate is None
    assert rate_refs.next_month("2026-12") == "2027-01"


def boe_zip() -> bytes:
    def cells(row, vals):
        out = []
        for i, v in enumerate(vals):
            ref = "AB"[i] + str(row)
            out.append(f'<c r="{ref}" t="s"><v>{v}</v></c>' if isinstance(v, str)
                       else f'<c r="{ref}"><f>X1</f><v>{v}</v></c>')
        return f'<row r="{row}">{"".join(out)}</row>'
    sheet = ("<worksheet><sheetData>" + cells(3, ["11", 1.0]) + cells(6, [46370, 4.21])
             + cells(7, [46371, 4.1886]) + '<row r="8"><c r="B8"/></row></sheetData></worksheet>')
    book = io.BytesIO()
    with zipfile.ZipFile(book, "w") as z:
        z.writestr("xl/workbook.xml", '<sheets><sheet name="info" sheetId="1" r:id="rId1"/>'
                   '<sheet name="1. fwds, short end" sheetId="9" r:id="rId2"/></sheets>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'
                   '<Relationship Id="rId2" Target="worksheets/sheet2.xml"/>')
        z.writestr("xl/worksheets/sheet1.xml", "<worksheet/>")
        z.writestr("xl/worksheets/sheet2.xml", sheet)
    outer = io.BytesIO()
    with zipfile.ZipFile(outer, "w") as z:
        z.writestr("GLC Nominal daily data current month.xlsx", b"")
        z.writestr("OIS daily data current month.xlsx", book.getvalue())
    return outer.getvalue()


def test_boe_takes_the_latest_dated_row_and_its_own_date():
    # 46371 is 2026-12-15 in Excel's serial; the header row (months) is not a date
    assert rate_refs.parse_boe(boe_zip()) == ("2026-12-15", 4.1886)


class Http:
    def __init__(self, content=None, exc=None):
        self.content, self.exc, self.calls = content, exc, 0

    def get(self, url, **kw):
        self.calls += 1
        if self.exc:
            raise self.exc
        return self

    def raise_for_status(self):
        pass


def test_read_stamps_the_read_and_never_raises():
    ok = rate_refs.read("boe", "2026-12", Http(boe_zip()), now=NOW)
    assert (ok.source, ok.rate, ok.as_of, ok.read_at) == ("boe_ois", 4.1886, "2026-12-15",
                                                           NOW.isoformat())
    bad = rate_refs.read("boe", "2026-12", Http(exc=TimeoutError("slow")), now=NOW)
    assert bad.source == "failed" and bad.rate is None and bad.read_at == NOW.isoformat()
    http = Http()
    for bank in ("rbnz", "ecb", "boj"):
        assert rate_refs.read(bank, "2027-02", http, now=NOW).source == "none"
    assert http.calls == 0
    mx = Http()
    mx.text = MX_HTML
    boc = rate_refs.read("boc", "2027-01", mx, now=NOW)
    assert (boc.source, boc.rate, mx.calls) == ("mx_corra_1m", 2.795, 1)


def test_the_reference_is_written_at_the_fire_and_never_again(tmp_path):
    conn = sqlite3.connect(":memory:")
    w = FedWatcher({})
    calls = []

    def reader(rate):
        def f(bank, ym):
            calls.append((bank, ym))
            return RateRef("boe_ois", "d", rate, "2026-10-30", NOW.isoformat())
        return f

    assert record(conn, evaluate(w, boe_markets(), now=NOW), reader(4.10)) == 2
    assert calls == [("boe", "2026-11")]                 # one read for the meeting's two rows
    # a day later the rule still holds and the curve has moved: nothing is re-read or rewritten
    later = evaluate(w, boe_markets(0.97), now=NOW + timedelta(days=1))
    assert record(conn, later, reader(3.85)) == 0 and len(calls) == 1
    assert [r[0] for r in conn.execute("SELECT ref_rate FROM cb_signals")] == [4.10, 4.10]
    out = tmp_path / "cb.csv"
    export_csv(conn, out)
    fresh = sqlite3.connect(":memory:")
    ensure_schema(fresh)
    assert restore_csv(fresh, out, "cb_signals", EXPORT_FIELDS) == 2
    assert fresh.execute("SELECT ref_source, ref_rate, ref_as_of FROM cb_signals").fetchone() == (
        "boe_ois", 4.10, "2026-10-30")


def test_rows_from_before_the_column_stay_empty(tmp_path):
    """A table and a CSV written before the reference existed gain the columns
    and keep them empty: nothing is backfilled."""
    old = sqlite3.connect(":memory:")
    record(old, evaluate(FedWatcher({}), boe_markets(), now=NOW))
    out = tmp_path / "cb.csv"
    export_csv(old, out)
    lines = out.read_text().splitlines()
    cut = len(rate_refs.RateRef.__dataclass_fields__) + 2   # five reference + two book columns
    out.write_text("\n".join(",".join(ln.split(",")[:-cut]) for ln in lines) + "\n")
    fresh = sqlite3.connect(":memory:")
    fresh.execute("CREATE TABLE cb_signals (id INTEGER PRIMARY KEY, detected_at TEXT NOT NULL,"
                  " bank TEXT NOT NULL, meeting TEXT NOT NULL, bucket TEXT NOT NULL,"
                  " platform TEXT NOT NULL, market_id TEXT NOT NULL, kalshi_ticker TEXT,"
                  " gate TEXT NOT NULL, ask REAL NOT NULL, other_mid REAL, lead_days REAL NOT NULL,"
                  " net_return REAL NOT NULL, stake_usd REAL NOT NULL, result TEXT,"
                  " settled_at TEXT, UNIQUE (bank, meeting, bucket, platform))")
    ensure_schema(fresh)                                    # adds the columns in place
    assert restore_csv(fresh, out, "cb_signals", EXPORT_FIELDS) == 2
    called = []
    record(fresh, evaluate(FedWatcher({}), boe_markets(), now=NOW),
           lambda b, m: called.append(b))
    assert called == []
    assert fresh.execute("SELECT COUNT(*) FROM cb_signals WHERE ref_source IS NOT NULL"
                         ).fetchone()[0] == 0
