"""Cross-sectional insider purchase and sale rankings from SEC Form 4 open-market trades.

Only open-market purchases (code P) and share sales (code S) of the issuer's own stock are counted.
Option exercises, grants, tax withholding, gifts and derivative-security trades never enter a purchase
total. A share sale that follows an option exercise is still a sale (code S), so it is kept.
"""
import calendar
import csv
import json
import re
import sqlite3
import threading
import time
from bisect import bisect_left, bisect_right
from collections import defaultdict
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from statistics import median

from fastapi import HTTPException, Query

import market_data as market
from insider_snapshot import _open_manifest, reconcile

PERIODS = {"1d": "1일", "1w": "1주", "1m": "1달", "3m": "3달", "6m": "6달", "1y": "1년"}
REVERSAL_PERIODS = ("1d", "1w", "1m", "3m")
FIRST_BUY_PERIODS = ("1d", "1w", "1m", "3m", "6m")
FIRST_BUY_QUIET_DAYS = 365
MIN_SECTOR_STOCKS = 5
MAX_ROWS = 200
HISTORY_START = "2023-12-04"
REFRESH_SECONDS = 120
# A trade cannot exceed the company's whole value, and a quoted price this far from today's quote is a filing error.
# Filings older than a year only feed the "last sale" and "quiet year" lookups, so splits and large moves get more room.
PRICE_BAND = (0.04, 25.0)
OLD_PRICE_BAND = (0.004, 250.0)
OLD_AFTER_DAYS = 400
OLD_CAP_MULTIPLE = 20
UNVERIFIED_CAP_CEILING = 2_000_000_000
LEGAL_SUFFIX = re.compile(r"\b(incorporated|inc|corporation|corp|company|co|ltd|limited|plc|llc|lp|holdings?|group|nv|sa|ag|ordinary shares?|common stock|class [a-z])\b")


def shift_months(day, months):
    index = day.year * 12 + day.month - 1 - months
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def windows(asof):
    """Inclusive filing-date windows that end on the latest complete filing day."""
    return {
        "1d": (asof, asof),
        "1w": (asof - timedelta(days=6), asof),
        "1m": (shift_months(asof, 1) + timedelta(days=1), asof),
        "3m": (shift_months(asof, 3) + timedelta(days=1), asof),
        "6m": (shift_months(asof, 6) + timedelta(days=1), asof),
        "1y": (shift_months(asof, 12) + timedelta(days=1), asof),
    }


def _name_key(text):
    text = LEGAL_SUFFIX.sub(" ", re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower()))
    return " ".join(text.split())


def _self_reported(owner, issuer_key):
    key = _name_key(owner)
    return len(issuer_key) >= 6 and bool(key) and (issuer_key in key or (len(key) >= 6 and key in issuer_key))


def _ro(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)


def _stamp(path):
    try:
        info = Path(path).stat()
        return info.st_mtime_ns, info.st_size
    except OSError:
        return None


class Snapshot:
    """Immutable in-memory view of every sanitized open-market trade."""

    def __init__(self):
        self.rows = []          # (filed, cik, side, amount, owner, role, trade_date)
        self.filed = []
        self.issuers = {}       # cik -> dict
        self.last_sale = {}     # cik -> (date, amount)
        self.first_filing = {}  # cik -> first ownership filing in the long-run snapshot
        self.asof = None
        self.excluded = defaultdict(int)
        self.loaded = 0.0
        self._windows = {}
        self._lock = threading.Lock()

    # ----- per-window aggregation -------------------------------------------------------------------
    def window(self, period):
        with self._lock:
            if period not in self._windows:
                self._windows[period] = self._aggregate(windows(self.asof)[period])
            return self._windows[period]

    def _slice(self, start, end):
        return self.rows[bisect_left(self.filed, start.isoformat()):bisect_right(self.filed, end.isoformat())]

    def _aggregate(self, span):
        stats = {}
        for filed, cik, side, amount, owner, role, traded in self._slice(*span):
            s = stats.get(cik)
            if s is None:
                s = stats[cik] = dict(buy=0.0, sell=0.0, buys=0, sells=0, people={"B": {}, "S": {}}, last={"B": "", "S": ""})
            key = "buy" if side == "B" else "sell"
            s[key] += amount
            s[key + "s"] += 1
            who = s["people"][side].setdefault(owner, [0.0, role])
            who[0] += amount
            if traded > s["last"][side]:
                s["last"][side] = traded
        return stats

    def quiet_before(self, span):
        """Issuers with a purchase in the year before a window began."""
        start = span[0]
        lo = start - timedelta(days=FIRST_BUY_QUIET_DAYS)
        return {cik for _, cik, side, *_ in self._slice(lo, start - timedelta(days=1)) if side == "B"}


def _read_universe(data):
    roster = defaultdict(list)
    path = data / "universe.csv"
    if path.is_file():
        with path.open(encoding="utf-8-sig", newline="") as source:
            for r in csv.DictReader(source):
                cik = (r.get("cik") or "").strip().lstrip("0")
                if cik:
                    roster[cik].append(r)
    return roster


def _read_caps(data):
    caps = {}
    path = data / "latest_listing_financials.sqlite3"
    if not path.is_file():
        return caps
    with closing(_ro(path)) as db:
        day = db.execute("SELECT MAX(day) FROM reviews").fetchone()[0]
        for ticker, cik, *values in db.execute(
                """SELECT ticker,cik,json_extract(payload,'$.metrics.per.market_cap'),
                   json_extract(payload,'$.metrics.pbr.market_cap'),json_extract(payload,'$.metrics.psr.market_cap')
                   FROM reviews WHERE day=?""", (day,)):
            value = next((v for v in values if isinstance(v, (int, float)) and v > 0), None)
            if value:
                caps[ticker] = value
    return caps


def _read_quotes(data):
    quotes = {}
    for r in market._csv(data / "listing_quotes.csv"):
        value = market._num(r.get("price"))
        if value and value > 0:
            quotes[r["ticker"]] = value
    return quotes


def _read_sic(data):
    path = data / "filing_research.sqlite3"
    if not path.is_file():
        return {}
    with closing(_ro(path)) as db:
        return {cik: (sic, name) for cik, sic, name in db.execute("SELECT cik,sic,sic_name FROM issuers WHERE sic!=''")}


def _read_trades(data):
    """Yield sanitized-ready lines from the three-year reconciled database and the newer live filings."""
    path = data / "insider_activity.sqlite3"
    known = set()
    counts = defaultdict(int)
    out = []
    if path.is_file():
        with closing(_ro(path)) as db:
            for filed, n in db.execute("SELECT filed,count(*) FROM forms WHERE filed>=? GROUP BY filed", (HISTORY_START,)):
                counts[filed] += n
            known = {r[0] for r in db.execute("SELECT accession FROM forms WHERE filed>=?", (HISTORY_START,))}
            for cik, filed, traded, code, shares, price, amount, owner, role, accession, nature in db.execute(
                    """SELECT t.cik,f.filed,t.date,t.code,t.shares,t.price,t.amount,f.owner,f.role,t.accession,t.direct_indirect
                       FROM trades t JOIN forms f USING(accession)
                       WHERE t.code IN ('P','S') AND t.kind='nonderiv' AND t.review_state='확인'
                         AND f.filed>=? AND t.amount>0 AND t.shares>0""", (HISTORY_START,)):
                out.append((str(cik).lstrip("0"), filed, traded or filed, code, shares, price, amount, owner or "", role or "", accession, nature or ""))
    live = data / "insider_live.sqlite3"
    if live.is_file():
        reports, issuer_of = [], {}
        with closing(_ro(live)) as db:
            for cik, accession, filed, payload in db.execute("SELECT cik,accession,filed,payload FROM reports WHERE filed>=?", (HISTORY_START,)):
                if accession in known:
                    continue
                counts[filed] += 1
                reports.append(json.loads(payload))
                issuer_of[accession] = str(cik).lstrip("0")
        effective, _ = reconcile(reports, HISTORY_START)
        for r in effective:
            if r["code"] in ("P", "S") and r["kind"] == "nonderiv" and r["review_state"] == "확인" and (r.get("amount") or 0) > 0 and (r.get("shares") or 0) > 0:
                out.append((issuer_of.get(r["accession"], ""), r["filed"], r["date"] or r["filed"], r["code"], r["shares"], r["price"],
                            r["amount"], r.get("owner") or "", r.get("role") or "", r["accession"], r.get("direct_indirect") or ""))
    return out, counts


def latest_complete_day(counts):
    """Newest filing day that has a normal volume of forms; a half-collected day would make a 1-day view empty."""
    days = sorted(counts)[-21:]
    if not days:
        return None
    typical = median(counts[d] for d in days)
    complete = [d for d in days if counts[d] >= 0.3 * typical]
    return date.fromisoformat(complete[-1] if complete else days[-1])


def build(data):
    data = Path(data)
    snap = Snapshot()
    roster = _read_universe(data)
    caps, quotes, sics = _read_caps(data), _read_quotes(data), _read_sic(data)
    for cik, listings in roster.items():
        listings = sorted(listings, key=lambda r: (r["ticker"] not in caps, r.get("kind") != "보통주", len(r["ticker"]), r["ticker"]))
        main = listings[0]
        cap = max((caps[r["ticker"]] for r in listings if r["ticker"] in caps), default=None)
        # Share classes of one issuer trade at very different prices (BRK.A vs BRK.B), so every class quote is a valid reference.
        prices = [quotes[r["ticker"]] for r in listings if r["ticker"] in quotes]
        sic, sic_name = sics.get(cik, ("", ""))
        snap.issuers[cik] = dict(cik=cik, ticker=main["ticker"], name=main["name"], exchange=main["exchange"], kind=main.get("kind", ""),
                                 cap=cap, prices=prices, sic=sic, sic_name=sic_name, key=_name_key(main["name"]))
    lines, counts = _read_trades(data)
    snap.asof = latest_complete_day(counts) or date.today()
    last = snap.asof.isoformat()
    recent_from = (snap.asof - timedelta(days=OLD_AFTER_DAYS)).isoformat()
    kept, seen = [], defaultdict(list)
    for cik, filed, traded, code, shares, price, amount, owner, role, accession, nature in lines:
        issuer = snap.issuers.get(cik)
        if issuer is None or filed > last:
            snap.excluded["범위 밖"] += 1
            continue
        recent = filed >= recent_from
        if issuer["cap"] and amount > issuer["cap"] * (1 if recent else OLD_CAP_MULTIPLE):
            snap.excluded["거래액이 시가총액 초과"] += 1
            continue
        band = PRICE_BAND if recent else OLD_PRICE_BAND
        if issuer["prices"] and not any(band[0] <= price / reference <= band[1] for reference in issuer["prices"]):
            snap.excluded["체결가가 현재 시세와 크게 다름"] += 1
            continue
        if not issuer["cap"] and amount > UNVERIFIED_CAP_CEILING:
            snap.excluded["시총 미확인 종목의 초대형 단일 거래"] += 1
            continue
        if _self_reported(owner, issuer["key"]):
            snap.excluded["발행사 본인 명의 신고"] += 1
            continue
        kept.append((cik, filed, traded, code, shares, price, amount, owner, role, accession, nature))
        seen[(cik, traded, code, shares, price)].append(len(kept) - 1)
    # The same trade can be filed once per joint reporter. Count it once when any copy is an indirect holding.
    drop = set()
    for indexes in seen.values():
        if len({kept[i][9] for i in indexes}) > 1 and any(kept[i][10] == "I" for i in indexes):
            keep = min(indexes, key=lambda i: (kept[i][10] == "I", kept[i][9]))
            drop.update(i for i in indexes if i != keep)
    snap.excluded["공동 신고 중복"] = len(drop)
    rows = []
    for i, (cik, filed, traded, code, shares, price, amount, owner, role, accession, nature) in enumerate(kept):
        if i not in drop:
            rows.append((filed, cik, "B" if code == "P" else "S", amount, owner, role, traded))
    rows.sort()
    snap.rows, snap.filed = rows, [r[0] for r in rows]
    sales = defaultdict(lambda: defaultdict(float))
    for filed, cik, side, amount, owner, role, traded in rows:
        if side == "S":
            sales[cik][traded] += amount
    snap.last_sale = {cik: max(days.items()) for cik, days in sales.items()}
    manifest = _open_manifest(data)[1].get("issuers", {})
    snap.first_filing = {cik: v.get("first_filing", "") for cik, v in manifest.items()}
    snap.loaded = time.monotonic()
    return snap


class Board:
    def __init__(self, data):
        self.data = Path(data)
        self.lock = threading.Lock()        # serializes only the very first build
        self.refreshing = threading.Lock()  # at most one background rebuild at a time
        self.snap = None
        self.key = None

    def _key(self):
        names = ("insider_activity.sqlite3", "insider_live.sqlite3", "insider_live.sqlite3-wal", "latest_listing_financials.sqlite3",
                 "filing_research.sqlite3", "universe.csv", "listing_quotes.csv", "insiders_5y.zip")
        return tuple(_stamp(self.data / n) for n in names)

    def snapshot(self):
        """The first call waits for the build; later calls always answer from the current snapshot at once."""
        snap = self.snap
        if snap is None:
            with self.lock:
                if self.snap is None:
                    key = self._key()
                    self.snap, self.key = build(self.data), key
                return self.snap
        if time.monotonic() - snap.loaded >= REFRESH_SECONDS:
            self._refresh_later()
        return snap

    def _refresh_later(self):
        if not self.refreshing.acquire(blocking=False):
            return

        def work():
            current = self.snap
            try:
                key = self._key()
                if key != self.key:
                    self.snap, self.key = build(self.data), key
                else:
                    current.loaded = time.monotonic()
            except Exception:
                current.loaded = time.monotonic()  # keep serving the old snapshot and try again after the interval
            finally:
                self.refreshing.release()

        threading.Thread(target=work, daemon=True, name="drakos-insider-refresh").start()

    def warm(self):
        threading.Thread(target=self.snapshot, daemon=True, name="drakos-insider-warm").start()

    # ----- tables ------------------------------------------------------------------------------------
    def meta(self):
        snap = self.snapshot()
        span = windows(snap.asof)
        capped = sum(1 for i in snap.issuers.values() if i["cap"])
        return dict(asof=snap.asof.isoformat(), periods=PERIODS, reversal=REVERSAL_PERIODS, first_buy=FIRST_BUY_PERIODS,
                    windows={k: [a.isoformat(), b.isoformat()] for k, (a, b) in span.items()},
                    issuers=len(snap.issuers), capped=capped, trades=len(snap.rows), excluded=dict(snap.excluded),
                    min_sector_stocks=MIN_SECTOR_STOCKS, quiet_days=FIRST_BUY_QUIET_DAYS)

    @staticmethod
    def _person(stat, side):
        people = stat["people"][side]
        if not people:
            return None
        owner, (amount, role) = max(people.items(), key=lambda kv: kv[1][0])
        return dict(owner=owner, role=role, amount=amount, people=len(people))

    def _row(self, snap, cik, stat):
        issuer = snap.issuers[cik]
        cap = issuer["cap"]
        buy, sell = (stat["buy"], stat["sell"]) if stat else (0.0, 0.0)
        return dict(ticker=issuer["ticker"], name=issuer["name"], exchange=issuer["exchange"], cap=cap,
                    sic=issuer["sic"], sector=issuer["sic_name"],
                    buy=buy, sell=sell, net=buy - sell, buys=stat["buys"] if stat else 0, sells=stat["sells"] if stat else 0,
                    buy_rel=100 * buy / cap if cap and buy else None, sell_rel=100 * sell / cap if cap and sell else None,
                    buyer=self._person(stat, "B") if stat else None, seller=self._person(stat, "S") if stat else None,
                    last_buy=stat["last"]["B"] or None if stat else None, last_sell=stat["last"]["S"] or None if stat else None)

    @staticmethod
    def _rank(rows, field, limit):
        eligible = [r for r in rows if r[field] is not None and r[field] > 0]
        eligible.sort(key=lambda r: (-r[field], r["ticker"]))
        return dict(total=len(eligible), rows=eligible[:limit])

    def ranking(self, period, side, basis, limit=MAX_ROWS):
        snap = self.snapshot()
        stats = snap.window(period)
        rows = [self._row(snap, cik, s) for cik, s in stats.items() if s["buy" if side == "buy" else "sell"] > 0]
        field = side if basis == "absolute" else side + "_rel"
        return dict(self._rank(rows, field, limit), period=period, side=side, basis=basis)

    def reversal(self, period, basis, limit=MAX_ROWS):
        snap = self.snapshot()
        rows = []
        for cik, s in snap.window(period).items():
            last = snap.last_sale.get(cik)
            if s["buy"] > 0 and last and s["buy"] > last[1]:
                row = self._row(snap, cik, s)
                row.update(last_sale_date=last[0], last_sale=last[1], multiple=s["buy"] / last[1])
                rows.append(row)
        return dict(self._rank(rows, "buy" if basis == "absolute" else "buy_rel", limit), period=period, basis=basis)

    def first_buy(self, period, basis, limit=MAX_ROWS):
        snap = self.snapshot()
        span = windows(snap.asof)[period]
        quiet_from = (span[0] - timedelta(days=FIRST_BUY_QUIET_DAYS)).isoformat()
        prior = snap.quiet_before(span)
        rows = []
        for cik, s in snap.window(period).items():
            if s["buy"] <= 0 or cik in prior:
                continue
            first = snap.first_filing.get(cik)
            if not first or first > quiet_from:
                continue  # listed or reporting for less than the quiet year
            row = self._row(snap, cik, s)
            rows.append(row)
        result = self._rank(rows, "buy" if basis == "absolute" else "buy_rel", limit)
        return dict(result, period=period, basis=basis, quiet_from=quiet_from)

    def _sector_rows(self, snap, period):
        stats = snap.window(period)
        groups = defaultdict(list)
        for cik, issuer in snap.issuers.items():
            if issuer["sic"]:
                groups[issuer["sic"]].append(cik)
        return stats, groups

    def sectors(self, period, side, basis, limit=MAX_ROWS):
        snap = self.snapshot()
        stats, groups = self._sector_rows(snap, period)
        key = "buy" if side == "buy" else "sell"
        rows = []
        for sic, ciks in groups.items():
            if len(ciks) < MIN_SECTOR_STOCKS:
                continue
            capped = [c for c in ciks if snap.issuers[c]["cap"]]
            ratios = [100 * stats[c][key] / snap.issuers[c]["cap"] if c in stats else 0.0 for c in capped]
            total = sum(stats[c][key] for c in ciks if c in stats)
            other = sum(stats[c]["sell" if side == "buy" else "buy"] for c in ciks if c in stats)
            rows.append(dict(sic=sic, name=snap.issuers[ciks[0]]["sic_name"], stocks=len(ciks), capped=len(capped),
                             active=sum(1 for c in ciks if c in stats and stats[c][key] > 0),
                             rel=sum(ratios) / len(ratios) if ratios else None, absolute=total, other=other))
        field = "absolute" if basis == "absolute" else "rel"
        eligible = [r for r in rows if r[field] is not None and r[field] > 0]
        eligible.sort(key=lambda r: (-r[field], r["sic"]))
        return dict(total=len(eligible), hidden=sum(1 for ciks in groups.values() if len(ciks) < MIN_SECTOR_STOCKS),
                    rows=eligible[:limit], period=period, side=side, basis=basis, min_stocks=MIN_SECTOR_STOCKS)

    def sector_stocks(self, sic, period, side, basis):
        snap = self.snapshot()
        stats, groups = self._sector_rows(snap, period)
        if sic not in groups:
            raise KeyError(sic)
        ciks = groups[sic]
        rows = [self._row(snap, c, stats.get(c)) for c in ciks]
        field = (side if basis == "absolute" else side + "_rel")
        rows.sort(key=lambda r: (-(r[field] or 0), r["ticker"]))
        return dict(sic=sic, name=snap.issuers[ciks[0]]["sic_name"], period=period, side=side, basis=basis, rows=rows,
                    stocks=len(rows), active=sum(1 for r in rows if (r[side] or 0) > 0))


def install(app, board):
    def check(period, allowed=tuple(PERIODS)):
        if period not in allowed:
            raise HTTPException(422, "지원하지 않는 기간입니다.")

    def limit_of(value):
        return max(1, min(int(value), MAX_ROWS))

    @app.get("/api/insiders/meta")
    def insider_meta():
        return board.meta()

    @app.get("/api/insiders/ranking")
    def insider_ranking(period: str = "1m", side: str = Query("buy", pattern="^(buy|sell)$"),
                        basis: str = Query("relative", pattern="^(relative|absolute)$"), limit: int = MAX_ROWS):
        check(period)
        return board.ranking(period, side, basis, limit_of(limit))

    @app.get("/api/insiders/reversal")
    def insider_reversal(period: str = "1m", basis: str = Query("relative", pattern="^(relative|absolute)$"), limit: int = MAX_ROWS):
        check(period, REVERSAL_PERIODS)
        return board.reversal(period, basis, limit_of(limit))

    @app.get("/api/insiders/first-buy")
    def insider_first_buy(period: str = "1m", basis: str = Query("relative", pattern="^(relative|absolute)$"), limit: int = MAX_ROWS):
        check(period, FIRST_BUY_PERIODS)
        return board.first_buy(period, basis, limit_of(limit))

    @app.get("/api/insiders/sectors")
    def insider_sectors(period: str = "1m", side: str = Query("buy", pattern="^(buy|sell)$"),
                        basis: str = Query("relative", pattern="^(relative|absolute)$"), limit: int = MAX_ROWS):
        check(period)
        return board.sectors(period, side, basis, limit_of(limit))

    @app.get("/api/insiders/sectors/{sic}")
    def insider_sector(sic: str, period: str = "1m", side: str = Query("buy", pattern="^(buy|sell)$"),
                       basis: str = Query("relative", pattern="^(relative|absolute)$")):
        check(period)
        try:
            return board.sector_stocks(sic, period, side, basis)
        except KeyError:
            raise HTTPException(404, "SEC 업종 분류에 없는 코드입니다.") from None
