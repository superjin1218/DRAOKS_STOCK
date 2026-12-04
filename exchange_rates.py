"""Dated ECB rates per EUR and BCRA quotes in ARS per USD."""
import bisect
import csv
import io
import math
import zipfile
from datetime import date,timedelta
from functools import lru_cache
from pathlib import Path

SOURCE="https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip"
BCRA="https://api.bcra.gob.ar/estadisticascambiarias/v1.0/Cotizaciones/USD"


def bcra_source(day):
    return f"{BCRA}?fechaDesde={day}&fechaHasta={day}"


@lru_cache(maxsize=2)
def _read_ars(path,mtime):
    with path.open(encoding="utf-8-sig",newline="") as f:
        values={r["date"]:float(r["ars_per_usd"]) for r in csv.DictReader(f)}
    return sorted(values),values


def ars_table(data):
    path=Path(data)/"ars_usd.csv"
    return _read_ars(path,path.stat().st_mtime_ns) if path.is_file() else ([],{})


def rate_on(ecb,ars,day,native,target):
    """Return target units per native unit. Each leg must share one date within seven days."""
    if not native or not target or native==target:return None
    if "ARS" not in (native,target):
        observed,rates=at(ecb,day)
        if native not in rates or target not in rates:return None
        return dict(date=observed,rate=rates[target]/rates[native],source=SOURCE,sources=[SOURCE])
    direct="USD" in (native,target)
    dates,pesos=ars
    end=bisect.bisect_right(dates,day)
    start=bisect.bisect_left(dates,(date.fromisoformat(day)-timedelta(days=7)).isoformat(),hi=end)
    for observed in reversed(dates[start:end]):
        p=pesos[observed]
        if not math.isfinite(p) or p<=0:continue
        sources=[bcra_source(observed)]
        if direct:
            rate=p if native=="USD" else 1/p
        else:
            rates=ecb[1].get(observed,{})
            other=native if target=="ARS" else target
            if other not in rates or "USD" not in rates:continue
            # Multiply ARS/USD by USD/EUR and divide by other/EUR.
            pesos_per_other=p*rates["USD"]/rates[other]
            rate=pesos_per_other if target=="ARS" else 1/pesos_per_other
            sources.append(SOURCE)
        return dict(date=observed,rate=rate,source=sources[0],sources=sources)
    return None


def bcra_values(pages,first,last):
    values={}
    for page in pages:
        if page.get("status")!=200:raise ValueError("BCRA USD response failed")
        for group in page["results"]:
            day=group["fecha"]
            if not first<=date.fromisoformat(day)<=last:raise ValueError("BCRA returned a date outside the request")
            observed=values.setdefault(day,set())
            for item in group["detalle"]:
                value=item.get("tipoCotizacion")
                if item.get("codigoMoneda")!="USD" or isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<=0:
                    raise ValueError("BCRA USD quote has an invalid currency or rate")
                observed.add(float(value))
    # Some historical dates have conflicting quotes without a revision timestamp.
    return {day:next(iter(v)) for day,v in values.items() if len(v)==1}


def save_bcra(data,pages,first,last):
    from market_data import _write_csv
    saved=ars_table(data)[1]
    fresh=bcra_values(pages,first,last)
    if not fresh or (saved and max(fresh)<max(saved)):raise ValueError("BCRA returned an empty or older series")
    records={day:value for day,value in saved.items() if not first.isoformat()<=day<=last.isoformat()}
    records.update(fresh)
    _write_csv(Path(data)/"ars_usd.csv",["date","ars_per_usd","source"],
               [dict(date=day,ars_per_usd=records[day],source=bcra_source(day)) for day in sorted(records)])
    return len(fresh)


def refresh_ars(data):
    import requests
    days,_=ars_table(data)
    end=date.today()
    first=date.fromisoformat(days[-1])-timedelta(days=14) if days else date(2015,1,1)
    offset,limit=0,1000
    pages=[]
    expected_count=None
    while True:
        response=requests.get(BCRA,params=dict(fechaDesde=first.isoformat(),fechaHasta=end.isoformat(),
                              offset=offset,limit=limit),timeout=30)
        response.raise_for_status()
        page=response.json()
        details=page["metadata"]["resultset"]
        count=int(details["count"])
        if expected_count is not None and count!=expected_count:raise ValueError("BCRA changed the result count during pagination")
        expected_count=count
        if (int(details["offset"])!=offset or int(details["limit"])!=limit or
            sum(len(r["detalle"]) for r in page["results"])!=min(limit,count-offset)):
            raise ValueError("BCRA returned an incomplete page")
        pages.append(page)
        offset+=limit
        if offset>=count:break
    return save_bcra(data,pages,first,end)


def parse(content):
    with zipfile.ZipFile(io.BytesIO(content)) as z, z.open("eurofxref-hist.csv") as f:
        days={}
        for r in csv.DictReader(io.TextIOWrapper(f,encoding="utf8")):
            day=r.pop("Date","")
            if not day or day<"2013-01-01" or day>date.today().isoformat():continue
            rates={"EUR":1.}
            for key,v in r.items():
                if len(key)!=3 or not v or v=="N/A":continue
                value=float(v)
                if value>0 and math.isfinite(value):rates[key]=value
            if "USD" in rates:days[day]=rates
    return days


@lru_cache(maxsize=2)
def _read(path,mtime):
    days=parse(path.read_bytes())
    return sorted(days),days


def table(data):
    path=Path(data)/"ecb_reference.zip"
    return _read(path,path.stat().st_mtime_ns) if path.is_file() else ([],{})


def at(table,day):
    dates,records=table
    index=bisect.bisect_right(dates,day)-1
    if index<0:return None,{}
    observed=dates[index]
    return (observed,records[observed]) if (date.fromisoformat(day)-date.fromisoformat(observed)).days<=7 else (None,{})


def refresh(data):
    import requests
    from market_data import _atomic
    response=requests.get(SOURCE,timeout=30);response.raise_for_status()
    fresh=parse(response.content)
    if not fresh or max(fresh)<max(table(data)[0],default=""):raise ValueError("ECB returned an older or empty series")
    _atomic(Path(data)/"ecb_reference.zip",response.content)


@lru_cache(maxsize=3)
def _yahoo_fx(path,mtime):
    values={}
    with path.open(encoding="utf-8-sig",newline="") as stream:
        for r in csv.DictReader(stream):
            values.setdefault(r["currency"],{})[r["date"]]=r
    return {currency:(sorted(rows),rows) for currency,rows in values.items()}


def yahoo_rate(data,day,currency):
    path=Path(data)/"yahoo_valuation_fx.csv"
    if not path.is_file():return None
    dates,rows=_yahoo_fx(path,path.stat().st_mtime_ns).get(currency,([],{}))
    idx=bisect.bisect_right(dates,day)-1
    if idx<0 or (date.fromisoformat(day)-date.fromisoformat(dates[idx])).days>7:return None
    row=rows[dates[idx]]
    return dict(date=row["date"],rate=float(row["usd_per_unit"]),source=row["source"])


def refresh_yahoo_fx(data,currencies):
    from datetime import datetime,timezone
    import requests
    from market_data import _csv,_write_csv
    path=Path(data)/"yahoo_valuation_fx.csv"
    rows={(r["currency"],r["date"]):r for r in _csv(path)}
    for currency in sorted(currencies):
        if len(currency)!=3 or not currency.isalpha() or currency!=currency.upper():continue
        symbol=currency+"=X"
        url="https://query1.finance.yahoo.com/v8/finance/chart/"+symbol
        try:
            response=requests.get(url,params=dict(range="1y",interval="1d"),headers={"User-Agent":"Mozilla/5.0"},timeout=15)
            response.raise_for_status()
            result=response.json()["chart"]["result"][0]
            if result["meta"]["symbol"]!=symbol or result["meta"]["currency"]!=currency:continue
            timestamps=result["timestamp"]
            closes=result["indicators"]["quote"][0]["close"]
            for stamp,value in zip(timestamps,closes,strict=True):
                day=datetime.fromtimestamp(stamp,timezone.utc).date().isoformat()
                if value and math.isfinite(value) and value>0 and day<datetime.now(timezone.utc).date().isoformat():
                    rows[currency,day]=dict(date=day,currency=currency,usd_per_unit=1/value,source=response.url)
        except (requests.RequestException,KeyError,ValueError,IndexError,TypeError):
            continue
    if rows:_write_csv(path,("date","currency","usd_per_unit","source"),rows.values())
