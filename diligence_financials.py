"""Comparable listing metrics as known before the close of one market session."""
import json
import math
import sqlite3
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

import market_data as market
from financial_snapshot import valuation_facts


LABELS = {"per":"후행 PER","pbr":"PBR","psr":"PSR","roic":"ROIC","revenue_growth":"매출 증가율",
          "operating_margin":"영업이익률","free_cash_flow":"잉여현금흐름","net_debt":"순차입금",
          "shares":"공시 발행주식 수","share_change":"전년 대비 공시 발행주식 증감"}
MULTIPLES = ("per", "pbr", "psr")


def state(value, reason, **basis):
    if value is not None and math.isfinite(value):
        status = "값 확인"
    elif reason.startswith("검산 보류"):
        status = "검산 보류"
    elif reason in {"적자","자본잠식","순이익 0","자본 0","매출 0","음수 매출","평균 투자자본이 0 이하"}:
        status = "산출 비적용"
    else:
        status = "자료 부족"
    return dict(value=value, status=status, reason=reason, **basis)


def check_multiple(row, key, day, *, filing_cutoff=None):
    value = row.get(key)
    end = row.get(key+"_fundamentals_date") or row.get("fundamentals_date")
    filed = row.get(key+"_fundamentals_filed") or row.get("fundamentals_filed")
    source = row.get(key+"_fundamentals_source") or row.get("fundamentals_source")
    observed = row.get(key+"_fundamentals_observed")
    reason = row.get(key+"_status") or row.get("valuation_status") or "기준 거래일 종가 미확인"
    denominator = row.get(key+"_denominator")
    currency = row.get(key+"_currency") or row.get("currency")
    fx = row.get(key+"_fx") or (1 if currency=="USD" else row.get("fx_rate"))
    if value is not None:
        visible = (filed or observed) if filing_cutoff else filed
        valid = (row.get("price_date")==day and source and end and visible and end<=visible
                 and (visible<=filing_cutoff if filing_cutoff else visible<day)
                 and denominator and denominator>0 and fx and fx>0 and row.get("market_cap")
                 and math.isclose(value,row["market_cap"]/(denominator*fx),rel_tol=1e-9))
        if not valid or (key=="per" and row.get("per_review")):
            value, reason = None, "검산 보류 · 공시일·산식 또는 보통주 귀속 손익 대조 필요"
        else:
            reason = "Yahoo 제공값으로 보완" if observed else "종가일·공시일·분모·산식 일치"
            if row.get("valuation_estimated"):
                reason += " · Yahoo 발행주식 수 기준 추정 시총"
    return state(value,reason,period=end,filed=filed,observed=observed,source=source,unit="배",start=row.get(key+"_start"),
                 price_date=row.get("price_date"),price=row.get("quarter_close"),market_cap=row.get("market_cap"),
                 denominator=denominator,currency=currency,fx=fx,shares_source=row.get("shares_source"),shares_date=row.get("shares_date"),
                 shares_value=row.get("shares_value"),estimated=bool(row.get("valuation_estimated")),
                 sources=row.get(key+"_sources") or [],method=row.get(key+"_method"))


def cash_flow(payload, currency, cutoff, start):
    # Match duration, currency, filing and accounting basis before subtracting cash capex.
    facts=payload.get("facts",{})
    candidates=[]
    for ns,op,capex in (("us-gaap","NetCashProvidedByUsedInOperatingActivities","PaymentsToAcquirePropertyPlantAndEquipment"),
                        ("ifrs-full","CashFlowsFromUsedInOperatingActivities","PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities")):
        source=facts.get(ns,{})
        def periods(tag):
            rows=source.get(tag,{}).get("units",{}).get(currency,[])
            return {(r["end"],r["start"],r["filed"],r["accn"]):r["val"] for r in rows if r.get("start")
                    and start<=r["end"]<=r["filed"]<=cutoff and r.get("accn") and r.get("val") is not None
                    and r.get("form","").removesuffix("/A") in {"10-K","10-Q","20-F","40-F","6-K","8-K"}}
        a,b=periods(op),periods(capex)
        for key in a.keys() & b.keys():
            if b[key]>=0:
                candidates.append((key,a[key],b[key]))
    if not candidates:
        return state(None,"동일 기간 영업현금흐름·유형자산 현금취득액 공시 부족",unit=currency)
    (end,begin,filed,acc),operating,investment=max(candidates,key=lambda x:(x[0][0],x[0][2],-date.fromisoformat(x[0][1]).toordinal()))
    url=f"https://www.sec.gov/Archives/edgar/data/{int(payload['cik'])}/{acc.replace('-','')}/{acc}-index.htm"
    return state(operating-investment,"영업현금흐름 − 유형자산 현금취득액",unit=currency,start=begin,period=end,
                 filed=filed,source=url,operating_cash=operating,cash_capex=investment)


def listing(data, item, day, archive=None, *, filing_cutoff=None):
    ticker,cik=item["ticker"],item["cik"]
    cutoff=filing_cutoff or (date.fromisoformat(day)-timedelta(days=1)).isoformat()
    first=(date.fromisoformat(day)-timedelta(days=1096)).isoformat()
    prices=market.load_prices(ticker,data)
    rows,index=valuation_facts(cik,data)
    facts=[r for r in rows if r["end"]<=r["filed"]<=cutoff]
    meta={**index,**market._read_json(market._dir(ticker,cik,data)/"metadata.json")}
    market._valuation_inputs(ticker,meta,prices,data)
    if filing_cutoff:
        quote=market.latest_valuation(facts,prices,meta,cik,data,cutoff=filing_cutoff)
        day=quote.get("price_date") or day
    else:
        quote=market.valuation_on(facts,prices,meta,day)
    market.attach_per_review([quote],ticker,cik,data)
    metrics={k:check_multiple(quote,k,day,filing_cutoff=filing_cutoff) for k in MULTIPLES}
    currency=quote.get("currency") or market._reporting_currency(facts,cutoff) or ""
    known=market._Facts(facts,cutoff,currency)
    end=known.latest_valuation_period(cutoff)
    eligible=bool(end and end>=first)
    details={k:known.trailing_detail(k,end) if eligible else None for k in ("revenue","operating_income")}
    rev,op=details.values()
    year_ends=known.flow["revenue"].keys() | known.annual["revenue"].keys() | known.interim_ends
    prior=next((p for p in sorted(year_ends,reverse=True) if end and 358<=market._days(p,end)<=374),None)
    previous=known.trailing_detail("revenue",prior) if prior else None
    def basis(*pieces):
        records=[r for r in pieces if r]
        return dict(period=end,start=rev["start"] if rev else None,unit="%",
                    filed=max((r["filed"] for r in records),default=None),
                    source=records[0]["source"] if records else None,
                    sources=list(dict.fromkeys(u for r in records for u in r["sources"])))
    margin=100*op["value"]/rev["value"] if op and rev and op["start"]==rev["start"] and rev["value"]>0 else None
    growth=100*(rev["value"]/previous["value"]-1) if rev and previous and previous["value"]>0 else None
    metrics["operating_margin"]=state(margin,"동일 12개월 영업이익 ÷ 매출" if margin is not None else "동일 기간 손익 공시 부족",**basis(rev,op))
    metrics["revenue_growth"]=state(growth,"직전 12개월 대비" if growth is not None else "전년 비교기간 매출 미확인",**basis(rev,previous))
    matched=sorted((r for r in facts if r["end"]==end and r["source"] and r["currency"]==currency),key=lambda r:r["filed"],reverse=True)
    proof=dict(period=end,filed=matched[0]["filed"] if matched else None,source=matched[0]["source"] if matched else None,
               sources=list(dict.fromkeys(r["source"] for r in matched)))
    value,note=known.roic(end) if eligible else (None,"최근 3년 손익 공시 부족")
    metrics["roic"]=state(value,note or "최근 12개월 세후영업이익 ÷ 기초·기말 평균 투하자본",unit="%",**proof)
    debt=known.debt(end) if eligible else None
    cash=known.spot["cash"].get(end)
    metrics["net_debt"]=state(debt-cash if debt is not None and cash is not None else None,
                              "동일 기말 총차입금 − 현금·현금성자산" if debt is not None and cash is not None else "차입금 또는 현금 공시 부족",unit=currency,**proof)
    share_rows=[r for r in facts if r["metric"]=="shares" and r["currency"]=="shares" and not r["start"] and r["end"]>=first
                and not item.get("kind")=="ADR" and not meta.get("multiple_listed_classes")]
    share=max(share_rows,key=lambda r:(r["end"],r["filed"],-int(r["priority"])),default={})
    metrics["shares"]=state(float(share["value"]) if share else None,"공시 보통주 발행수" if share else "동일 주식 종류의 발행수 미확인",
                            period=share.get("end"),filed=share.get("filed"),source=share.get("source"),unit="주")
    payload={}
    if archive and cik and currency:
        from sec_bulk import archive_member, IssuerIdentityError
        try:
            payload=archive_member(archive,cik) or {}
        except IssuerIdentityError:
            pass
    metrics["free_cash_flow"]=cash_flow(payload,currency,cutoff,first)
    return dict(ticker=ticker,cik=cik,exchange=item.get("exchange",""),asof=day,metrics=metrics,
                filing_cutoff=filing_cutoff)


def saved(data,ticker,cik,asof=None,*,latest=False):
    path=Path(data)/("latest_listing_financials.sqlite3" if latest else "listing_financial_review.sqlite3")
    if not path.is_file():
        return {}
    with sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True) as db:
        row=db.execute("SELECT payload FROM reviews WHERE ticker=? AND cik=? AND (? IS NULL OR day=?) ORDER BY day DESC LIMIT 1",
                       (ticker,cik,asof,asof)).fetchone()
    result=json.loads(row[0]) if row else {}
    reconcile_per(result)
    return result


def apply_review(rows,review):
    """Use the audit only when its exact inputs still match the live calculation."""
    for row in rows:
        for key in MULTIPLES:
            point=review.get("metrics",{}).get(key,{})
            if point.get("status")!="검산 보류":
                continue
            if (row.get("price_date")==review.get("asof") and row.get(key+"_denominator")==point.get("denominator")
                    and row.get("market_cap")==point.get("market_cap") and row.get(key+"_fundamentals_filed")==point.get("filed")):
                row.update({key:None,key+"_status":"검산 보류 · "+point["reason"].removeprefix("검산 보류 · ")})
        loss=review.get("audit",{}).get("loss")
        if (loss and row.get("price_date")==review.get("asof") and row.get("per_denominator") is None
                and (row.get("per_fundamentals_date") or row.get("fundamentals_date"))==loss["period"]):
            row["per_status"]="적자"


def reconcile_per(review):
    audit=review.get("audit",{})
    per=review.get("metrics",{}).get("per",{})
    reason=audit.get("분모_대조")
    if reason in {"공시 기간·금액 차이","SEC 태그 단위 재확인"} and per.get("denominator") is not None:
        per.update(value=None,status="검산 보류",reason=reason)
    if audit.get("loss") and per.get("denominator") is None:
        per.update(audit["loss"],value=None,status="산출 비적용",reason="최근 12개월 보통주 순손실 · 공시 반올림 범위 확인")
    conflict=next((audit.get(k) for k in ("종가_대조","SEC표지_시총대조") if audit.get(k) in {"가격 차이","주식수·주종·분할 차이"}),None)
    if conflict:
        for k in MULTIPLES:
            point=review.get("metrics",{}).get(k,{})
            if point.get("value") is not None:
                point.update(value=None,status="검산 보류",reason=conflict)


def loss_evidence(periods,end,day):
    """Only establish the sign when the rounded EPS disclosures cannot bound an exact numerator."""
    from tools.audit_valuations import days, independent_income
    if not end or not 1<=days(end,day)<=450:
        return None
    starts={s for s,e in periods if 364<=days(s,end)<=371}
    starts.update((date.fromisoformat(e)+timedelta(days=1)).isoformat() for _,e in periods if 364<=days(e,end)-1<=371)
    candidates=[]
    for start in starts:
        rows=independent_income(periods,end,start,day)
        if not rows or any("단위 재확인" in r[3] for _,r in rows):
            continue
        upper=sum(sign*r[1]+r[2] for sign,r in rows)
        candidates.append((start,upper,rows))
    if len(candidates)!=1 or candidates[0][1]>=0:
        return None
    start,_,rows=candidates[0]
    filed,source=max((r[0],r[4]) for _,r in rows)
    return dict(start=start,period=end,filed=filed,source=source,sources=list(dict.fromkeys(r[4] for _,r in rows)))


def distribution_index(data):
    data=Path(data)
    baseline,archive,_=_read_distribution(data/"listing_financial_review.sqlite3")
    if (data/"latest_listing_financials.sqlite3").is_file():
        day,rows,count=_read_distribution(data/"latest_listing_financials.sqlite3")
        roster=data/"universe.csv"
        if day and day>=(baseline or "") and roster.is_file() and count==len(market._valuation_roster(roster,roster.stat().st_mtime_ns)[0]):
            return day,rows
    return baseline,archive


def _read_distribution(path):
    if not path.is_file():
        return "",{},0
    wal=path.with_name(path.name+"-wal")
    try:
        stamp=wal.stat().st_mtime_ns
    except FileNotFoundError:
        stamp=0
    return _distribution_index(path,path.stat().st_mtime_ns,stamp)


@lru_cache(maxsize=2)
def _distribution_index(path,stamp,wal_stamp):
    keys=(*MULTIPLES,"roic","operating_margin")
    columns=",".join(f"json_extract(payload,'$.metrics.{k}.value')" for k in keys)
    with sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True) as db:
        day=db.execute("SELECT MAX(day) FROM reviews").fetchone()[0]
        count=db.execute("SELECT count(*) FROM reviews").fetchone()[0]
        rows=db.execute(f"SELECT ticker,cik,json_extract(payload,'$.metrics.roic.period'),{columns} FROM reviews WHERE day=?",(day,))
        return day,{t:dict(ticker=t,cik=c,date=end,price_date=day,**dict(zip(keys,values))) for t,c,end,*values in rows},count


def verify_inputs(data,ticker,cik,row,day,payload,*,filing_cutoff=None):
    from tools.audit_valuations import check, cover_counts, observations, source_file
    prices=source_file(Path(data).parent/".cache"/"per-audit"/"yahoo"/(ticker+".json.gz"))
    official=next((r for r in market.listing_records(data,"verified_listing_closes.csv").get(ticker,()) if r["date"]==day),None)
    if official:
        prices={**prices,"bars":{**prices.get("bars",{}),day:float(official["close"])},"source":official["source"]}
    meta=market._read_json(Path(data)/"prices"/(ticker+"-capitalization.json"))
    security=next((r for r in market._csv(Path(data)/"valuation_units.csv") if r["ticker"]==ticker),{})
    catalog=Path(data)/"universe.csv"
    roster,counts=market._valuation_roster(catalog,catalog.stat().st_mtime_ns)
    simple=counts[cik]==1 and security.get("scope")!="per_share" and (security or roster.get(ticker,{}).get("kind")!="ADR")
    units=float(security.get("ordinary_shares_per_quote") or 1) if simple else 0
    periods=observations(payload,row.get("currency") or "USD") if row.get("per_denominator") is not None or simple else {}
    audit=check(ticker,row,periods,prices,meta,cover_counts(payload),units,filing_cutoff=filing_cutoff)
    result={k:audit[k] for k in ("종가_대조","SEC표지_시총대조","분모_대조","SEC_독립대조액","EPS_반올림_허용액","SEC_대조방법","SEC_대조원문")}
    if official and result["종가_대조"]=="일치":
        result.update(종가_대조="거래소 원문 일치",종가_대조원문=official["source"])
    if simple and row.get("per_denominator") is None:
        loss=loss_evidence(periods,row.get("per_fundamentals_date") or row.get("fundamentals_date"),day)
        if loss:
            from shareholder_eps import allocation_facts
            allocations=allocation_facts(payload,cik)
            if not any(r["start"]<=loss["period"] and r["end"]>=loss["start"] and r["filed"]<day for r in allocations):
                result.update(loss=loss,분모_대조="공시상 순손실 확인",SEC_대조방법="동일 기간 보통주 손익의 반올림 상한이 0 미만",SEC_대조원문=" | ".join(loss["sources"]))
    return result


def share_change(payload,day,single_class):
    if not single_class:
        return state(None,"동일 주식 종류별 수량 대조 필요",unit="주")
    rows=payload.get("facts",{}).get("dei",{}).get("EntityCommonStockSharesOutstanding",{}).get("units",{}).get("shares",[])
    known={}
    for r in rows:
        if not r.get("start") and r["end"]<=r["filed"]<day and r["val"]>=0:
            known.setdefault(r["end"],[]).append(r)
    def observation(end):
        if not end: return None
        filed=max(r["filed"] for r in known[end])
        records=[r for r in known[end] if r["filed"]==filed]
        return records[0] if len({r["val"] for r in records})==1 else None
    end=max(known,default="")
    latest=observation(end)
    matching=[d for d in known if 335<=market._days(d,end)<=395]
    previous=observation(min(matching,key=lambda d:abs(market._days(d,end)-366),default=""))
    if not latest or not previous or market._days(end,day)>240:
        return state(None,"최근 표지와 전년 동시점 발행수 대조 자료 부족",unit="주")
    def url(r):
        a=r["accn"]
        return f"https://www.sec.gov/Archives/edgar/data/{int(payload['cik'])}/{a.replace('-','')}/{a}-index.htm"
    return state(latest["val"]-previous["val"],"두 공시 표지 발행수의 차이 · 주식분할 포함",unit="주",start=previous["end"],
                 period=end,filed=latest["filed"],source=url(latest),sources=[url(previous),url(latest)])


def valuation_proof(data,ticker,cik,day):
    from peer_valuation import value_on
    from tools.audit_valuations import raw_companyfacts
    row=value_on(data,ticker,cik,day)
    if not row or not row.get("price_date"):
        return {"asof":day,"metrics":{},"reason":"이 거래일의 종가와 공시를 연결할 수 없습니다."}
    payload=raw_companyfacts(Path(data).parent/".cache"/"per-audit",cik)
    result={k:check_multiple(row,k,day) for k in MULTIPLES}
    audit=verify_inputs(data,ticker,cik,row,day,payload)
    reconcile_per(dict(audit=audit,metrics=result))
    return dict(asof=day,metrics=result,audit=audit)
