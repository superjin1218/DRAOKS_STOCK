import json
import sqlite3
import threading
import time
import zipfile
from datetime import date

import pytest
from fastapi.testclient import TestClient

import insider_flows as flows
from app import create_app

ASOF = "2026-12-02"
CAP = 1_000_000_000


def build_data(tmp_path, trades, forms, issuers=None):
    """Issuers: cik -> (ticker, name, cap, sic, first_filing). Trades: (cik, accession, date, code, kind, shares, price, nature)."""
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    issuers = issuers or {}
    (data / "universe.csv").write_text("ticker,name,cik,kind,exchange\n" + "".join(
        f"{t},{n},{c},보통주,Nasdaq\n" for c, (t, n, *_rest) in issuers.items()), encoding="utf-8")
    (data / "listing_quotes.csv").write_text("ticker,price,observed_at,source\n" + "".join(
        f"{t},10,2026-12-02T12:00:00+00:00,x\n" for t, *_ in issuers.values()), encoding="utf-8")
    with sqlite3.connect(data / "latest_listing_financials.sqlite3") as db:
        db.execute("CREATE TABLE reviews(ticker TEXT,cik TEXT,day TEXT,version INTEGER,payload TEXT,PRIMARY KEY(ticker,cik,day))")
        for c, (t, n, cap, *_rest) in issuers.items():
            metrics = {k: {"market_cap": cap} for k in ("per", "pbr", "psr")}
            db.execute("INSERT INTO reviews VALUES(?,?,?,?,?)", (t, c, ASOF, 1, json.dumps({"metrics": metrics})))
    with sqlite3.connect(data / "filing_research.sqlite3") as db:
        db.execute("CREATE TABLE issuers(cik TEXT PRIMARY KEY,ticker TEXT,name TEXT,sic TEXT,sic_name TEXT,checked TEXT)")
        for c, (t, n, cap, sic, *_rest) in issuers.items():
            db.execute("INSERT INTO issuers VALUES(?,?,?,?,?,?)", (c, t, n, sic, "업종 " + sic, ASOF))
    with sqlite3.connect(data / "insider_activity.sqlite3") as db:
        db.execute("CREATE TABLE forms(accession TEXT PRIMARY KEY,filed TEXT,owner TEXT,role TEXT,form TEXT,plan INTEGER,source TEXT,issuer text)")
        db.execute("""CREATE TABLE trades(cik TEXT,accession TEXT,date TEXT,code TEXT,kind TEXT,security TEXT,shares REAL,price REAL,amount REAL,
                      direct_indirect TEXT,review_state TEXT,acquired_disposed TEXT,ownership_nature TEXT,underlying TEXT)""")
        db.executemany("INSERT INTO forms VALUES(?,?,?,?,?,?,?,?)", forms)
        for cik, acc, day, code, kind, shares, price, nature in trades:
            db.execute("INSERT INTO trades VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (cik, acc, day, code, kind, "Common", shares, price, shares * price, nature, "확인", "A", "", ""))
    manifest = {"complete_quarter_end": "2026-09-30", "last_filing": ASOF, "source": "test",
                "issuers": {c: {"rows": 1, "amendments_pending": False, "first_filing": v[4]} for c, v in issuers.items() if len(v) > 4}}
    with zipfile.ZipFile(data / "insiders_5y.zip", "w") as z:
        z.writestr("manifest.json", json.dumps(manifest))
    return data


def form(acc, filed, owner="Alice Smith", role="CEO"):
    return (acc, filed, owner, role, "4", 0, "https://www.sec.gov/x", "")


@pytest.fixture
def board(tmp_path):
    issuers = {
        "1": ("AAA", "Alpha Corp", CAP, "1111", "2015-01-01"),
        "2": ("BBB", "Beta Corp", 100_000_000, "1111", "2015-01-01"),
        "3": ("CCC", "Gamma Corp", 200_000_000, "1111", "2015-01-01"),
        "4": ("DDD", "Delta Corp", 300_000_000, "1111", "2026-03-01"),
        "5": ("EEE", "Epsilon Corp", 400_000_000, "1111", "2015-01-01"),
        "6": ("FFF", "Zeta Corp", None, "2222", "2015-01-01"),
    }
    forms = [form(f"f{i}", d) for i, d in enumerate(("2026-11-20", "2026-11-25", "2026-11-30", "2026-12-01", ASOF), 1)]
    # Ordinary filing days carry many forms, so a half-collected day stands out as incomplete.
    forms += [form(f"fill{d}{i}", d) for d in ("2026-11-20", "2026-11-25", "2026-11-30", "2026-12-01") for i in range(10)]
    forms += [form("early", "2026-03-01"), form("sale", "2026-05-01"), form("joint1", ASOF, "Fund LP"), form("joint2", ASOF, "Bob Jones"),
              form("dir1", ASOF, "Carol Lee"), form("dir2", ASOF, "Dan Wu"), form("typo", ASOF), form("self", ASOF, "Epsilon Corp"),
              form("old", "2026-06-01"), form("late", "2026-12-03")]
    trades = [
        # AAA: a pure buy plus an option exercise, a grant, a derivative buy and a sale that follows the exercise.
        ("1", "f5", "2026-12-01", "P", "nonderiv", 5000, 10, "D"),
        ("1", "f5", "2026-12-01", "M", "deriv", 90000, 10, "D"),
        ("1", "f5", "2026-12-01", "A", "nonderiv", 90000, 10, "D"),
        ("1", "f5", "2026-12-01", "P", "deriv", 99999, 10, "D"),
        ("1", "f4", "2026-11-28", "S", "nonderiv", 3000, 10, "D"),
        # BBB: buys now and nine months ago, sold earlier for less than it now buys.
        ("2", "f5", ASOF, "P", "nonderiv", 1000, 10, "D"),
        ("2", "early", "2026-03-01", "P", "nonderiv", 500, 10, "D"),
        ("2", "sale", "2026-05-01", "S", "nonderiv", 200, 10, "D"),
        # CCC: first purchase after a year without any; DDD listed too recently to know.
        ("3", "f5", ASOF, "P", "nonderiv", 2000, 10, "D"),
        ("4", "f5", ASOF, "P", "nonderiv", 2000, 10, "D"),
        # Filing errors: a price a hundred thousand times the quote, and a trade larger than the company.
        ("5", "typo", ASOF, "P", "nonderiv", 10, 1_000_000, "D"),
        ("5", "typo", ASOF, "S", "nonderiv", 100_000_000, 10, "D"),
        # The same trade reported by a fund and its controlling person counts once; two directors buying alike count twice.
        ("3", "joint1", ASOF, "S", "nonderiv", 4000, 10, "I"),
        ("3", "joint2", ASOF, "S", "nonderiv", 4000, 10, "I"),
        ("2", "dir1", ASOF, "P", "nonderiv", 100, 10, "D"),
        ("2", "dir2", ASOF, "P", "nonderiv", 100, 10, "D"),
        # The issuer reporting itself is not an insider trade.
        ("5", "self", ASOF, "P", "nonderiv", 100, 10, "D"),
        # A purchase from the day after the latest complete filing day waits for that day to finish collecting.
        ("1", "late", "2026-12-03", "P", "nonderiv", 777, 10, "D"),
    ]
    data = build_data(tmp_path, trades, forms, issuers)
    return flows.Board(data)


def test_asof_is_the_latest_complete_filing_day_and_windows_are_inclusive(board):
    meta = board.meta()
    assert meta["asof"] == ASOF
    assert meta["windows"]["1d"] == [ASOF, ASOF] and meta["windows"]["1w"][0] == "2026-11-26"
    assert meta["windows"]["1m"][0] == "2026-11-03" and meta["windows"]["1y"][0] == "2025-12-03"
    assert flows.shift_months(date(2026, 3, 31), 1) == date(2026, 2, 28)


def test_only_open_market_purchases_and_share_sales_count(board):
    row = {r["ticker"]: r for r in board.ranking("1w", "buy", "absolute")["rows"]}
    assert row["AAA"]["buy"] == 50_000 and row["AAA"]["sell"] == 30_000 and row["AAA"]["net"] == 20_000
    assert row["AAA"]["buy_rel"] == pytest.approx(100 * 50_000 / CAP)
    assert "FFF" not in row and "DDD" in row


def test_price_errors_oversized_trades_self_reports_and_joint_duplicates_are_removed(board):
    snap = board.snapshot()
    assert snap.excluded["체결가가 현재 시세와 크게 다름"] == 1
    assert snap.excluded["거래액이 시가총액 초과"] == 1
    assert snap.excluded["발행사 본인 명의 신고"] == 1 and snap.excluded["공동 신고 중복"] == 1
    sells = {r["ticker"]: r for r in board.ranking("1d", "sell", "absolute")["rows"]}
    assert sells["CCC"]["sell"] == 40_000 and "EEE" not in sells
    buys = {r["ticker"]: r for r in board.ranking("1d", "buy", "absolute")["rows"]}
    assert buys["BBB"]["buy"] == 10_000 + 1_000 + 1_000 and buys["BBB"]["buys"] == 3
    assert "EEE" not in buys


def test_relative_ranking_needs_a_market_cap_and_sorts_by_share_of_the_company(board):
    rel = board.ranking("1d", "buy", "relative")["rows"]
    assert [r["ticker"] for r in rel][:2] == ["BBB", "CCC"]
    assert all(r["cap"] for r in rel)
    assert {r["ticker"] for r in board.ranking("1d", "buy", "absolute")["rows"]} >= {"AAA", "BBB", "CCC", "DDD"}


def test_a_buy_must_exceed_the_most_recent_sale_amount(board):
    rows = {r["ticker"]: r for r in board.reversal("1d", "absolute")["rows"]}
    # AAA bought 50,000 against a last sale of 30,000; BBB bought 12,000 against a last sale of 2,000.
    assert rows["AAA"]["last_sale"] == 30_000 and rows["BBB"]["last_sale"] == 2_000
    assert rows["BBB"]["multiple"] == pytest.approx(6)
    assert "CCC" not in rows  # its last sale of 40,000 is larger than its 20,000 purchase


def test_first_purchase_after_a_quiet_year_excludes_recent_buyers_and_recent_listings(board):
    rows = {r["ticker"] for r in board.first_buy("1d", "absolute")["rows"]}
    assert "CCC" in rows and "AAA" in rows
    # BBB also bought on 2026-03-01, within the year before the window, so this is not its first purchase.
    assert "BBB" in {r["ticker"] for r in board.ranking("1d", "buy", "absolute")["rows"]}
    assert "BBB" not in rows
    assert "DDD" not in rows  # first insider filing is only nine months old


def test_sector_average_is_per_stock_and_small_sectors_are_hidden(board):
    result = board.sectors("1d", "buy", "relative")
    assert [r["sic"] for r in result["rows"]] == ["1111"] and result["hidden"] == 1
    row = result["rows"][0]
    assert row["stocks"] == 5 and row["capped"] == 5 and row["active"] == 4
    expected = (100 * 50_000 / CAP + 100 * 12_000 / 100_000_000 + 100 * 20_000 / 200_000_000 + 100 * 20_000 / 300_000_000 + 0) / 5
    assert row["rel"] == pytest.approx(expected)
    assert board.sectors("1d", "buy", "absolute")["rows"][0]["absolute"] == 50_000 + 12_000 + 20_000 + 20_000
    members = board.sector_stocks("1111", "1d", "buy", "relative")
    assert members["stocks"] == 5 and members["rows"][0]["ticker"] == "BBB"
    with pytest.raises(KeyError):
        board.sector_stocks("9999", "1d", "buy", "relative")


def test_insider_routes_validate_periods_and_options(board, tmp_path):
    app = create_app(board.data, tmp_path / "runtime", workers=False)
    with TestClient(app, base_url="http://127.0.0.1") as http:
        assert http.get("/api/insiders/meta").status_code == 200
        assert http.get("/api/insiders/reversal?period=1y").status_code == 422
        assert http.get("/api/insiders/first-buy?period=1y").status_code == 422
        assert http.get("/api/insiders/ranking?side=hold").status_code == 422
        assert http.get("/api/insiders/sectors/9999").status_code == 404


def test_a_stale_snapshot_keeps_answering_while_a_new_one_builds(board, monkeypatch):
    first = board.snapshot()
    started, gate, real = threading.Event(), threading.Event(), flows.build

    def slow(data):
        started.set()
        gate.wait(10)
        return real(data)

    monkeypatch.setattr(flows, "build", slow)
    monkeypatch.setattr(board, "_key", lambda: ("changed",))
    first.loaded -= flows.REFRESH_SECONDS + 1
    assert board.snapshot() is first
    assert started.wait(5)
    assert board.snapshot() is first  # the rebuild is still waiting, and nobody is blocked behind it
    gate.set()
    deadline = time.monotonic() + 10
    while board.snap is first and time.monotonic() < deadline:
        time.sleep(0.05)
    assert board.snap is not first and board.snapshot() is board.snap
