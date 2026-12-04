"""Point-in-time Nasdaq membership, US sessions and comparable dollar-volume windows."""
import csv
from datetime import timedelta
from functools import lru_cache
from math import log, sqrt
from statistics import pstdev
from zoneinfo import ZoneInfo

import exchange_calendars

import industry_analysis
import industry_roles
import market_data as market
import segment_markets


NY = ZoneInfo("America/New_York")
PERIODS = {"today": 1, "yesterday": 1, "1w": 5, "4w": 20, "3m": 63, "6m": 126, "1y": 252}
LABELS = dict(zip(PERIODS, ("오늘", "어제", "1주", "4주", "3달", "6달", "1년")))
UNKNOWN = "UNCLASSIFIED"
# A most-specific (detail) sector stands on its own only with this many stocks; otherwise its stocks are pooled upward.
DETAIL_MIN = 10
# A parent sector is accepted as soon as its pooled stocks reach this many. Pools that never reach it are dropped.
PARENT_MIN = 5


def grouping_version():
    """Part of every run signature, so changing the thresholds rebuilds the rankings."""
    return f"rollup-{DETAIL_MIN}-{PARENT_MIN}-v1"


def consolidate(members, terms):
    """Pool thin detail sectors into the nearest parent sector so each ranked row is a real group of stocks."""
    children = {}
    for code, row in terms.items():
        if row.get("parent"):
            children.setdefault(row["parent"], []).append(code)
    own = {}
    for symbol, member in members.items():
        if member["code"] != UNKNOWN:
            own.setdefault(member["code"], []).append(symbol)
    groups, visited = {}, set()

    def pool(code):
        """Return the stocks still unplaced below this node and whether any descendant already formed a group."""
        if code in visited:
            return [], False
        visited.add(code)
        pooled, closed = list(own.get(code, ())), False
        for child in sorted(children.get(code, ())):
            rest, child_closed = pool(child)
            pooled += rest
            closed |= child_closed
        need = PARENT_MIN if children.get(code) else DETAIL_MIN
        if len(pooled) >= need:
            groups[code] = (pooled, closed)
            return [], True
        return pooled, closed

    roots = [c for c, row in terms.items() if not row.get("parent") or row["parent"] not in terms]
    roots += [c for c in own if c not in terms]
    left = [symbol for root in sorted(set(roots)) for symbol in pool(root)[0]]
    result = {symbol: dict(member) for symbol, member in members.items()}
    for code, (pooled, remainder) in groups.items():
        term = terms.get(code, {})
        name = term.get("name_ko") or next(result[s]["sector"] for s in pooled)
        for symbol in pooled:
            member = result[symbol]
            member.update(detail_code=member["code"], detail_sector=member["sector"], code=code,
                          sector=name + (" · 그 외 세부" if remainder else ""), path=term.get("path", name))
    for symbol in left:
        result[symbol].update(detail_code=result[symbol]["code"], detail_sector=result[symbol]["sector"],
                              code=UNKNOWN, sector="미분류", path="")
    return result


@lru_cache(maxsize=8)
def sessions(day):
    cal = exchange_calendars.get_calendar("XNYS")
    dates = cal.sessions_in_range(day - timedelta(days=810), day)
    return [(d.date().isoformat(), cal.session_open(d).to_pydatetime().astimezone(NY),
             cal.session_close(d).to_pydatetime().astimezone(NY)) for d in dates]


def windows(now, sip):
    local = now.astimezone(NY)
    available = local - timedelta(minutes=15) if sip else local
    days = sessions(local.date())
    closed = [s for s in days if s[2] <= available]
    active = days[-1] if sip and days[-1][1] <= available < days[-1][2] else None
    result = {}
    for period, count in PERIODS.items():
        sample = closed[:-1] if period == "yesterday" and not active else closed
        current, base = sample[-count:], sample[-count-(20 if count == 1 else count):-count]
        cutoff = current[-1][2]
        intraday = period == "today" and active is not None
        if intraday:
            cutoff = available.replace(minute=available.minute//5*5, second=0, microsecond=0)
            current = [active]
            elapsed = cutoff - active[1]
            base = [s for s in closed if s[2]-s[1] >= elapsed][-20:]
        result[period] = dict(current=[s[0] for s in current], base=[s[0] for s in base],
                              cutoff=cutoff.isoformat(), intraday=intraday)
    return result


def nasdaq(data):
    roster={}
    for r in market._csv(data/"universe.csv"):
        if (r.get("exchange") or "Nasdaq").casefold()=="nasdaq":
            ticker=market._ticker(r["ticker"])
            roster[ticker]={**r,"ticker":ticker,"cik":market._cik(r["cik"]) if r.get("cik") else ""}
    return list(roster.values())


def primary_sectors(data, db, roster, cutoff):
    """Use directly evidenced sectors only, never a parent inherited from a child."""
    import research
    with research._connection(db) as conn:
        terms = industry_analysis._terms(conn, data)
    roles = industry_roles.by_issuer(data)
    assigned = {}
    for row in roster:
        symbol, cik = row["ticker"], row["cik"]
        prior = [r for r in roles.get(cik, ()) if r["date"] < cutoff and industry_roles.relation(r) == "direct"]
        primary = {r["code"] for r in prior if r["scope"] == "company"}
        codes = primary or {r["code"] for r in prior}
        codes = {c for c in codes if not any(other.startswith(c+".") for other in codes)}
        code = next(iter(codes)) if len(codes) == 1 else UNKNOWN
        evidence = next((r["source"] for r in reversed(prior) if r["code"] == code), "")
        if cik and (data/cik/"segments.csv").is_file():
            facts = market._csv(data/cik/"segments.csv")
            mapped = segment_markets.mapped(cik, facts)
            filings = market._read_json(data/cik/"metadata.json").get("filings", []) if mapped else []
            dates = {f.get("accession","").replace("-",""):f.get("date","") for f in filings if f.get("accession")}
            eligible = []
            for r in mapped:
                filed = next((d for a,d in dates.items() if a in r["url"]), "")
                if filed and filed < cutoff:
                    eligible.append(r)
            if eligible:
                latest = max(r["date"] for r in eligible)
                ranked = sorted((r for r in eligible if r["date"] == latest), key=lambda r:r["weight"], reverse=True)
                # A partially mapped segment report cannot establish a winner unless it beats the unassigned share.
                if ranked[0]["weight"] > max(100-sum(r["weight"] for r in ranked), ranked[1]["weight"] if len(ranked)>1 else 0):
                    code, evidence = ranked[0]["code"], ranked[0]["url"]
        assigned[symbol] = dict(ticker=symbol, name=row["name"], cik=cik, code=code,
                                sector=terms.get(code, {}).get("name_ko", "미분류" if code==UNKNOWN else code),
                                classification_source=evidence)
    return consolidate(assigned, terms)


def yahoo_bars(data, symbol, first, last):
    path = data/"prices"/(market._ticker(symbol)+".csv")
    if not path.is_file():
        return {}
    partial = market._read_json(path.with_suffix(".json")).get("partial_session")
    bars = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        fields=next(csv.reader(stream),[])
        lines=(line for line in stream if first<=line[:10]<=last) if fields[:1]==["date"] else stream
        for r in csv.DictReader(lines,fieldnames=fields):
            day = r["date"]
            if first <= day <= last and day != partial:
                close, vol = market._num(r.get("close")), market._num(r.get("volume"))
                amount=market.daily_turnover(close,vol)
                if amount is not None:
                    bars[day] = [amount, vol, market._num(r.get("adj_close")) or close]
    return bars


def measure(bars, window):
    """Bar values are estimated dollars, shares and comparable closing price."""
    current, base = window["current"], window["base"]
    if any(d not in bars for d in (*current, *base)):
        return None
    previous = sum(bars[d][0] for d in base)/len(base)
    latest = sum(bars[d][0] for d in current)/len(current)
    if previous <= 0:
        return None
    # Intraday uses regular-session open to cutoff, not yesterday's same-clock price.
    start = bars[current[0]][3] if window["intraday"] else bars[base[-1]][2]
    end = bars[current[-1]][2]
    closes=[start]+[bars[d][2] for d in current]
    changes=[log(b/a) for a,b in zip(closes,closes[1:]) if a and b and a>0 and b>0]
    peak=0
    drawdown=0
    for price in closes:
        if price and price>0:
            peak=max(peak,price)
            drawdown=min(drawdown,100*(price/peak-1))
    return dict(current=latest, base=previous, delta=latest-previous, pct=100*(latest/previous-1),
                ret=100*(end/start-1) if start and end else None,
                volatility=100*pstdev(changes)*sqrt(252) if len(changes)>1 else None,
                drawdown=drawdown if len(changes)>1 else None,
                rising_days=sum(bars[d][0] > previous for d in current))


def rank_sectors(members, observations, window):
    groups = {}
    for symbol, member in members.items():
        sector = groups.setdefault(member["code"], dict(code=member["code"],name=member["sector"],path=member.get("path",""),
                                                        members=[],excluded=[]))
        stats = measure(observations.get(symbol, {}), window)
        if stats:
            sector["members"].append({**member, **stats})
        else:
            sector["excluded"].append(symbol)
    all_rows = [r for g in groups.values() for r in g["members"]]
    total = sum(r["current"] for r in all_rows)
    before = sum(r["base"] for r in all_rows)
    returns = [r["ret"] for r in all_rows if r["ret"] is not None]
    market_return = sum(returns)/len(returns) if returns else None
    for g in groups.values():
        rows = g["members"]
        latest = sum(r["current"] for r in rows)
        previous = sum(r["base"] for r in rows)
        positive = sum(max(r["delta"],0) for r in rows)
        rets = [r["ret"] for r in rows if r["ret"] is not None]
        sector_return=sum(rets)/len(rets) if rets else None
        for r in rows:
            r["relative"] = r["ret"]-market_return if r["ret"] is not None else None
            r["sector_relative"] = r["ret"]-sector_return if r["ret"] is not None else None
            r["share_change"] = 100*(r["current"]/total-r["base"]/before) if total and before else None
        g.update(current=latest, base=previous, delta=latest-previous, pct=100*(latest/previous-1) if previous else None,
                 relative=sum(rets)/len(rets)-market_return if rets else None,
                 share_change=100*(latest/total-previous/before) if total and before else None,
                 rising=sum(r["delta"]>0 for r in rows), included=len(rows), total=len(rows)+len(g["excluded"]),
                 leader_share=100*max(r["delta"] for r in rows)/positive if positive else None)
    return groups
