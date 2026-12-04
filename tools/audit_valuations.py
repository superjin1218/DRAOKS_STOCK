"""Cross-check cached stock valuations against SEC filings and original Yahoo daily bars."""
import argparse
import gzip
import json
import math
import sys
import time
import zipfile
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import market_data as market


def previous(day):
    return (date.fromisoformat(day)-timedelta(days=1)).isoformat()


def days(start,end):
    return (date.fromisoformat(end)-date.fromisoformat(start)).days+1


def observations(payload, currency):
    raw=defaultdict(dict)
    covers=defaultdict(list)
    for r in payload.get("facts",{}).get("dei",{}).get("EntityCommonStockSharesOutstanding",{}).get("units",{}).get("shares",()):
        if r["val"]>0:covers[r["accn"]].append((r["end"],r["val"]))
    tags=(
        ("us-gaap","NetIncomeLossAvailableToCommonStockholdersBasic",currency,"common"),
        ("us-gaap","EarningsPerShareBasic",currency+"/shares","eps"),
        ("us-gaap","EarningsPerShareBasicAndDiluted",currency+"/shares","eps"),
        ("us-gaap","WeightedAverageNumberOfSharesOutstandingBasic","shares","shares"),
        ("ifrs-full","BasicEarningsLossPerShare",currency+"/shares","eps"),
        ("ifrs-full","WeightedAverageNumberOfOrdinarySharesOutstandingBasic","shares","shares"),
    )
    for ns,tag,unit,key in tags:
        facts=payload.get("facts",{}).get(ns,{}).get(tag,{}).get("units",{}).get(unit,[])
        for r in facts:
            if r.get("start") and r["end"]<=r["filed"] and r["form"].split("/")[0] in {"10-K","10-Q","20-F","40-F","6-K","8-K"}:
                period=raw[r["start"],r["end"],r["filed"],r["accn"]]
                period.setdefault(key,set()).add(r["val"])
    periods=defaultdict(list)
    for (start,end,filed,acc),values in raw.items():
        amount=None
        if len(values.get("common",()))==1:
            amount=next(iter(values["common"]))
            margin=reporting_unit(amount)/2 if amount else 0
            kind="보통주 귀속 순이익 원표"
        elif len(values.get("eps",()))==len(values.get("shares",()))==1:
            eps=next(iter(values["eps"]))
            shares=next(iter(values["shares"]))
            if shares<=0:continue
            amount=eps*shares
            # EPS and weighted-average shares are rounded in SEC statements.
            margin=shares*(.5 if currency in {"JPY","KRW"} else .005)
            margin+=abs(eps)*reporting_unit(shares)/2
            kind="기본 EPS × 동 공시 가중평균주식수"
            counts=[v for d,v in covers[acc] if abs(days(end,d)-1)<=150]
            if counts and all(not 0.02<=shares/v<=50 for v in counts):
                kind="EPS 가중평균주식수와 같은 공시 표지 단위 재확인"
        if amount is not None:
            url=f"https://www.sec.gov/Archives/edgar/data/{int(payload['cik'])}/{acc.replace('-','')}/{acc}-index.htm"
            periods[start,end].append((filed,amount,margin,kind,url))
    return periods


def reporting_unit(value):
    digits=str(abs(int(value)))
    return min(10**(len(digits)-len(digits.rstrip("0"))),1_000_000)


def independent_income(periods,end,start,price_date):
    if not end or not start:return None
    known={}
    for interval,versions in periods.items():
        if interval[1]>end:continue
        available=[item for item in versions if item[0]<price_date]
        if available:
            known[interval]=max(available,key=lambda item:(item[3]=="보통주 귀속 순이익 원표",item[0]))
    if (start,end) in known:
        return [(1,known[start,end])]
    result=[]
    cursor=end
    for _ in range(4):
        direct=[(s,r) for (s,e),r in known.items() if e==cursor and s>=start and 65<=days(s,e)<=119]
        if len(direct)==1:
            s,r=direct[0]
            result.append((1,r))
            cursor=previous(s)
            continue
        # When Q4 is absent the prior nine-month observation must start at the same fiscal-year boundary.
        residuals=[(p,annual,interim) for (s,e),annual in known.items() if e==cursor and 364<=days(s,e)<=371
                   for (s0,p),interim in known.items() if s0==s and previous(start)<=p<cursor and 65<=days(p,cursor)-1<=119]
        if len(residuals)!=1:return None
        cursor,annual,interim=residuals[0]
        result.extend([(1,annual),(-1,interim)])
    return result if previous(start)==cursor else None


def source_file(path):
    return json.loads(gzip.decompress(path.read_bytes())) if path.is_file() else {}


@lru_cache(maxsize=1)
def sec_archive(path):
    return zipfile.ZipFile(path)


def raw_companyfacts(cache,cik):
    raw=source_file(cache/"sec"/(cik+".json.gz"))
    if raw and str(raw.get("cik","")).lstrip("0")==str(cik).lstrip("0"):return raw
    if not cik:return {}
    path=cache.parent/"us-equities"/"companyfacts.zip"
    if path.is_file():
        from sec_bulk import archive_member, IssuerIdentityError
        try:return archive_member(sec_archive(path),cik) or {}
        except IssuerIdentityError:return {}
    return {}


def cover_counts(payload):
    counts=defaultdict(list)
    cover=payload.get("facts",{}).get("dei",{}).get("EntityCommonStockSharesOutstanding",{})
    for r in cover.get("units",{}).get("shares",[]):
        if not r.get("start") and r["end"]<=r["filed"]:
            counts[r["end"]].append((r["filed"],r["val"]))
    return counts


def check(ticker,row,periods,quote,reference,counts,units,*,filing_cutoff=None):
    day=row.get("price_date") or ""
    disclosure_boundary=(date.fromisoformat(filing_cutoff)+timedelta(days=1)).isoformat() if filing_cutoff else day
    price=row.get("quarter_close")
    observed=quote.get("bars",{}).get(day)
    price_status="대조 자료 없음"
    if price is not None and observed is not None:
        price_status="일치" if math.isclose(price,observed,rel_tol=.00001,abs_tol=.000001) else "가격 차이"
        if price_status=="가격 차이" and quote.get('source')=='Yahoo Spark' and observed>0:
            precision=10**(math.floor(math.log10(observed))-4)
            if abs(price-observed)<=precision*.501:price_status="야후 표시 반올림 일치"
    cap=row.get("market_cap")
    public=reference.get("value") if reference.get("ticker")==ticker and reference.get("date")==day and reference.get("currency")=="USD" and price and math.isclose(reference.get("price") or 0,price,rel_tol=.0001) else None
    raw_cap=None
    measured=row.get("shares_date","")
    declarations=sorted((d,v) for d,v in counts.get(measured,[]) if d<disclosure_boundary)
    if cap and observed and declarations and units and "splits" in quote:
        first_day=declarations[0][0]
        original={v for d,v in declarations if d==first_day}
        if len(original)==1:
            split=math.prod(r for d,r in quote["splits"].items() if d>measured)
            raw_cap=observed*original.pop()*split/units
    reported=row.get("per_denominator")
    end=row.get("per_fundamentals_date") or row.get("fundamentals_date","")
    proofs=independent_income(periods,end,row.get("per_start",""),disclosure_boundary) if reported is not None and day else None
    amount=margin=None
    status="독립 대조 자료 없음"
    if proofs and any("단위 재확인" in p[3] for _,p in proofs):
        status="SEC 태그 단위 재확인"
    elif proofs:
        amount=sum(sign*p[1] for sign,p in proofs)
        margin=sum(p[2] for _,p in proofs)
        status="공시액 일치" if abs(amount-reported)<.01 else "공시·반올림 범위 일치" if abs(amount-reported)<=margin+.01 else "공시 기간·금액 차이"
    fx=row.get("fx_rate") or 1
    multiple=row.get("per")
    if multiple is not None and (not reported or not cap or not math.isclose(multiple*reported*fx,cap,rel_tol=1e-11)):
        raise ValueError(f"{ticker} {day}: PER 산술 불일치")
    if row.get("per_fundamentals_filed") and not end<=row["per_fundamentals_filed"]<disclosure_boundary:
        raise ValueError(f"{ticker} {day}: 미공개 실적 사용")
    return {"티커":ticker,"결산일":row.get("date",""),"종가일":day,"종가_USD":price,"Yahoo_종가":observed,"종가_대조":price_status,
            "시가총액_USD":cap,"SEC표지와_Yahoo분할종가_재산출_USD":raw_cap,
            "SEC표지_시총대조":"일치" if raw_cap and math.isclose(raw_cap,cap,rel_tol=.00001) else "주식수·주종·분할 차이" if raw_cap else "독립 표지 대조 없음",
            "Yahoo_동일일_시총_USD":public,"시총차이_pct":100*(cap/public-1) if cap and public else None,
            "후행_PER":multiple,"PER_상태":"산출" if multiple is not None else row.get("per_status") or "자료 없음",
            "실적_시작":row.get("per_start",""),"실적_종료":end,"분모_공시일":row.get("per_fundamentals_filed",""),
            "보고통화":row.get("currency",""),"보통주_순이익":reported,"SEC_독립대조액":amount,"EPS_반올림_허용액":margin,
            "분모_대조":status,"SEC_대조방법":" / ".join(dict.fromkeys(p[3] for _,p in proofs or [])),
            "대시보드_분모원문":row.get("per_fundamentals_source",""),"SEC_대조원문":" | ".join(dict.fromkeys(p[4] for _,p in proofs or [])),
            "주식수_일자":row.get("shares_date",""),"주식수_근거":row.get("shares_source",""),"시총_산정기준":row.get("valuation_status",""),
            "Yahoo_시총근거":reference.get("source","") if public else ""}


def audit_stock(job):
    data,cache,ticker,cik=job
    company=market.load_company(ticker,cik,data)
    payload=raw_companyfacts(cache,cik)
    quote=source_file(cache/"yahoo"/(ticker+".json.gz"))
    ref=market._read_json(data/"prices"/(ticker+"-capitalization.json"))
    counts=cover_counts(payload)
    meta=company["metadata"]
    basis=meta.get("valuation_basis") or {}
    units_per_quote=0 if (meta.get("class_map") or meta.get("multiple_listed_classes") or basis.get("scope")=="per_share") else float(basis.get("ordinary_shares_per_quote") or 1)
    current=company["current_valuation"]
    if not current:
        prices=market.load_prices(ticker,data)
        last=market.last_valuation_day(prices)
        current={"price_date":last,"quarter_close":next((r["close"] for r in prices["history"] if r["date"]==last),None)}
    units={row.get("currency") for row in [current,*company["fundamentals"]] if row.get("currency")}
    raw={unit:observations(payload,unit) for unit in units}
    def verify(r):
        return check(ticker,r,raw.get(r.get("currency"),{}),quote,ref,counts,units_per_quote,filing_cutoff=r.get("filing_cutoff"))
    return verify(current),[verify(q) for q in company["fundamentals"]]


def fetch_sources(cache,companies):
    for folder in ("sec","yahoo"):
        (cache/folder).mkdir(parents=True,exist_ok=True)
    def fresh(path):
        return path.exists() and date.fromtimestamp(path.stat().st_mtime)==date.today()
    def download(cik):
        dest=cache/"sec"/(cik+".json.gz")
        if fresh(dest):return
        raw=market._get(f"{market.SEC}/api/xbrl/companyfacts/CIK{int(cik):010d}.json")
        if market._cik(json.loads(raw)["cik"])!=cik:raise ValueError(f"Unexpected CIK {cik}")
        market._atomic(dest,gzip.compress(raw,compresslevel=1))
    with ThreadPoolExecutor(2) as pool:
        for cik,future in [(c,pool.submit(download,c)) for c in sorted(set(companies.values())-{""})]:
            try:future.result()
            except market.requests.RequestException as exc:print("SEC",cik,str(exc)[:110],flush=True)
    for ticker in companies:
        dest=cache/"yahoo"/(ticker+".json.gz")
        if fresh(dest):continue
        try:
            bars,meta=market._yahoo_chart(ticker,{"range":"10y"})
        except (ValueError,market.requests.RequestException) as exc:
            print("Yahoo",ticker,str(exc)[:110],flush=True)
            if getattr(getattr(exc,"response",None),"status_code",0) in {403,429}:break
            continue
        observation={"bars":{r["date"]:r["close"] for r in bars},"splits":meta["splits"],"partial_session":meta.get("partial_session")}
        market._atomic(dest,gzip.compress(json.dumps(observation,separators=(",",":")).encode(),compresslevel=1))


def fetch_batch_closes(cache,companies):
    folder=cache/"yahoo"
    folder.mkdir(parents=True,exist_ok=True)
    pending=[s for s in companies if not (folder/(s+".json.gz")).exists()]
    for start in range(0,len(pending),12):
        symbols={s.replace('.','-'):s for s in pending[start:start+12]}
        response=market.requests.get('https://query1.finance.yahoo.com/v7/finance/spark',
            params={'symbols':','.join(symbols),'range':'10y','interval':'1d','indicators':'close'},
            headers={'User-Agent':'Mozilla/5.0'},timeout=30)
        response.raise_for_status()
        for item in response.json()['spark']['result'] or []:
            for series in item.get('response',[]):
                meta=series['meta'];symbol=meta['symbol']
                if symbol!=item['symbol'] or symbol not in symbols or meta['currency']!='USD':continue
                zone=ZoneInfo(meta['exchangeTimezoneName'])
                prices=series['indicators']['quote'][0]['close']
                if len(prices)!=len(series['timestamp']):continue
                bars={datetime.fromtimestamp(t,zone).date().isoformat():v for t,v in zip(series['timestamp'],prices) if v is not None and v>0}
                if bars:
                    market._atomic(folder/(symbols[symbol]+'.json.gz'),gzip.compress(json.dumps({'bars':bars,'source':'Yahoo Spark'}).encode(),compresslevel=1))
        time.sleep(2)


def build(data,cache,out,companies,publish_review=False):
    baseline=market._read_json(cache/"before.json")
    latest=[]
    quarters=[]
    with ProcessPoolExecutor(3) as pool:
        for row,history in pool.map(audit_stock,[(data,cache,s,cik) for s,cik in companies.items()]):
            before=baseline.get(row["티커"],{})
            if before.get("date")==row["종가일"]:
                row["점검전_PER"]=before.get("per")
                row["점검전_시총_USD"]=before.get("cap")
            latest.append(row)
            quarters.extend(history)
    out.mkdir(parents=True,exist_ok=True)
    for name,results in (("priced.csv",latest),("quarters.csv",quarters)):
        market._write_csv(out/name,list(dict.fromkeys(k for r in results for k in r)),results)
    if publish_review:
        write_reviews(data/"per_review_flags.csv",companies,latest,quarters)
    return len(latest),len(quarters)


def write_reviews(path,companies,latest,quarters):
    rows=[r for r in market._csv(path) if r['ticker'] not in companies]
    for r in [*quarters,*latest]:
        if r['분모_대조']!='공시 기간·금액 차이':continue
        rows.append(dict(ticker=r['티커'],cik=companies[r['티커']],day=r['종가일'],start=r['실적_시작'],end=r['실적_종료'],
                         filed=r['분모_공시일'],current=int(not r['결산일']),currency=r['보고통화'],income=r['보통주_순이익'],reference=r['SEC_독립대조액'],
                         method=r['SEC_대조방법'],sources=r['SEC_대조원문']))
    market._write_csv(path,'ticker cik day start end filed current currency income reference method sources'.split(),rows)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache",type=Path,default=ROOT/".cache"/"per-audit")
    parser.add_argument("--out",type=Path,default=ROOT/"output"/"per-audit")
    parser.add_argument("--roster",type=Path,help="One cached ticker per line")
    parser.add_argument("--refresh-sources",action="store_true")
    parser.add_argument("--fetch-closes",action="store_true",help="Fetch independent daily closes in batches for additional cached tickers")
    parser.add_argument("--publish-review",action="store_true",help="Publish discrepancies for these tickers alongside their dashboard values")
    args=parser.parse_args()
    universe={r["ticker"]:r["cik"] for r in market._csv(market.BASE/"universe.csv")}
    symbols=args.roster.read_text(encoding="utf-8-sig").splitlines() if args.roster else sorted(p.stem for p in (market.BASE/"prices").glob("*.csv"))
    companies={s:universe.get(s,"") for s in symbols if s and (market.BASE/"prices"/(s+".csv")).is_file()}
    if args.refresh_sources:fetch_sources(args.cache,companies)
    if args.fetch_closes:fetch_batch_closes(args.cache,companies)
    print(build(market.BASE,args.cache,args.out,companies,args.publish_review),flush=True)
