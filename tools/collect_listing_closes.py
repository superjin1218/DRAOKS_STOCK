"""Cache observed daily closes for listed US securities awaiting their full price history."""
import argparse
import csv
import math
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import date,datetime,timedelta,timezone
from email.utils import parsedate_to_datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import exchange_calendars
import requests

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from market_data import _csv,_ticker,_write_csv,yahoo_enabled
from price_queue import retry_seconds
from report_routes import _calendar,completed_session,session_close

SPARK="https://query1.finance.yahoo.com/v8/finance/spark"
HALTS="https://www.nasdaqtrader.com/rss.aspx?feed=tradehalts"
HALT_FIELDS=("ticker","cik","exchange","halt_date","halt_time","reason","resume_date","resume_time",
             "first_halted_session","first_resumed_session","active","as_of","last_seen","source")
NEW_YORK=ZoneInfo("America/New_York")


@lru_cache(maxsize=12000)
def market_date(timestamp):
    return datetime.fromtimestamp(timestamp,timezone.utc).astimezone(NEW_YORK).date().isoformat()


def provider_symbol(ticker):
    return _ticker(ticker).replace(".","-")


def _boundary_session(day,clock,opening):
    value=datetime.fromisoformat(day+"T"+clock).replace(tzinfo=NEW_YORK)
    cal=_calendar(value.year)
    session=cal.date_to_session(day,direction="next")
    if session.date()==value.date():
        boundary=(cal.session_open if opening else cal.session_close)(session).to_pydatetime()
        if (opening and value>boundary) or (not opening and value>=boundary):
            session=cal.next_session(session)
    return session.date().isoformat()


def parse_halts(raw,roster,prior=(),now=None):
    channel=ET.fromstring(raw).find("channel")
    tag="{http://www.nasdaqtrader.com/}"
    if channel is None or channel.findtext("description")!="NASDAQ Trade Halts":
        raise ValueError("Unexpected Nasdaq Trader halt feed")
    items=channel.findall("item")
    if len(items)!=int(channel.findtext(tag+"numItems","-1")):
        raise ValueError("Incomplete Nasdaq Trader halt feed")
    asof=parsedate_to_datetime(channel.findtext("pubDate")).astimezone(timezone.utc).isoformat()
    current=(now or datetime.now(timezone.utc)).astimezone(NEW_YORK)
    securities={r["ticker"]:r for r in roster}
    result={(r["ticker"],r["halt_date"],r["halt_time"]):dict(r,active="0",as_of=asof) for r in prior if r["ticker"] in securities
            and r["cik"]==securities[r["ticker"]].get("cik","")}
    for item in items:
        def get(name):
            return (item.findtext(tag+name) or "").strip()
        ticker=get("IssueSymbol")
        if ticker not in securities:
            continue
        row=securities[ticker]
        halt_date=datetime.strptime(get("HaltDate"),"%m/%d/%Y").date().isoformat()
        halt_time=get("HaltTime")
        resume_date=datetime.strptime(get("ResumptionDate"),"%m/%d/%Y").date().isoformat() if get("ResumptionDate") else ""
        resume_time=get("ResumptionTradeTime")
        resumed=datetime.fromisoformat(resume_date+"T"+resume_time).replace(tzinfo=NEW_YORK) if resume_date and resume_time else None
        first=_boundary_session(halt_date,halt_time,True)
        after=_boundary_session(resume_date,resume_time,False) if resumed else ""
        active=datetime.fromisoformat(halt_date+"T"+halt_time).replace(tzinfo=NEW_YORK)<=current and (not resumed or resumed>current)
        result[ticker,halt_date,halt_time]=dict(ticker=ticker,cik=row.get("cik",""),exchange=row["exchange"],
                halt_date=halt_date,halt_time=halt_time,reason=get("ReasonCode"),resume_date=resume_date,resume_time=resume_time,
                first_halted_session=first,first_resumed_session=after,active="1" if active else "0",as_of=asof,last_seen=asof,source=HALTS)
    return sorted(result.values(),key=lambda r:(r["ticker"],r["halt_date"],r["halt_time"]))


def refresh_listing_halts(data):
    data=Path(data)
    response=requests.get(HALTS,timeout=(5,15))
    response.raise_for_status()
    path=data/"listing_halts.csv"
    prior=_csv(path)
    updated=parse_halts(response.content,_csv(data/"universe.csv"),prior)
    if prior and updated and max(r["as_of"] for r in prior)>max(r["as_of"] for r in updated):
        return prior
    _write_csv(path,HALT_FIELDS,updated)
    _record_halt_quotes(data,updated)
    return updated


def _record_halt_quotes(data,halts):
    path=data/"listing_halt_last_trades.csv"
    rows=_csv(path)
    keys={(r["ticker"],r["cik"],r["halt_date"]) for r in rows}
    added=False
    for h in halts:
        ticker=h["ticker"]
        if h["active"]!="1" or (ticker,h["cik"],h["halt_date"]) in keys:
            continue
        points=[]
        for point in _csv(data/"prices"/(ticker+".csv")):
            day=point["date"]
            if day>h["halt_date"] or day>=h["first_halted_session"]:
                continue
            try:
                price=float(point["close"])
                volume=float(point.get("volume") or 0)
            except (TypeError,ValueError,KeyError):
                continue
            if math.isfinite(price) and price>0 and math.isfinite(volume) and volume>0:
                points.append((day,price,int(volume)))
        if points:
            day,price,volume=max(points)
            rows.append(dict(ticker=ticker,cik=h["cik"],halt_date=h["halt_date"],trade_date=day,price=price,currency="USD",
                         volume=volume,price_type="provider_reported_close",source=f"https://finance.yahoo.com/quote/{provider_symbol(ticker)}/history/"))
            added=True
    if added:
        _write_csv(path,list(rows[0]),rows)


def observations(ticker,payload,sessions,listed=""):
    symbol=provider_symbol(ticker)
    result=payload.get(symbol)
    if not isinstance(result,dict) or result.get("symbol")!=symbol:
        return [],"provider_omitted"
    stamps=result.get("timestamp")
    closes=result.get("close")
    if not isinstance(stamps,list) or not isinstance(closes,list) or len(stamps)!=len(closes):
        return [],"invalid_series"
    points={}
    conflicts=set()
    for stamp,price in zip(stamps,closes):
        if type(stamp) not in (int,float) or type(price) not in (int,float) or not math.isfinite(price) or price<=0:
            continue
        try:
            day=market_date(stamp)
        except (ValueError,OverflowError,OSError):
            continue
        if day in sessions and day>=listed:
            if day in points and points[day]!=price:
                conflicts.add(day)
            points[day]=price
    for day in conflicts:
        del points[day]
    return [(day,points[day]) for day in sorted(points)],"observed" if points else "no_completed_observation"


def download(session,symbols,period="10y"):
    params={"symbols":",".join(symbols),"range":period,"interval":"1d"}
    for attempt in range(5):
        try:
            response=session.get(SPARK,params=params,timeout=(6,30))
            if response.status_code in {403,429,500,502,503,504} and attempt<4:
                wait=retry_seconds(response.headers.get("Retry-After"),60*(2**attempt) if response.status_code in {403,429} else 2**attempt,time.time())
                print("Yahoo",response.status_code,"retry in",round(wait),"s",flush=True)
                time.sleep(wait)
                continue
            response.raise_for_status()
            payload=response.json()
            if not isinstance(payload,dict):
                raise ValueError("Unexpected Yahoo spark response")
            return payload
        except (requests.Timeout,requests.ConnectionError):
            if attempt==4:
                raise
            time.sleep(2**attempt)


def last_cached_day(path):
    with path.open("rb") as source:
        source.seek(max(0,path.stat().st_size-512))
        lines=source.read().splitlines()
    return lines[-1][:10].decode("ascii",errors="ignore") if lines else ""


def coverage_summary(audit,reference_symbols,halt_asof):
    result=[]
    for exchange in ("Nasdaq","NYSE","NYSE American","All"):
        rows=[r for r in audit if exchange=="All" or r["exchange"]==exchange]
        if not rows:
            continue
        result.append(dict(exchange=exchange,asof=rows[0]["asof"],halt_feed_as_of=halt_asof,listings=len(rows),
                      provider_price_history=sum(bool(r["observations"]) for r in rows),
                      outside_full_session_halt=sum(bool(r["eligible_closes"]) for r in rows),
                      dated_price_including_exchange_last_trade=sum(bool(r["eligible_closes"]) or r["ticker"] in reference_symbols for r in rows),
                      latest_session_close=sum(r["eligible_through"]==str(r["asof"]) for r in rows),
                      currently_halted=sum(r["active_halt"] for r in rows),
                      confirmed_halt_references=sum(r["active_halt"] and r["ticker"] in reference_symbols for r in rows),
                      awaiting_first_session=sum(r["status"]=="awaiting_first_completed_session" for r in rows),
                      vendor_dates_in_full_halts=sum(r["halted_provider_marks"] for r in rows)))
    return result


def collect(data, *, refresh=False):
    if not yahoo_enabled():
        print("Yahoo collection disabled",flush=True)
        return {}
    data=Path(data)
    asof=completed_session()
    try:
        first=asof.replace(year=asof.year-10)
    except ValueError:
        first=date(asof.year-10,2,28)
    calendar=exchange_calendars.get_calendar("NASDAQ",start=first.isoformat(),end=asof.isoformat())
    sessions={d.date().isoformat() for d in calendar.sessions}
    closed=session_close(asof).timestamp()
    changes={r["ticker"]:r["effective"] for r in _csv(data/"listing_symbol_changes.csv")}
    rows=_csv(data/"universe.csv")
    if not rows or len({provider_symbol(r["ticker"]) for r in rows})!=len(rows):
        raise ValueError("Incomplete or ambiguous canonical listing symbols")
    folder=data/"listing_closes"
    audit_path=data.parent/".cache"/"us-equities"/"listing-close-coverage.csv"
    unavailable={r["ticker"]:r["status"] for r in _csv(audit_path) if r["asof"]==asof.isoformat()
                 and r["status"] in {"provider_omitted","no_completed_observation"}}
    latest={}
    pending=[]
    for row in rows:
        ticker=row["ticker"]
        file=folder/(ticker+".csv")
        if changes.get(ticker,"")>asof.isoformat():
            latest[ticker]="awaiting_first_completed_session"
        elif not refresh and (data/"prices"/(ticker+".csv")).is_file():
            latest[ticker]="individual"
        elif file.is_file() and file.stat().st_mtime>=closed and (not refresh or last_cached_day(file)==asof.isoformat()):
            latest[ticker]="spark"
        elif not refresh and ticker in unavailable:
            latest[ticker]=unavailable[ticker]
        else:
            pending.append(ticker)
    pending.sort(key=lambda ticker:((folder/(ticker+".csv")).is_file(),ticker))
    with requests.Session() as session:
        session.headers.update({"User-Agent":"DRAKOS/1.0 (personal equity research; Python requests)","Accept":"application/json"})
        for offset in range(0,len(pending),20):
            batch=[t for t in pending[offset:offset+20] if refresh or not (data/"prices"/(t+".csv")).is_file()]
            if not batch:
                continue
            period="1mo" if refresh and all(((folder/(t+".csv")).is_file() or (data/"prices"/(t+".csv")).is_file()) for t in batch) else "10y"
            symbols=[provider_symbol(t) for t in batch]
            payload=download(session,symbols,period) if refresh else download(session,symbols)
            for ticker in batch:
                points,status=observations(ticker,payload,sessions,changes.get(ticker,""))
                if points:
                    file=folder/(ticker+".csv")
                    old=_csv(file)
                    if old and points[-1][0]<old[-1]["date"]:
                        latest[ticker]="spark_prior_newer"
                        continue
                    if old and period=="1mo":
                        recent={d:v for d,v in points}
                        overlap=[(float(r["close"]),recent[r["date"]]) for r in old if r["date"] in recent]
                        if len(overlap)<3 or any(abs(a-b)>=.005 for a,b in overlap[-10:]):
                            full=download(session,[provider_symbol(ticker)])
                            points,status=observations(ticker,full,sessions,changes.get(ticker,""))
                            if not points or points[-1][0]<old[-1]["date"]:
                                latest[ticker]="spark_prior_newer"
                                continue
                        else:
                            points=[(r["date"],float(r["close"])) for r in old if r["date"]<points[0][0]]+points
                    for attempt in range(6):
                        try:
                            _write_csv(file,("date","close"),(dict(date=d,close=v) for d,v in points))
                            break
                        except PermissionError:
                            if attempt==5:
                                raise
                            time.sleep(.1*2**attempt)
                    latest[ticker]="spark"
                else:
                    latest[ticker]=status
            if offset%400==0:
                print(asof,offset+len(batch),"/",len(pending),Counter(latest.values()),flush=True)
            time.sleep(.75)
    audit=[]
    try:
        halts=refresh_listing_halts(data)
    except (OSError,ValueError,ET.ParseError,requests.RequestException) as exc:
        halts=_csv(data/"listing_halts.csv")
        print("Halt feed unavailable:",type(exc).__name__,flush=True)
    blocked={}
    active_halts=set()
    for h in halts:
        if h["active"]=="1":
            active_halts.add(h["ticker"])
        end=h["first_resumed_session"]
        if not end:
            confirmed=completed_session(now=datetime.fromisoformat(h["last_seen"]))
            end=(confirmed+timedelta(days=1)).isoformat()
        blocked.setdefault(h["ticker"],[]).append((h["first_halted_session"],end))
    for row in rows:
        ticker=row["ticker"]
        status=latest.get(ticker,"provider_omitted")
        if not refresh and (data/"prices"/(ticker+".csv")).is_file():
            status="individual"
        file=(data/"prices" if status=="individual" else folder)/(ticker+".csv")
        count,first_seen,last_seen=0,"",""
        eligible,traded,nontrading,eligible_through,last_trade=0,0,0,"",""
        windows=blocked.get(ticker,())
        if file.is_file():
            with file.open(encoding="utf-8-sig",newline="") as source:
                for point in csv.DictReader(source):
                    try:
                        price=float(point["close"])
                    except (ValueError,TypeError,KeyError):
                        continue
                    if point["date"] in sessions and point["date"]>=changes.get(ticker,"") and price>0 and math.isfinite(price):
                        count+=1
                        first_seen=first_seen or point["date"]
                        last_seen=point["date"]
                        if any(start<=last_seen<stop for start,stop in windows):
                            nontrading+=1
                        else:
                            eligible+=1
                            eligible_through=last_seen
                            try:
                                volume=float(point.get("volume") or 0)
                            except (ValueError,TypeError):
                                volume=0
                            if volume>0 and math.isfinite(volume):
                                traded+=1
                                last_trade=last_seen
        if not count and changes.get(ticker,"")>asof.isoformat():
            status="awaiting_first_completed_session"
        elif not count and status in {"individual","spark","spark_prior_newer"}:
            status="no_completed_observation"
        audit.append(dict(ticker=ticker,exchange=row["exchange"],asof=asof,status=status,observations=count,first=first_seen,last=last_seen,
                     eligible_closes=eligible,eligible_through=eligible_through,halted_provider_marks=nontrading,
                     volume_confirmed_sessions=traded,last_volume_confirmed=last_trade,active_halt=int(ticker in active_halts)))
    _write_csv(audit_path,list(audit[0]),audit)
    identities={r["ticker"]:r.get("cik","") for r in rows}
    refs={r["ticker"] for r in _csv(data/"listing_halt_last_trades.csv") if r["cik"]==identities.get(r["ticker"])}
    summary=coverage_summary(audit,refs,max((r["as_of"] for r in halts),default=""))
    _write_csv(audit_path.with_name("listing-close-summary.csv"),list(summary[0]),summary)
    return Counter(r["status"] for r in audit)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    parser.add_argument("--refresh",action="store_true")
    args=parser.parse_args()
    print(collect(args.data,refresh=args.refresh),flush=True)
