"""Reported results, management guidance and attributable third-party consensus."""
import csv
import io
import json
import math
import zipfile
from datetime import date
from functools import lru_cache
from pathlib import Path

LAST_YEAR=2030
METRICS=("revenue","operating_income","net_income")
COMPANY_UNITS={"revenue":"currency","operating_income":"currency","net_income":"currency"}
ARCHIVE_METRICS={"revenue","operating_income","income","shares","shares_rounded_100k","split"}


@lru_cache(maxsize=24)
def _archived(path,mtime,cik):
    with zipfile.ZipFile(path) as z:
        name=f"{cik}/facts.csv"
        if name not in z.NameToInfo:return []
        with z.open(name) as f:
            return [r for r in csv.DictReader(io.TextIOWrapper(f,encoding="utf-8-sig")) if r["metric"] in ARCHIVE_METRICS]


def _labels(cik,data_dir):
    from financial_snapshot import reference_archive
    from market_data import _csv
    base=Path(data_dir);key=str(cik or "").lstrip("0");path=base/"shareholder_10y.zip"
    labels={}
    if key and path.exists():
        with reference_archive(path) as z:
            member=f"{key}/fiscal_years.csv"
            if member in z.NameToInfo:
                with z.open(member) as f:
                    labels.update({r["end"]:int(r["fiscal_year"]) for r in csv.DictReader(io.TextIOWrapper(f,encoding="utf-8-sig"))})
    labels.update({r["end"]:int(r["fiscal_year"]) for r in _csv(base/key/"fiscal_years.csv")})
    return labels


def _records(cik,data_dir,currency,filed_through=None):
    from market_data import _csv
    from shareholder import filed_rows
    from shareholder_eps import restrict_predecessor
    base=Path(data_dir); key=str(cik or "").lstrip("0"); folder=base/key;zip_path=base/"financials_10y.zip"
    packed=_archived(str(zip_path),zip_path.stat().st_mtime_ns,key) if key and zip_path.exists() else []
    releases=[dict(r,annual_release=True) for r in _csv(folder/"forecast_supplement.csv")]
    from statement_revenue import observations as statement_sales
    from sec_bulk import read as bulk_facts
    inputs=[*packed,*bulk_facts(base,key),*_csv(folder/"facts.csv"),*_csv(folder/"supplemental_facts.csv"),*releases,*statement_sales(base,cik)]
    earnings=[r for r in filed_rows(cik,data_dir) if r["metric"]=="cash_income_parent" or (key=="937966" and r["metric"]=="cash_income")]
    cutoff=filed_through or date.today().isoformat()
    inputs=[r for r in restrict_predecessor(inputs,cik,base) if r["filed"]<=cutoff and cutoff<(r.get("valid_before") or "9999")]
    earnings=[r for r in earnings if r["filed"]<=cutoff and cutoff<(r.get("valid_before") or "9999")]
    if not currency:
        base_rows=[r for r in inputs if r["metric"]=="revenue"] or earnings
        latest=max((r["end"] for r in base_rows),default="")
        currencies={r["currency"] for r in base_rows if r["end"]==latest}
        if len(currencies)==1:currency=currencies.pop()
    rows={}
    for r in [*inputs,*earnings]:
        m=r["metric"]
        if m in ("cash_income_parent","cash_income") or (m=="income" and int(r["priority"]) in (1,2)):
            m="net_income"
        if m not in METRICS or not r.get("start") or r["currency"]!=currency:continue
        k=(m,r["start"],r["end"]);old=rows.get(k)
        if not old or (r["filed"],-int(r["priority"]))>=(old["filed"],-int(old["priority"])):
            rows[k]=r
    return inputs,rows,currency


def _annual(records,currency,labels,fundamentals,filings=(),cik=""):
    from fiscal_periods import accepted,select
    labels=dict(labels)
    for header in sorted(filings,key=lambda r:r["filed"],reverse=True):
        if (header["precision"]=="day" and str(header.get("fy","")).isdigit() and
                abs(int(header["fy"])-int(header["end"][:4]))<=1):
            labels[header["end"]]=int(header["fy"])
    last={r["date"]:r for r in fundamentals}
    out={}
    eligible=accepted(records,labels,filings)
    for (m,s,e),r in records.items():
        if e not in eligible or not 350<=(date.fromisoformat(e)-date.fromisoformat(s)).days+1<=380:continue
        v=out.setdefault((s,e),dict(year=labels.get(e,int(e[:4])),date=e,period_end=e,start=s,currency=currency,
              frequency="annual",year_basis="SEC fiscal year" if e in labels else "fiscal period end",
              revenue=None,operating_income=None,net_income=None,metric_sources={},metric_dates={},metric_basis={}))
        v[m]=float(r["value"]);v["metric_sources"][m]=r["source"];v["metric_basis"][m]="지배기업 귀속 순이익" if m=="net_income" else "연결 재무제표"
        v["metric_dates"][m]=r["filed"]
        if m=="revenue" or not v.get("source"):v.update(filed=r["filed"],source=r["source"])
        if m=="operating_income":v["operating_source"]=r["source"]
    annual=select(list(out.values()),labels,cik)
    for r in annual:
        q=last.get(r["date"],{})
        r.update({k:q.get(k) for k in ("per","pbr","psr","price_date")})
        r["operating_margin"]=100*r["operating_income"]/r["revenue"] if r["revenue"] and r["operating_income"] is not None else None
    return annual


def _quarterly(fundamentals,records,currency,annual):
    from market_data import _Facts
    earnings=[dict(r,metric="income") for (m,s,e),r in records.items() if m=="net_income"]
    book=_Facts(earnings,date.today().isoformat(),currency) if earnings else None
    by_end={}
    for (key,start,end),item in records.items():
        if key in ("revenue","operating_income") and 65<=(date.fromisoformat(end)-date.fromisoformat(start)).days+1<=120:
            by_end.setdefault((end,key),[]).append(item)
    results=[]
    for f in fundamentals:
        e=f["date"];n,src=book.flow["income"].get(e,(None,"")) if book else (None,"")
        fiscal=next((a for a in annual if a["start"]<=e<=a["date"]),None)
        year=fiscal.get("fiscal_year") if fiscal else None
        if fiscal is None and annual and annual[-1].get("fiscal_year") and 0<(date.fromisoformat(e)-date.fromisoformat(annual[-1]["date"])).days<=380:
            year=annual[-1]["fiscal_year"]+1
        span=(date.fromisoformat(e)-date.fromisoformat(fiscal["start"])).days+1 if fiscal else (
            (date.fromisoformat(e)-date.fromisoformat(annual[-1]["date"])).days if annual and year else 0)
        fq=next((i for i,(lo,hi) in enumerate(((65,119),(150,205),(235,300),(350,380)),1) if lo<=span<=hi),None)
        source=f.get("source") or f.get("revenue_source") or ""
        r={k:f.get(k) for k in ("date","revenue","operating_income","operating_margin","per","pbr","psr","price_date")}
        r.update(year=year,fiscal_year=year,fiscal_quarter=fq,period_end=e,frequency="quarter",net_income=n,currency=currency,source=source,
                 metric_dates={},metric_sources={"net_income":src,"revenue":source,"operating_income":source})
        for k in ("revenue","operating_income"):
            match=next((row for row in by_end.get((e,k),[]) if r[k] is not None and float(row["value"])==r[k]),None)
            if match:
                r["metric_dates"][k]=match["filed"]
                r["metric_sources"][k]=match["source"]
        results.append(r)
    return results


def _market(ticker,cik,data_dir,financials,currency,as_of=None):
    from market_data import _valuation_inputs,_QuarterValuation,_dir,_read_json,load_prices
    from financial_snapshot import _manifest
    base=Path(data_dir);p=load_prices(ticker,base);meta=_read_json(_dir(ticker,cik,base)/"metadata.json")
    ref=dict(price_date=None,price=None,market_cap=None,currency="USD",price_source=p["source"],shares_source=None,
             shares_date=None,reporting_currency=currency,fx={},ordinary_shares_per_quote=None)
    path=base/"financials_10y.zip";key=str(cik or "").lstrip("0")
    if "ordinary_single_class" not in meta and key and path.exists():
        meta.update(_manifest(path,path.stat().st_mtime_ns).get("issuers",{}).get(key,{}))
    _valuation_inputs(ticker,meta,p,base)
    basis=meta.get("valuation_basis") or {}
    ref.update(security_kind=meta.get("security_kind"),share_unit_source=None)
    if not p["history"]:return ref
    engine=_QuarterValuation(financials,p,meta,currency or "USD")
    if not engine.days:return ref
    day=next((d for d in reversed(engine.days) if not as_of or d<=as_of),None)
    if not day or (as_of and (date.fromisoformat(as_of)-date.fromisoformat(day)).days>7):return ref
    if basis and basis["valid_from"]<=day:
        ref.update(ordinary_shares_per_quote=float(basis["ordinary_shares_per_quote"]),share_unit_source=basis["source"],
                   share_unit_from=basis["valid_from"])
    elif not basis and (meta.get("ordinary_single_class") and meta.get("security_kind")!="ADR" or meta.get("class_map")):
        ref["ordinary_shares_per_quote"]=1
    point={"quarter_close":engine.prices[engine.primary][day]}
    cap,method=engine._cap(day,point)
    if point.get("ordinary_shares_per_quote"):
        ref.update(ordinary_shares_per_quote=point["ordinary_shares_per_quote"],share_unit_source=point["share_unit_source"])
    events=engine.splits[engine.primary]
    ref["split_dates"]=sorted(d for d in events if d<=day)
    price=point["quarter_close"]
    if as_of:price*=math.prod(ratio for effective,ratio in events.items() if effective>day)
    if as_of and any(d>day for d in engine.uncertain_splits[engine.primary]):price=None
    if cap is None and not as_of:
        quoted=engine.published_cap(day,_read_json(base/"prices"/(ticker+"-capitalization.json")))
        if quoted:
            cap,method=quoted["value"],quoted["basis"]
            ref["market_cap_source"]=quoted["source"]
            point.update(shares_source=quoted["shares_source"],shares_date=quoted["shares_date"])
    ref.update(price_date=day,price=price,market_cap=cap,market_cap_basis=method,
               shares_source=point.get("shares_source"),shares_date=point.get("shares_date"))
    from exchange_rates import SOURCE,table,at,ars_table,rate_on
    ecb=table(base)
    rate_day,rates=at(ecb,day)
    if rate_day:
        ref["fx"]={unit:dict(rate=rates["USD"]/v,date=rate_day,source=SOURCE) for unit,v in rates.items()}
    peso=rate_on(ecb,ars_table(base),day,"ARS","USD")
    if peso:ref["fx"]["ARS"]=peso
    fxdays=[d for d in engine.fx_days if d<=day]
    if "EUR" not in ref["fx"] and fxdays and (date.fromisoformat(day)-date.fromisoformat(fxdays[-1])).days<=7:
        ref["fx"]["EUR"]=dict(rate=engine.fx[fxdays[-1]],date=fxdays[-1],source=meta.get("exchange_source"))
    return ref


def _number(v):
    return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v)


def _estimate_amount(row,key):
    value=row.get(key)
    comparison=(row.get("metric_comparisons") or {}).get("revenue") if key=="revenue" else None
    if comparison and (comparison.get("selection")=="withheld" or not any(
        o.get("selected") and o.get("currency")==row.get("currency") and o.get("value")==value
        for o in comparison.get("observations",[])
    )):
        return None
    return value if _number(value) else None


def _fresh(asof,today):
    try:
        return 0<=(today-date.fromisoformat(asof)).days<=35
    except (ValueError,TypeError):
        return False


def _valuation(estimate,market,annual):
    row=dict(estimate)
    for k in ("metric_sources","metric_basis","metric_counts","ranges","metric_status","metric_dates"):
        row[k]=dict(estimate.get(k) or {})
    row.setdefault("date",row.get("period_end"))
    row.update(price=market["price"],price_date=market["price_date"],market_cap=market["market_cap"])
    quote,cap=market["price"],market["market_cap"]
    unit=row.get("currency");fx=1. if unit=="USD" else (market["fx"].get(unit) or {}).get("rate")
    # Each provider row describes this quoted listing. Non-USD EPS/BVPS may describe the underlying
    # ordinary share instead; validate the depositary conversion unless explicitly listing-based.
    if row.get("per_share_basis")=="listed_share":
        conversion=1.
    elif row.get("per_share_basis")=="ordinary_share":
        conversion=market["ordinary_shares_per_quote"]
    elif market.get("security_kind")=="ADR":
        conversion=1. if market["ordinary_shares_per_quote"]==1 else None
    else:
        conversion=1. if unit=="USD" else market["ordinary_shares_per_quote"]
    EPS="eps_gaap" if _number(row.get("eps_gaap")) else "eps"
    def spans_split(key):
        stamp=row["metric_dates"].get(key) or row.get("asof")
        return bool(stamp and any(stamp<d<=market["price_date"] for d in market.get("split_dates",())))
    def ratio(out,key,numerator,denominator,provider_key=None,numerator_label="최근 거래일 종가·시가총액"):
        value=row.get(key)
        if not annual and out not in ("forward_pbr",):
            row[out]=None;row["metric_status"][out]="분기 전망의 연율 환산 미적용";return
        if _number(value) and value<=0:
            row[out]=None;row["metric_status"][out]="추정 분모가 0 이하";return
        if key in ("eps","eps_gaap","bvps") and spans_split(key):
            row[out]=None;row["metric_status"][out]="추정치 관측 후 주식 분할 · 주당 기준 재확인 필요";return
        if _number(numerator) and numerator>0 and _number(denominator) and denominator>0:
            row[out]=numerator/denominator
            row["metric_dates"][out]=row["metric_dates"].get(key) or row.get("asof")
            row["metric_sources"][out]=row["metric_sources"].get(key) or row.get("source")
            row["metric_basis"][out]=numerator_label+" / "+(row["metric_basis"].get(key) or key)
        elif provider_key and _number(row.get(provider_key)) and row[provider_key]>0:
            row["metric_dates"][out]=row["metric_dates"].get(provider_key) or row.get("asof")
            row[out]=row[provider_key];row["metric_sources"][out]=row["metric_sources"].get(provider_key) or row.get("source")
            row["metric_basis"][out]="제공사가 발표한 선행 배수 · "+(row["metric_basis"].get(provider_key) or provider_key)
        else:
            row[out]=None;row["metric_status"][out]="추정 분모 또는 같은 기준의 가격·주식 수·환율 미확인"
    def amount(key,share=False):
        v=_estimate_amount(row,key)
        if not _number(v) or not fx or (share and (not conversion or spans_split(key))):return None
        return v*fx*(conversion if share else 1)
    # Cash earnings for *all common shareholders* are usable even when quoted ADR units
    # are unconfirmed. Generic consolidated net income can include preferred/NCI claims.
    ordinary_income="net_income_common"
    use_common=annual and row["metric_sources"].get(ordinary_income) and _number(row.get(ordinary_income)) and (
        not _number(row.get(EPS)) or row[EPS]>0 and amount(EPS,True) is None)
    if use_common:ratio("forward_per",ordinary_income,cap,amount(ordinary_income),"per","보통주 시가총액")
    else:ratio("forward_per",EPS,quote,amount(EPS,True),"per")
    ratio("forward_per_adjusted","eps",quote,amount("eps",True))
    if _number(row.get("bvps")) and not (spans_split("bvps") and _number(row.get("equity"))):
        ratio("forward_pbr","bvps",quote,amount("bvps",True),"pbr")
    else:
        ratio("forward_pbr","equity",cap,amount("equity"),"pbr")
    ratio("forward_psr","revenue",cap,amount("revenue"),"psr")
    return row


def _chart_units(row,currency,fx_rates,checked,ars_rates=None):
    from market_data import ECB_EURUSD
    native=row.get("currency")
    row.update(chart_currency=currency,chart_values={},chart_fx=None)
    amounts={k:_estimate_amount(row,k) for k in METRICS}
    if currency==native and native:
        row["chart_values"]=amounts
        return
    cutoff=(row.get("asof") or checked or date.today().isoformat())[:10]
    if isinstance(fx_rates,tuple) or "ARS" in (native,currency):
        from exchange_rates import rate_on
        fx=rate_on(fx_rates if isinstance(fx_rates,tuple) else ([],{}), ars_rates or ([],{}),cutoff,native,currency)
        if not fx:return
        row["chart_fx"]={**fx,"from":native,"to":currency}
        row["chart_values"]={k:v*fx["rate"] if v is not None else None for k,v in amounts.items()}
        return
    if {currency,native}!={"USD","EUR"}:return
    fx=next((r for r in reversed(fx_rates) if r["date"]<=cutoff),None)
    try:
        if not fx or (date.fromisoformat(cutoff)-date.fromisoformat(fx["date"])).days>7:return
        spot=float(fx["usd_per_eur"])
    except (ValueError,TypeError):return
    if spot<=0:return
    rate=(1/spot if native=="USD" else spot)
    row["chart_fx"]=dict(date=fx["date"],rate=rate,source=ECB_EURUSD,**{"from":native,"to":currency})
    row["chart_values"]={k:v*rate if v is not None else None for k,v in amounts.items()}


def _guidance_values(guides,market,actuals,quarters):
    import re
    results=[]
    for g in guides:
        g=dict(g);results.append(g)
        fy=g.get("fiscal_year")
        ended=any(r["year"]==fy for r in actuals)
        target=re.search(r"Q([1-4])",g.get("period",""))
        if target and g.get("frequency")=="quarter":
            ended=ended or any(r["year"]==fy and r.get("fiscal_quarter")==int(target[1]) for r in quarters)
        g["is_forward"]=not ended
        if g.get("scope","company")!="company" or g["frequency"]!="year":continue
        if ended:continue
        metric={"revenue":"forward_psr","revenue_growth":"forward_psr","eps":"forward_per","bvps":"forward_pbr"}.get(g["metric"])
        if not metric:continue
        key=g["metric"];key="eps_gaap" if key=="eps" and g.get("basis")=="GAAP" else key
        values=[]
        prior=next((r for r in actuals if r["year"]==g.get("fiscal_year",0)-1 and r["currency"]==g["currency"]),None)
        for bound in (g["high"],g["low"]):
            value=bound;input_key=key
            if key=="revenue_growth":
                if not prior or prior.get("revenue") is None:break
                input_key="revenue";value=prior["revenue"]*(1+bound/100)
            row=_valuation({input_key:value,"currency":g["currency"],"source":g["source"],"asof":g.get("announced")},market,True)
            values.append(row.get(metric))
        if len(values)==2 and all(_number(x) for x in values):
            g["valuation"]=dict(metric=metric,low=values[0],high=values[1],price_date=market["price_date"],
                                basis=g.get("basis"),source=g["source"])
            if key=="revenue_growth":g["valuation"]["prior_revenue_source"]=prior["source"]
    return results


def compare_guidance(events,annual,quarters):
    """Compare only numeric targets with a later, same-period and same-basis filing."""
    import re
    for e in events:
        if e.get("action")=="withdrawn" or e.get("low") is None or e.get("high") is None:continue
        metric=e["metric"]
        if e.get("scope","company")!="company" or e.get("unit")!="currency" or metric not in ("revenue","operating_income"):continue
        if e.get("basis") not in (("GAAP","IFRS","company") if metric=="revenue" else ("GAAP","IFRS")):continue
        q=re.search(r"\bQ([1-4])\b",e["period"])
        period=[r for r in (quarters if q else annual) if r.get("year")==e.get("fiscal_year") and r.get("currency")==e.get("currency")
                and (not q or r.get("fiscal_quarter")==int(q[1]))]
        if len(period)!=1:continue
        r=period[0];value=r.get(metric);filed=r.get("metric_dates",{}).get(metric)
        source=r.get("metric_sources",{}).get(metric)
        if not _number(value) or not source or not filed or filed<=e["announced"]:continue
        e["actual"]=dict(value=value,filed=filed,source=source,period_end=r.get("period_end"),currency=r["currency"],
                         status="하단 미달" if value<e["low"] else "상단 초과" if value>e["high"] else "범위 내")


def profile(ticker,cik,data_dir,fundamentals,segments=(),overrides=None,company_name=""):
    from market_data import _ticker,_dir,_read_json,_csv
    from guidance import read,history
    from consensus import snapshot
    from fiscal_periods import headers,identify
    ticker=_ticker(ticker);base=Path(data_dir);folder=_dir(ticker,cik,base)
    raw=snapshot(base,ticker,cik,company_name)
    currency=next((r.get("currency") for r in reversed(fundamentals) if r.get("currency")),None)
    financials,records,currency=_records(cik,base,currency)
    today=date.today()
    filings=[r for r in headers(cik,base) if r["filed"]<=today.isoformat()]
    actuals=_annual(records,currency,_labels(cik,base),fundamentals,filings,cik)
    quarters=_quarterly(fundamentals,records,currency,actuals)
    market=_market(ticker,cik,base,financials,currency)
    latest=actuals[-1] if actuals else {}
    consensus=[];quarterly=[]
    latest_filed=max((f["end"] for f in filings),default="")
    annual_end=max(latest.get("date",""),latest_filed)
    quarter_end=max(annual_end,quarters[-1]["date"] if quarters else "")
    from exchange_rates import table,ars_table
    fx_rates=table(base) if (base/"ecb_reference.zip").is_file() else _csv(base/"eur_usd.csv")
    ars_rates=ars_table(base)
    if raw.get("ticker")==ticker:
        for r in raw.get("rows",[]):
            if not (isinstance(r.get("year"),int) and r.get("source") and _fresh(r.get("asof"),today)):continue
            annual=r.get("frequency") in ("annual","year")
            if annual and r.get("period_end") and abs(r["year"]-int(r["period_end"][:4]))>1:continue
            if not annual and (r.get("frequency")!="quarter" or not r.get("period_end")):continue
            known_end=annual_end if annual else quarter_end
            if r.get("period_end") and known_end:
                # Some providers publish only the closing month, including retailers' fiscal weeks.
                gap=(date.fromisoformat(r["period_end"])-date.fromisoformat(known_end)).days
                if gap<=(10 if annual or "결산월" in (r.get("period_basis") or "") else 0):continue
            elif annual and latest and r["year"]<=latest["year"]:continue
            row=_valuation(r,market,annual)
            identify(row,annual=actuals,quarters=quarters)
            if (row.get("fiscal_year") or row["year"])>LAST_YEAR:continue
            _chart_units(row,currency,fx_rates,raw.get("checked"),ars_rates)
            (consensus if annual else quarterly).append(row)
    consensus.sort(key=lambda r:(r["year"],r.get("period_end") or ""));quarterly.sort(key=lambda r:r["period_end"])
    estimates=consensus+quarterly
    timeline=history(ticker,folder)
    compare_guidance(timeline["rows"],actuals,quarters)
    notes=[]
    from statement_revenue import BANK_NET,manifest as sales_manifest
    verified=sales_manifest(base)
    rule=verified.get("rules",{}).get(str(cik))
    if rule and str(cik) in verified.get("corrected",{}):
        basis="은행 영업수익은 충당금 차감 전 순이자수익과 비이자수익의 합계입니다." if len(rule["tags"])==2 and rule["tags"][0] in BANK_NET else "연결 매출은 손익계산서의 매출 합계 행을 기준으로 집계합니다."
        acc=rule["accession"]
        notes.append(dict(date=rule["filed"],text=basis,source=f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-','')}/{acc}-index.htm"))
    if str(cik)=="1616533":
        notes.append(dict(year=2023,date="2026-10-20",text="Penguin Solutions는 2023년부터 SMART Brazil을 중단사업으로 분류하고 2026년 3월 잔여 지분을 매각했습니다. 연간 비교에는 재작성된 연결 매출을 사용합니다.",
                          source="https://www.sec.gov/Archives/edgar/data/1616533/000161653326000050/peng-20260828.htm"))
    if str(cik)=="1493318":
        notes.append(dict(year=2025,date="2026-03-02",text="eToro의 2025년 연결 총수익은 가상자산 매각대금을 포함해 138.38억 달러이며, 회사가 따로 공개한 순기여액은 8.68억 달러입니다. 제공처 Revenue 추정치의 총액·순액 정의가 확인될 때까지 연결 총수익과의 증감률을 비교하기 어렵습니다.",
                          source="https://investors.etoro.com/static-files/c0fc6aac-8bce-4103-977a-7a1f1961a734#page=33"))
    return dict(base_year=latest.get("year"),base_revenue=latest.get("revenue"),actuals=actuals,quarterly_actuals=quarters,
                consensus=consensus,quarterly_consensus=quarterly,currency=currency,through=LAST_YEAR,market=market,
                guidance=_guidance_values(read(ticker,folder,timeline["rows"]),market,actuals,quarters),guidance_history=timeline,
                guidance_review=_read_json(folder/"guidance.json").get("reviewed",{}),
                checked=raw.get("checked"),notes=notes,retry_at=raw.get("retry_at"),
                retry_sources=raw.get("retry_sources",[]),provider_retries=raw.get("provider_retries",{}),
                first_pass_complete=bool(raw.get("first_pass_complete")),
                sources=sorted({r["source"] for r in estimates}),status=raw.get("status") or "외부 애널리스트 추정 수집 대기")
