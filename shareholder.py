"""Quarterly shareholder distributions with dated SEC cash flows and Yahoo ex-dividends."""
import csv
import io
import json
import math
import re
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path


TAGS = {
    "cash_div_common":"PaymentsOfDividendsCommonStock",
    "cash_div_all":"PaymentsOfDividends DividendsPaid",
    "cash_div_preferred":"PaymentsOfDividendsPreferredStockAndPreferenceStock",
    "cash_div_noncontrolling":"PaymentsOfDividendsMinorityInterest",
    "cash_div_declared_common":"DividendsCommonStockCash",
    "cash_buybacks":"PaymentsForRepurchaseOfCommonStock",
    "cash_issuance":"ProceedsFromIssuanceOfCommonStock",
    "cash_employee_plans":"ProceedsFromIssuanceOfSharesUnderIncentiveAndShareBasedCompensationPlansIncludingStockOptions ProceedsFromStockPlans",
    "stock_issued_value":"StockIssuedDuringPeriodValueNewIssues",
    "cash_income":"NetIncomeLossAvailableToCommonStockholdersBasic",
    "cash_income_parent":"NetIncomeLoss ProfitLossAttributableToOwnersOfParent",
    "cash_income_preferred":"PreferredStockDividendsAndOtherAdjustments",
}
BALANCES={
    "dividend_payable":"DividendsPayableCurrentAndNoncurrent DividendsPayableCurrent",
    "preferred_issued":"PreferredStockSharesOutstanding PreferredStockSharesIssued",
    "preferred_carry":"PreferredStockValueOutstanding PreferredStockValue",
    "parent_equity":"StockholdersEquity",
    "common_paidin":"CommonStocksIncludingAdditionalPaidInCapital CommonStockIncludingAdditionalPaidInCapital",
    "common_nominal":"CommonStockValue",
    "common_apic":"AdditionalPaidInCapitalCommonStock",
    "retained":"RetainedEarningsAccumulatedDeficit",
    "aoci":"AccumulatedOtherComprehensiveIncomeLossNetOfTax",
    "treasury":"TreasuryStockCommonValue",
}
FIELDS = "metric start end filed value currency source priority".split()
CASH_KEYS = {"dividends_paid","company_dividends_paid","repurchases","equity_issuance","gross_payout","net_payout"}
SAFETY_LAG = 180
FISCAL_FIELDS="end fiscal_year filed source".split()
POLICY_FIELDS=("filed","source")
_policy_lock=threading.Lock()
_NO_DIVIDENDS=re.compile(r"\b(?:we|the company) (?:have|has) (?:never|not) "
    r"(?:declared (?:or|and) paid|paid)(?: any| a)? (?:cash )?dividends? on (?:our|its|the) "
    r"(?:common|ordinary|capital) (?:stock|shares)\b",re.I)


def record_policy(cik,data_dir,paragraphs,filing_date,source):
    """Require a first-person historical assertion covering common shares, not a future intention."""
    from market_data import _csv,_write_csv
    if not str(cik).isdigit() or not source.startswith("https://www.sec.gov/Archives/"):return False
    for p in paragraphs:
        text=" ".join(p.split()) if isinstance(p,str) else ""
        hit=_NO_DIVIDENDS.search(text)
        if not hit:continue
        tail=re.split(r"[.,;]",text[hit.end():],1)[0]
        if re.search(r"\b(?:during|except|other than|for|in|between|after|following|prior to|since (?!inception))\b",tail,re.I):continue
        dest=Path(data_dir)/str(int(cik))/"common_dividend_policy.csv"
        with _policy_lock:
            existing=_csv(dest)
            if not any(x["source"]==source for x in existing):
                _write_csv(dest,POLICY_FIELDS,[*existing,dict(filed=filing_date,source=source)])
        return True
    return False


def fiscal_label(start,end,filed,form,fp,fy):
    if not start or form not in ("10-K","20-F","40-F") or fp!="FY" or not str(fy).isdigit():
        return None
    period=date.fromisoformat(end)
    if (350<=(period-date.fromisoformat(start)).days+1<=380 and
            0<=(date.fromisoformat(filed)-period).days<=180 and abs(int(fy)-period.year)<=1):
        return int(fy)


def collect(payload,cik,folder):
    from market_data import _write_csv
    from shareholder_eps import allocation_facts, FLAG_FIELDS, restrict_inferred, retry_after_facts
    rows = {};labels={}
    ns=payload.get("facts",{})
    earliest=(date.today()-timedelta(days=4550)).isoformat()
    for metric, tags in (TAGS|BALANCES).items():
        for priority,tag in enumerate(tags.split()):
            item=next((v[tag] for v in ns.values() if tag in v),{})
            for unit,observations in item.get("units",{}).items():
                if (len(unit)!=3 or not unit.isupper()) and not (unit=="shares" and metric=="preferred_issued"):
                    continue
                for r in observations:
                    if bool(r.get("start"))!=(metric in TAGS) or r["end"]<earliest or r["end"]>r["filed"] or r.get("form","").split("/")[0] not in {"10-K","10-Q","20-F","40-F","6-K","8-K"}:
                        continue
                    k=(metric,r.get("start",""),r["end"],r["filed"],unit)
                    if k in rows and rows[k]["priority"]<=priority:
                        continue
                    acc=r["accn"]
                    url=f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-','')}/{acc}-index.htm"
                    fy=fiscal_label(k[1],k[2],k[3],r.get("form"),r.get("fp"),r.get("fy"))
                    if fy and (k[2] not in labels or k[3]<labels[k[2]]["filed"]):
                        labels[k[2]]=dict(end=k[2],fiscal_year=fy,filed=k[3],source=url)
                    rows[k]=dict(metric=metric,start=k[1],end=k[2],filed=k[3],currency=unit,
                                 value=r["val"],source=url,priority=priority)
    flags=allocation_facts(payload,cik)
    normalized=restrict_inferred(reconcile(list(rows.values()),str(int(cik))),flags)
    if flags or (Path(folder)/"shareholder_allocations.csv").is_file():
        _write_csv(Path(folder)/"shareholder_allocations.csv",FLAG_FIELDS,flags)
    _write_csv(Path(folder)/"shareholder_facts.csv",FIELDS,normalized)
    retry_after_facts(cik,folder,normalized)
    if labels:_write_csv(Path(folder)/"fiscal_years.csv",FISCAL_FIELDS,labels.values())
    return normalized


def reconcile(rows,cik):
    """Derive common income and cash dividends only with filing-date balance/flow evidence."""
    balances=defaultdict(dict);durations=defaultdict(dict);payable=defaultdict(list)
    for r in rows:
        v=float(r["value"]);m=r["metric"]
        if m in BALANCES:
            balances[r["end"],r["filed"],r["source"]][m]=v
            if m=="dividend_payable":payable[r["end"],r["currency"]].append((r["filed"],v))
        else:durations[r["start"],r["end"],r["filed"],r["source"],r["currency"]][m]=r
    out=[r for r in rows if r["metric"] not in BALANCES]
    for (s,e,f,source,unit),metrics in durations.items():
        def val(name):
            return float(metrics[name]["value"]) if name in metrics else None
        bal=balances[e,f,source]
        no_pref=bal.get("preferred_issued")==0 or bal.get("preferred_carry")==0
        if "parent_equity" in bal and "retained" in bal:
            candidates=[bal["common_paidin"]] if "common_paidin" in bal else []
            if "common_nominal" in bal:candidates.append(bal["common_nominal"]+bal.get("common_apic",0))
            no_pref=no_pref or any(v+bal["retained"]+bal.get("aoci",0)-bal.get("treasury",0)==bal["parent_equity"] for v in candidates)
        if "cash_income" not in metrics and "cash_income_parent" in metrics:
            correction=val("cash_income_preferred")
            if correction is not None or no_pref:
                out.append(dict(metrics["cash_income_parent"],metric="cash_income",priority=5,
                                value=val("cash_income_parent")-(correction or 0)))
        plans=val("cash_employee_plans")
        if "cash_issuance" not in metrics and no_pref and plans is not None and plans==val("stock_issued_value"):
            out.append(dict(metrics["cash_employee_plans"],metric="cash_issuance",priority=5))
        total,declared=val("cash_div_all"),val("cash_div_declared_common")
        if "cash_div_common" in metrics or total is None or cik=="320193":continue
        if total==0:
            out.append(dict(metrics["cash_div_all"],metric="cash_div_common",priority=5))
            continue
        if declared is None:continue
        prev=(date.fromisoformat(s)-timedelta(days=1)).isoformat()
        old=max(((d,v) for d,v in payable[prev,unit] if d<=f),default=(None,None))[1]
        new=max(((d,v) for d,v in payable[e,unit] if d<=f),default=(None,None))[1]
        if total==declared or (old is not None and new is not None and declared+old-new==total):
            out.append(dict(metrics["cash_div_all"],metric="cash_div_common",priority=5))
    return out


@lru_cache(maxsize=16)
def _stored(zip_path,mtime,cik):
    from financial_snapshot import reference_archive
    with reference_archive(zip_path) as archive:
        member=f"{cik}/facts.csv"
        if member not in archive.NameToInfo:
            return []
        with archive.open(member) as f:
            return list(csv.DictReader(io.TextIOWrapper(f,encoding="utf-8-sig")))


def filed_rows(cik, data_dir):
    from market_data import _csv
    from shareholder_eps import restrict_inferred,restrict_predecessor
    if not cik or not str(cik).isdigit():
        return []
    base=Path(data_dir); key=str(int(cik)); p=base/"shareholder_10y.zip"
    bundled=_stored(str(p),p.stat().st_mtime_ns,key) if p.is_file() else []
    eps=base/"shareholder_eps.zip"
    reported=_stored(str(eps),eps.stat().st_mtime_ns,key) if eps.is_file() else []
    alloc=base/"shareholder_allocations.zip"
    flags=_stored(str(alloc),alloc.stat().st_mtime_ns,key) if alloc.is_file() else []
    flags=flags+_csv(base/key/"shareholder_allocations.csv")
    current=(_csv(base/key/"shareholder_facts.csv")+reported+
             _csv(base/key/"shareholder_eps.csv")+_csv(base/key/"shareholder_supplement.csv"))
    if not current:
        return restrict_predecessor(restrict_inferred(bundled,flags),cik,base)
    merged={(r["metric"],r["start"],r["end"],r["filed"],r["currency"]):r for r in bundled}
    for r in current:
        key=(r["metric"],r["start"],r["end"],r["filed"],r["currency"])
        old=merged.get(key)
        if r["metric"]=="cash_income" and old and int(r["priority"])>int(old["priority"]):
            continue
        merged[key]=r
    return restrict_predecessor(restrict_inferred(merged.values(),flags),cik,base)


def _cash_values(get):
    common, total, preferred, outside, declared = (get(k) for k in (
        "cash_div_common","cash_div_all","cash_div_preferred","cash_div_noncontrolling","cash_div_declared_common"))
    basis=""
    if common is None and total is not None:
        if total==0:
            common=0.
        elif preferred is not None and outside is not None and total>=preferred+outside:
            common=total-preferred-outside
            basis="전체 지급액에서 우선주·비지배지분 현금배당 차감"
    buybacks, issuance = get("cash_buybacks"), get("cash_issuance")
    gross=common+buybacks if common is not None and buybacks is not None else None
    net=gross-issuance if gross is not None and issuance is not None else None
    return dict(dividends_paid=common,company_dividends_paid=total,employee_plan_proceeds=get("cash_employee_plans"),
                repurchases=buybacks,equity_issuance=issuance,gross_payout=gross,net_payout=net,
                dividend_basis=basis)


def _year_before(d):
    try:
        return d.replace(year=d.year-1)
    except ValueError:
        return d.replace(year=d.year-1,day=28)


def store_events(ticker, data_dir, body, since, through):
    """Use a full chart request's event collection, never monthly bar timestamps as ex-dates."""
    from market_data import _ticker,_write_json
    ticker=_ticker(ticker); chart=body.get("chart",{}); items=chart.get("result") or []
    if chart.get("error") or not items: raise ValueError("Yahoo 배당 이력 조회 실패")
    data=items[0]; meta=data["meta"]; timestamps=data.get("timestamp") or []
    if not timestamps or meta["symbol"]!=ticker.replace(".","-") or meta["currency"]!="USD":
        raise ValueError("Yahoo 상장주·통화·조회 기간 미확인")
    def day(t): return (date(1970,1,1)+timedelta(seconds=t)).isoformat()
    start=max(since,day(meta.get("firstTradeDate") or timestamps[0]),day(timestamps[0]))
    last=min(through,day(meta.get("regularMarketTime") or timestamps[-1]))
    if start>last: raise ValueError("Yahoo 배당 조회 기간 불일치")
    events=[]
    for v in (data.get("events",{}).get("dividends") or {}).values():
        ex=day(v["date"]); value=float(v["amount"])
        if start<=ex<=last and math.isfinite(value) and value>=0:
            events.append(dict(date=ex,amount=value,currency=v.get("currency") or meta["currency"],type="unclassified"))
    result=dict(dividend_from=start,dividend_through=last,dividends=sorted(events,key=lambda r:r["date"]),
                checked=date.today().isoformat(),source=f"https://finance.yahoo.com/quote/{ticker}/history/")
    _write_json(Path(data_dir)/"dividends"/(ticker+".json"),result)
    return result


def refresh_events(ticker,data_dir):
    """Precollect split-adjusted Yahoo dividend events without persisting prices."""
    import requests
    from market_data import _ticker,_read_json,yahoo_enabled
    ticker=_ticker(ticker); dest=Path(data_dir)/"dividends"/(ticker+".json")
    cached=_read_json(dest)
    if not yahoo_enabled() or cached.get("checked")==date.today().isoformat():return cached
    since=date.today()-timedelta(days=4027)
    url=f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker.replace('.','-')}"
    r=requests.get(url,params=dict(period1=int(datetime.combine(since,datetime.min.time(),timezone.utc).timestamp()),
        period2=int(time.time())+86400,interval="1mo",events="div,splits"),timeout=(5,18),
        headers={"User-Agent":"DRAKOS/1.0 (personal equity research; Python requests)","Accept":"application/json"})
    r.raise_for_status()
    return store_events(ticker,data_dir,r.json(),since.isoformat(),date.today().isoformat())


def event_data(ticker,data_dir,prices):
    from market_data import _ticker,_read_json
    saved=_read_json(Path(data_dir)/"dividends"/(_ticker(ticker)+".json"))
    sources=sorted([x for x in (saved,prices) if x.get("dividend_from") and x.get("dividend_through")],
                   key=lambda x:(x["dividend_through"],x is prices))
    events={}; first=last=""
    for x in sources:
        start=x["dividend_from"];end=x["dividend_through"]
        # Never label the gap between two independently sampled windows as no dividends.
        if last and start>(date.fromisoformat(last)+timedelta(days=4)).isoformat():
            first=start;events={}
        # Only replace events inside the checked overlapping window.
        events={key:r for key,r in events.items() if not start<=r["date"]<=end}
        for r in x.get("dividends",[]):events[r["date"],r["amount"]]=r
        first=min(first or start,start);last=max(last,end)
    event_source=f"https://finance.yahoo.com/quote/{ticker}/history/"
    classified={"COST":{
        ("2017-05-08",7.0):"https://s201.q4cdn.com/287523651/files/doc_news/2017/04/costco-wholesale-corporation-reports-special-cash-dividend-700.pdf",
        ("2020-12-01",10.0):"https://www.miaxglobal.com/sites/default/files/alert-files/COST_Dividend_47876.pdf",
        ("2023-12-27",15.0):"https://infomemo.theocc.com/infomemos?number=53778",
        ("2026-11-24",30.0):"https://infomemo.theocc.com/infomemos?number=60200"}}
    rows=[]
    for key,r in sorted(events.items()):
        proof=classified.get(ticker,{}).get(key)
        rows.append({**r,"source":event_source,"type":"special" if proof else r.get("type","unclassified"),"classification_source":proof})
    return first,last,rows,event_source


def profile(ticker,cik,data_dir,prices,fundamentals,include_inline=True):
    from market_data import _Facts,_csv
    first,last,events,source=event_data(ticker,data_dir,prices)
    rows=filed_rows(cik,data_dir)
    groups=defaultdict(list)
    for r in rows:
        groups[r["currency"]].append(r)
    today=date.today().isoformat()
    policies=sorted(_csv(Path(data_dir)/str(cik or "").lstrip("0")/"common_dividend_policy.csv"),key=lambda r:r["filed"])
    all_data={c:_Facts(rr,today,c) for c,rr in groups.items()}
    fx_rows=_csv(Path(data_dir)/"eur_usd.csv") if "EUR" in groups else []
    result=[]
    previous=""
    for quarter in fundamentals:
        end=quarter["date"];currency=quarter.get("currency") or "";book=all_data.get(currency)
        native=groups.get(currency,[])
        start=next((r["start"] for r in native if r["end"]==end and 66<=(date.fromisoformat(end)-date.fromisoformat(r["start"])).days+1<=119),"")
        if previous and 65<=(date.fromisoformat(end)-date.fromisoformat(previous)).days<=119:
            start=(date.fromisoformat(previous)+timedelta(days=1)).isoformat()
        previous=end
        def observed(metric):
            return book.flow[metric].get(end,(None,""))[0] if book else None
        line=dict(date=end,currency=currency,**_cash_values(observed))
        dps_status="배당락일 이력 수집 대기"
        def dps(s,e):
            if not first or not last or not s or s<first:
                return None
            # The most recent complete session may precede a fiscal weekend or holiday.
            if e>last and (date.fromisoformat(e)-date.fromisoformat(last)).days>4:
                return None
            eligible=[r for r in events if s<=r["date"]<=e]
            if any(r.get("currency","USD")!="USD" for r in eligible):
                return None
            return sum(float(r["amount"]) for r in eligible)
        line["dps"]=dps(start,end)
        proof=next((r for r in policies if end<=r["filed"]<=today),None)
        if proof and line["dividends_paid"] is None and not line["dps"]:
            line.update(dividends_paid=0,dividend_basis="공시에서 보통주 현금배당 지급 이력 없음을 확인",
                        dividend_source=proof["source"],dividend_filed=proof["filed"],gross_payout=line["repurchases"])
            if line["repurchases"] is not None and line["equity_issuance"] is not None:
                line["net_payout"]=line["repurchases"]-line["equity_issuance"]
        if line["dps"] is not None:
            dps_status="Yahoo 배당락일 · 주식분할 조정 USD/상장주"
        day=quarter.get("price_date") or end
        trailing_start=(_year_before(date.fromisoformat(day))+timedelta(days=1)).isoformat()
        ttm_dps=dps(trailing_start,day)
        close=quarter.get("quarter_close");cap=quarter.get("market_cap")
        line["ttm_dps"]=ttm_dps
        line["dividend_yield"]=100*ttm_dps/close if ttm_dps is not None and close and close>0 and prices.get("price_basis_verified",True) else None
        cutoff=(date.fromisoformat(day)-timedelta(days=1)).isoformat()
        known=_Facts(native,cutoff,currency) if native else None
        latest=max((r["end"] for r in native if r["filed"]<=cutoff and r["end"]<=day and r["metric"] in ("cash_income","cash_income_parent")),default="")
        if latest and (date.fromisoformat(day)-date.fromisoformat(latest)).days>SAFETY_LAG:
            latest=""
        def trailing(metric):
            if not known or not latest:
                return None
            annual=known.annual[metric].get(latest)
            return annual if annual is not None else known.ttm(metric,latest)
        trail=_cash_values(trailing)
        historical_proof=next((r for r in policies if latest and latest<=r["filed"]<=cutoff),None)
        if trail["dividends_paid"] is None and historical_proof:
            ttm_begin=(_year_before(date.fromisoformat(latest))+timedelta(days=1)).isoformat()
            if not dps(ttm_begin,latest):
                trail["dividends_paid"]=0;trail["gross_payout"]=trail["repurchases"]
                if trail["repurchases"] is not None and trail["equity_issuance"] is not None:
                    trail["net_payout"]=trail["repurchases"]-trail["equity_issuance"]
                line["ttm_dividend_source"]=historical_proof["source"]
        income=trailing("cash_income")
        gross=trail["gross_payout"];net=trail["net_payout"]
        line["gross_payout_ratio"]=100*gross/income if gross is not None and income is not None and income>0 else None
        fx=1.0 if currency=="USD" else None;fx_day=None
        if currency=="EUR" and cap and quarter.get("price_date"):
            fx_day=next((r for r in reversed(fx_rows) if r["date"]<=day),None)
            if fx_day and (date.fromisoformat(day)-date.fromisoformat(fx_day["date"])).days<=7:
                fx=float(fx_day["usd_per_eur"])
        line["net_payout_yield"]=100*net*fx/cap if net is not None and fx and cap and cap>0 else None
        line.update(ttm_dividends_paid=trail["dividends_paid"],ttm_repurchases=trail["repurchases"],
                    ttm_equity_issuance=trail["equity_issuance"],market_cap=cap,market_cap_currency="USD",
                    fx_rate=fx,fx_date=fx_day["date"] if fx_day and fx else None,
                    fx_source="https://data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR.SP00.A" if fx_day and fx else None)
        line["ttm_gross_payout"],line["ttm_net_payout"],line["ttm_net_income"]=gross,net,income
        line["price_date"]=quarter.get("price_date","");line["payout_fundamentals_date"]=latest
        proofs={r["source"] for r in native if r["end"]==end and r["metric"]!="cash_income"}
        filings=[r for r in native if r["end"]==end and r["source"] in proofs]
        if filings:
            evidence=max(filings,key=lambda r:r["filed"])
            line["period_filed"],line["source"]=evidence["filed"],evidence["source"]
        else:
            line["period_filed"],line["source"]="",""
        line["ttm_filed"]=max((r["filed"] for r in native if r["end"]==latest and r["filed"]<=cutoff),default="")
        line["ttm_source"]=next((r["source"] for r in native if r["end"]==latest and r["filed"]==line["ttm_filed"]),"")
        reasons={k:"해당 분기 현금흐름 공시 항목 미확인" for k in CASH_KEYS if line[k] is None}
        if line["dividends_paid"] is None and line["company_dividends_paid"] is not None:
            reasons["dividends_paid"]="전체 배당은 공시됐으며 보통주 귀속분 미확인"
            if str(cik)=="320193":
                reasons["dividends_paid"]="Apple 공시 총액은 RSU 배당상당액을 포함하며 보통주 귀속 현금 미분리"
        if line["dps"] is None: reasons["dps"]=dps_status
        if line["dividend_yield"] is None: reasons["dividend_yield"]="배당락일 1년 이력 또는 분기말 종가 미확인"
        if line["net_payout_yield"] is None: reasons["net_payout_yield"]="시점 당시 TTM 보통주 지급·매입·발행 또는 시가총액·환율 미확인"
        if line["gross_payout_ratio"] is None: reasons["gross_payout_ratio"]="TTM 보통주 귀속 순이익 0 이하" if income is not None and income<=0 else "시점 당시 TTM 보통주 지급·매입·귀속 순이익 미확인"
        line["metric_status"]=reasons; line["status"]=line["dividend_basis"] or dps_status
        if include_inline:
            quarter.update({k:line[k] for k in (*CASH_KEYS,"dps","dividend_yield","gross_payout_ratio","net_payout_yield")})
            qearnings=book.flow["cash_income_parent"].get(end) if book else None
            if qearnings is None and str(cik)=="937966":
                # Its original quarterly US GAAP exhibits report the single ordinary-share issuer's income.
                qearnings=book.flow["cash_income"].get(end) if book else None
            quarter["net_income"],quarter["net_income_source"]=qearnings or (None,"")
            quarter["net_income_status"]="" if qearnings else "해당 분기 지배기업 귀속 순이익 공시 미확인"
        result.append(line)
    return dict(quarterly=result,latest=result[-1] if result else None,events=events,
                event_source=source,coverage_from=first,coverage_through=last,status="SEC 현금흐름 · Yahoo 배당락일")
