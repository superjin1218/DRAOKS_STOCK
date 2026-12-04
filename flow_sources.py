"""Collect a frozen regular-session snapshot. Store immutable, per-run ticker observations."""
import hashlib
import json
import os
import zlib
from collections import defaultdict
from datetime import datetime, timedelta
from itertools import groupby

import requests

import market_data as market
from flow_market import NY, sessions, yahoo_bars


def credentials():
    return (os.getenv("APCA_API_KEY_ID", ""), os.getenv("APCA_API_SECRET_KEY", ""))


def save(path, value):
    market._atomic(path, zlib.compress(json.dumps(value, ensure_ascii=False, allow_nan=False,
                                                  separators=(",", ":")).encode(), 3))


def read(path):
    return json.loads(zlib.decompress(path.read_bytes())) if path.is_file() else {}


def daily_observations(db, data, roster, stamps, window, stop, request_price):
    """Read only changed price files. One SQLite read recovers normalized bars on restart."""
    from concurrent.futures import ThreadPoolExecutor
    first,last=window["base"][0],window["current"][-1]
    existing={r["ticker"]:r for r in db.execute("SELECT * FROM flow_daily")}
    observations,changed={},[]
    for row,stamp in zip(roster,stamps):
        symbol=row["ticker"]
        record=existing.get(symbol)
        signature=json.dumps(stamp)
        if record and record["stamp"]==signature and record["first_day"]<=first:
            observations[symbol]=json.loads(zlib.decompress(record["bars"]))
        elif stamp[0]:
            changed.append((symbol,signature))
    def load_price(item):
        if stop.is_set():
            raise InterruptedError()
        symbol,signature=item
        rows=yahoo_bars(data,symbol,first,"9999-12-31")
        packed=zlib.compress(json.dumps(rows,separators=(",",":")).encode(),1)
        return symbol,signature,rows,packed
    updates=[]
    with ThreadPoolExecutor(max_workers=8,thread_name_prefix="flow-local-quotes") as pool:
        for symbol,signature,rows,packed in pool.map(load_price,changed):
            observations[symbol]=rows
            updates.append((symbol,signature,first,packed))
    with db:
        db.executemany("INSERT OR REPLACE INTO flow_daily VALUES(?,?,?,?)",updates)
    if request_price:
        for row in roster:
            if last not in observations.get(row["ticker"],{}):
                request_price(row["ticker"])
    return observations


def sip_batch(symbols, schedule, start, end, minutes, stop):
    key, secret = credentials()
    headers = {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}
    params = dict(symbols=",".join(symbols), timeframe=f"{minutes}Min", feed="sip", adjustment="split",
                  start=start.isoformat(), end=end.isoformat(), limit=10000)
    totals = defaultdict(dict)
    while not stop.is_set():
        for attempt in range(3):
            response = requests.get("https://data.alpaca.markets/v2/stocks/bars", params=params,
                                    headers=headers, timeout=(5, 30))
            if response.status_code not in (429, 500, 502, 503, 504) or attempt == 2:
                response.raise_for_status()
                break
            delay = response.headers.get("Retry-After", "")
            if stop.wait(min(int(delay),60) if delay.isdigit() else 3*(attempt+1)):
                raise InterruptedError()
        page = response.json()
        for symbol, rows in page["bars"].items():
            if symbol not in symbols:
                continue
            for r in rows:
                stamp = datetime.fromisoformat(r["t"].replace("Z","+00:00")).astimezone(NY)
                day = stamp.date().isoformat()
                bounds = schedule.get(day)
                if not bounds or stamp < bounds[0] or stamp+timedelta(minutes=minutes)>bounds[1]:
                    continue
                price, volume = market._num(r.get("vw")), market._num(r.get("v"))
                if price is None or volume is None or price <= 0 or volume < 0:
                    continue
                bar = totals[symbol].setdefault(day, [0,0,None,r["o"]])
                bar[0] += price*volume
                bar[1] += volume
                bar[2] = r["c"]
        token = page.get("next_page_token")
        if not token:
            return totals
        params["page_token"] = token
    raise InterruptedError()


def collect_sip(shared, symbols, win, stop):
    kind = "partial" if win["intraday"] else "daily"
    if kind == "partial" and not win["intraday"]:
        return {}
    cutoff = datetime.fromisoformat(win["cutoff"])
    schedule = {day:(opening,closing) for day,opening,closing in sessions(cutoff.date())}
    if kind == "partial":
        duration = cutoff - schedule[win["current"][0]][0]
        schedule = {d:(schedule[d][0],schedule[d][0]+duration) for d in win["base"]+win["current"]}
    else:
        needed = win["base"]+win["current"]
        schedule = {d:schedule[d] for d in needed}
    observations = {}
    for offset in range(0,len(symbols),64):
        if stop.is_set():
            raise InterruptedError()
        batch = symbols[offset:offset+64]
        signature = hashlib.sha256(",".join(batch).encode()).hexdigest()[:20]
        # Same complete session ranges are reusable across runs. Partial bars additionally depend on clock time.
        for _, month in groupby(sorted(schedule),key=lambda d:d[:7]):
            days = list(month)
            clock = cutoff.strftime("%H%M") if kind=="partial" else "close"
            cache = shared/f"{signature}-{days[0]}-{days[-1]}-{clock}.z"
            if cache.is_file():
                values = read(cache)
            else:
                bounds = {d:schedule[d] for d in days}
                values = sip_batch(batch, bounds, bounds[days[0]][0], bounds[days[-1]][1],
                                   5 if kind=="partial" else 30, stop)
                save(cache, values)
            for symbol, bars in values.items():
                observations.setdefault(symbol, {}).update(bars)
    return observations
