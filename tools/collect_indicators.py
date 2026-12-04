"""Refresh public economic observations and contract-specific EOD prices for local research."""
import argparse
import calendar
import csv
import io
import json
import math
import re
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import NormalDist
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import openpyxl
import requests
from bs4 import BeautifulSoup

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from indicators import CATALOG, PROVIDERS, observation, read_rows, write_series
from tools.industry_benchmarks import crop_balance, fdic
from tools.collect_specialist_series import specialist

UA={"User-Agent":"DRAKOS/1.0 (personal equity research; Python requests)"}
BULK_FED="https://www.stlouisfed.org/-/media/project/frbstl/stlouisfed/research/fred-md/monthly/"
CFE="https://www-api.cboe.com/us/futures/market_statistics/settlement/"
MONTHS="FGHJKMNQUVXZ"
TODAY=date.today()


def get(url, **kwargs):
    response=requests.get(url,headers=UA,timeout=(6,25),**kwargs)
    response.raise_for_status()
    return response


def subset(provider):
    return {r["series"]:key for key,r in CATALOG.items() if r["provider"]==provider}


def month_end(year, month):
    return date(year,month,calendar.monthrange(year,month)[1]).isoformat()


def month_shift(day,n):
    m=day.year*12+day.month-1+n
    return date(m//12,m%12+1,1)


def fed():
    for n in (0,-1,-2):
        vintage=month_shift(TODAY,n).strftime("%Y-%m")
        url=BULK_FED+vintage+"-md.csv"
        try:
            response=requests.get(url,timeout=(6,14))
            response.raise_for_status()
            raw=response.content.decode("utf-8-sig")
        except requests.RequestException:
            continue
        if raw.lstrip().startswith("sasdate,"):
            break
    else:
        raise ValueError("FRED-MD CSV unavailable")
    for row in csv.DictReader(io.StringIO(raw)):
        try:
            day=datetime.strptime(row["sasdate"],"%m/%d/%Y")
        except ValueError:
            continue
        if day.year<TODAY.year-11:
            continue
        for column,key in subset("fed").items():
            yield observation(key,month_end(day.year,day.month),row.get(column),url=url,vintage=vintage)


def commodities():
    base=PROVIDERS["wb"]["url"]
    page=BeautifulSoup(get(base).content,"html.parser")
    link=next(a["href"] for a in page.select("a[href]") if "CMO-Historical-Data-Monthly.xlsx" in a["href"])
    book=openpyxl.load_workbook(io.BytesIO(get(link).content),read_only=True,data_only=True)
    try:
        it=iter(book["Monthly Prices"].values)
        header=next(row for row in it if "Crude oil, WTI" in row)
        keys={i:subset("wb")[str(col).strip()] for i,col in enumerate(header) if str(col).strip() in subset("wb")}
        for row in it:
            stamp=re.fullmatch(r"(\d{4})M(\d\d)",str(row[0]))
            if stamp and int(stamp[1])>=TODAY.year-11:
                for col, key in keys.items():
                    yield observation(key,month_end(int(stamp[1]),int(stamp[2])),row[col],url=link)
    finally:
        book.close()


def real_estate():
    url="https://www.fhfa.gov/hpi/download/monthly/hpi_master.csv"
    for r in csv.DictReader(io.StringIO(get(url).content.decode("utf-8-sig"))):
        if (r["place_id"]=="USA" and r["frequency"]=="monthly" and r["hpi_flavor"]=="purchase-only"
                and r["hpi_type"]=="traditional" and int(r["yr"])>=TODAY.year-11):
            yield observation("hpi",month_end(int(r["yr"]),int(r["period"])),r["index_sa"],url=url)


def mortgage():
    url="https://www.freddiemac.com/pmms/docs/PMMS_history.csv"
    for r in csv.DictReader(io.StringIO(get(url).content.decode("utf-8-sig"))):
        day=datetime.strptime(r["date"],"%m/%d/%Y").date()
        if day.year>=TODAY.year-11:
            yield observation("mortgage",day.isoformat(),r["pmms30"],url=url)


def bls():
    ids=subset("bls")
    url="https://api.bls.gov/publicAPI/v2/timeseries/data/"
    for start,end in ((TODAY.year-10,TODAY.year-1),(TODAY.year,TODAY.year)):
        res=requests.post(url,json=dict(seriesid=list(ids),startyear=str(start),endyear=str(end)),
                          headers=UA,timeout=(6,35))
        res.raise_for_status()
        reply=res.json()
        if reply["status"]!="REQUEST_SUCCEEDED":
            raise ValueError(str(reply.get("message","BLS API unavailable")))
        for s in reply["Results"]["series"]:
            for r in s["data"]:
                if re.fullmatch("M(0[1-9]|1[012])",r["period"]):
                    yield observation(ids[s["seriesID"]],month_end(int(r["year"]),int(r["period"][1:])),r["value"],url=url+s["seriesID"])


def solar():
    url=PROVIDERS["pv"]["url"]
    source=get(url).text
    keys=subset("pv")
    for match in re.finditer(r'\{"title":"[^"]+","points":',source):
        series=json.JSONDecoder().raw_decode(source[match.start():])[0]
        key=keys.get(series["title"])
        if key:
            for day,high,low,average in series["points"]:
                yield observation(key,day,average,high=high,low=low,url=url)


def dram():
    url=PROVIDERS["trend"]["url"]
    soup=BeautifulSoup(get(url).content,"html.parser")
    keys=subset("trend")
    for table in soup.select("table"):
        text=table.find_previous(string=re.compile("Last Update"))
        stamp=re.search(r"\d{4}-\d\d-\d\d",text or "")
        for row in table.select("tr"):
            cells=[c.get_text(" ",strip=True) for c in row.select("td")]
            if cells and cells[0] in keys and stamp:
                key=keys[cells[0]]
                yield observation(key,stamp[0],cells[3 if key=="dramcontract" else 5].replace(",",""),url=url)


def shanghai(which):
    url="https://en.sse.net.cn/currentIndex?indexName="+which
    data=get(url).json()["data"]
    for r in data["lineDataList"]:
        name=r["properties"]["lineName_EN"]
        key={"SCFI_T":"scfi","SCSFI_EU":"settledeu","SCSFI_USWC":"settledus"}.get(r["dataItemTypeName"])
        if which=="scfi":
            if name.startswith("Europe 20ft"): key="sceurope"
            if name.startswith("USWC 40ft"): key="scwest"
        if key:
            for d,v in (("currentDate","currentContent"),("lastDate","lastContent")):
                yield observation(key,data[d],r[v],url=url)


def commodity_future(key,months,exchange,multiplier):
    count=0
    zone=ZoneInfo("America/New_York")
    for i in range(12):
        d=month_shift(TODAY,i)
        if d.month not in months:
            continue
        symbol=key.upper()+MONTHS[d.month-1]+str(d.year)[2:]+"."+exchange
        url="https://query1.finance.yahoo.com/v8/finance/chart/"+symbol
        response=requests.get(url,params={"range":"1y","interval":"1d"},timeout=(6,14),headers={"User-Agent":"Mozilla/5.0"})
        if response.status_code in (400,404):
            continue
        response.raise_for_status()
        chart=response.json()["chart"]["result"][0]
        meta=chart["meta"]
        if meta["symbol"]!=symbol or meta["instrumentType"]!="FUTURE":
            continue
        details={}
        quote_url="https://finance.yahoo.com/quote/"+symbol+"/"
        try:
            page=requests.get(quote_url,headers={"User-Agent":"Mozilla/5.0"},timeout=(5,10))
            page.raise_for_status()
            expiries=set(re.findall(r'"expireDate":\{"raw":\d+,"fmt":"(\d{4}-\d{2}-\d{2})"',page.text.replace('\\"','"')))
            if len(expiries)==1:
                details=dict(expiry=expiries.pop(),expiry_source=quote_url)
        except requests.RequestException:
            pass
        for ts,close in zip(chart.get("timestamp",[]),chart["indicators"]["quote"][0].get("close",[])):
            day=datetime.fromtimestamp(ts,zone).date()
            if day>=datetime.now(zone).date():
                continue
            yield observation(key,day.isoformat(),close,contract=symbol,delivery=d.strftime("%Y-%m"),
                              currency="USD",multiplier=multiplier,quote_unit=CATALOG[key]["unit"],basis="Yahoo 거래일 종가",url=url,**details)
        count+=1
        if count>=3:
            break


def implied_vol(forward,strike,premium,years,right,rate):
    # European options on futures, discounted Black-76; percentage per annum.
    sign=1 if right=="call" else -1
    discount=math.exp(-rate*years)
    if min(forward,strike,years,premium)<=0 or not discount*max(sign*(forward-strike),0)<premium<discount*(forward if sign==1 else strike):
        return None
    normal=NormalDist()
    def black(vol):
        scale=vol*math.sqrt(years)
        d1=math.log(forward/strike)/scale+scale/2
        return discount*sign*(forward*normal.cdf(sign*d1)-strike*normal.cdf(sign*(d1-scale)))
    low,high=.00001,12
    if black(high)<premium:
        return None
    for _ in range(45):
        mid=(low+high)/2
        if black(mid)<premium: low=mid
        else: high=mid
    return round((low+high)*50,4)


def cboe_settlements(day=None):
    url=CFE+"values/current/oof/UX/"
    options=get(url,params={"dt":day} if day else {}).json()
    day=options["selectedDate"]
    fut_url=CFE+"csv?dt="+day
    futures=sorted((r for r in csv.DictReader(io.StringIO(get(fut_url).content.decode("utf-8-sig")))
                    if r["Product"]=="VX" and re.fullmatch(r"VX/[A-Z]\d+",r["Symbol"])),key=lambda r:r["Expiration Date"])
    for r in futures:
        yield observation("vx",day,r["Price"],contract=r["Symbol"],expiry=r["Expiration Date"],currency="USD",
                          multiplier=1000,basis="CFE 공식 결제",url=fut_url)
    legs=defaultdict(dict)
    for r in (options.get("data") or {}).get("settlementValues",[]):
        exp=r["expire_date"]
        match=re.search(r"\s([CP])(\d+)$",r["symbol_name"])
        if exp>day and match and isinstance(r["price"],(float,int)):
            legs[(exp,int(match[2])/100)][match[1]]=r
    for exp in sorted({k[0] for k in legs}):
        future=next((r for r in futures if r["Expiration Date"]>exp),None)
        if not future: continue
        forward=float(future["Price"])
        strikes=[strike for (e,strike),pair in legs.items() if e==exp and len(pair)==2]
        if not strikes: continue
        strike=min(strikes,key=lambda k:(abs(k-forward),k))
        for side,r in legs[(exp,strike)].items():
            right={"C":"call","P":"put"}[side]
            years=(date.fromisoformat(exp)-date.fromisoformat(day)).days/365
            iv=implied_vol(forward,strike,r["price"],years,right,0.0)
            yield observation("vxopt",day,r["price"],contract=r["symbol_name"],expiry=exp,strike=strike,right=right,currency="USD",
                              multiplier=1000,underlying=future["Symbol"],underlying_price=forward,iv=iv,iv_basis="Black-76 · 연율 % · 금리 0% 가정",
                              basis="CFE 공식 결제 · 만기별 최근접 ATM",url=url+"?dt="+day)


def import_file(path):
    with Path(path).open(encoding="utf-8-sig",newline="") as f:
        for n,r in enumerate(csv.DictReader(f),2):
            key=r.get("id")
            extra={k:v for k,v in r.items() if k not in {"id","date","value"} and v}
            if not re.match(r"^https?://[^/]+",extra.get("url","")):
                raise ValueError(f"CSV {n}: source url required")
            if key in CATALOG and CATALOG[key]["provider"] in {"cme","cfe","cfeopt","yahoo"}:
                required={"contract","currency","multiplier"}
                if not (extra.get("expiry") or extra.get("delivery")): raise ValueError(f"CSV {n}: missing delivery or expiry")
                if CATALOG[key]["provider"] in {"cme","cfeopt"}: required|={"right","strike","expiry","underlying"}
                if required-extra.keys(): raise ValueError(f"CSV {n}: missing {required-extra.keys()}")
                if "expiry" in extra: date.fromisoformat(extra["expiry"])
                if "right" in extra and extra["right"] not in {"call","put"}: raise ValueError(f"CSV {n}: invalid option right")
                for k in ("strike","iv","multiplier","underlying_price"):
                    if k in extra:
                        extra[k]=float(extra[k])
                        if extra[k]<0 or not math.isfinite(extra[k]) or k=="multiplier" and not extra[k]:
                            raise ValueError(f"CSV {n}: invalid {k}")
            row=observation(key,r.get("date"),r.get("value"),**extra)
            if row is None: raise ValueError(f"CSV {n}: invalid series, value or date")
            yield row


def recent_options(data):
    saved={r["date"] for r in read_rows(data,"vxopt")}
    yield from cboe_settlements()
    for age in range(1,36):
        day=TODAY-timedelta(days=age)
        if day.weekday()<5 and day.isoformat() not in saved:
            try:
                yield from cboe_settlements(day.isoformat())
            except (requests.RequestException,KeyError,ValueError):
                continue


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    parser.add_argument("--import-csv")
    args=parser.parse_args()
    if args.import_csv:
        write_series(args.data,list(import_file(args.import_csv)))
        return
    from exchange_rates import refresh as refresh_fx, refresh_ars
    for bank,refresh in (("ECB",refresh_fx),("BCRA",refresh_ars)):
        try:refresh(args.data)
        except (requests.RequestException,OSError,ValueError) as exc:print(bank,"FX",str(exc)[:160],file=sys.stderr,flush=True)
    jobs={"FRED-MD":fed,"World Bank":commodities,"BLS":bls,"FHFA":real_estate,"Freddie Mac":mortgage,
          "InfoLink":solar,"TrendForce":dram,"SCFI":lambda:shanghai("scfi"),"SCFIS":lambda:shanghai("scfis"),
          "CFE":lambda:recent_options(args.data),"FDIC":lambda:fdic(get,month_end),
          "USDA":lambda:crop_balance(get,month_shift,month_end),
          "Official reference tables":lambda:import_file(ROOT/"data"/"indicator_reference.csv"),"Baltic / NAND":specialist}
    contracts={"cl":(range(1,13),"NYM",1000),"ng":(range(1,13),"NYM",10000),"hg":((3,5,7,9,12),"CMX",25000),
               "zc":((3,5,7,9,12),"CBT",5000),"zw":((3,5,7,9,12),"CBT",5000),"zs":((1,3,5,7,8,9,11),"CBT",5000)}
    for key,spec in contracts.items():
        jobs[key]=lambda key=key,spec=spec:commodity_future(key,*spec)
    def collect(fn):
        return [r for r in fn() if r is not None]
    with ThreadPoolExecutor(max_workers=4) as pool:
        pending={pool.submit(collect,fn):key for key,fn in jobs.items()}
        for job in as_completed(pending):
            try:
                rows=job.result()
                write_series(args.data,rows)
                print(pending[job],len(rows),flush=True)
            except Exception as exc:
                print(pending[job],type(exc).__name__,str(exc)[:200],file=sys.stderr,flush=True)


if __name__=="__main__":
    main()
