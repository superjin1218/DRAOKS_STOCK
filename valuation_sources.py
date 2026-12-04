"""Fill current-only gaps from Yahoo's separately dated financial and share series."""
from datetime import date, datetime, timedelta, timezone
import math
import re
from urllib.parse import quote

from exchange_rates import ars_table, rate_on, table, yahoo_rate


YAHOO_TYPES={
    "per":("NetIncomeCommonStockholders","financials"),
    "psr":("TotalRevenue","financials"),
    "pbr":("CommonStockEquity","balance-sheet"),
}
NON_APPLICABLE={"적자","순이익 0","음수 매출","매출 0","자본잠식","자본 0"}


def fiscal_values(series,key,cutoff):
    """Discard duplicate dates with contradictory values, currencies or period types."""
    result={}
    inconsistent=set()
    for day,unit,val,period in series.get(key,()):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}",day) or day>cutoff or not re.fullmatch(r"[A-Z]{3}",unit):continue
        if not isinstance(val,(int,float)) or isinstance(val,bool) or not math.isfinite(val):continue
        value=(val,unit,period)
        if day in result and result[day]!=value:inconsistent.add(day)
        result[day]=value
    return {d:v for d,v in result.items() if d not in inconsistent}


def denominator(series,key,cutoff):
    field=YAHOO_TYPES[key][0]
    annual={d:r for d,r in fiscal_values(series,"annual"+field,cutoff).items() if r[2]=="12M"}
    quarters={d:r for d,r in fiscal_values(series,"quarterly"+field,cutoff).items() if r[2]=="3M"}
    if key=="pbr":
        matches={**annual,**quarters}
        return {d:(value,currency,"yahoo_balance") for d,(value,currency,_) in matches.items()}
    candidates={d:(v,u,"yahoo_annual") for d,(v,u,_) in annual.items()}
    candidates.update({d:(v,u,"yahoo_ttm") for d,(v,u,p) in fiscal_values(series,"trailing"+field,cutoff).items() if p=="TTM"})
    days=sorted(quarters)
    for end in range(3,len(days)):
        span=days[end-3:end+1]
        values=[quarters[d] for d in span]
        if len({v[1] for v in values})!=1 or any(not 80<=(date.fromisoformat(b)-date.fromisoformat(a)).days<=105 for a,b in zip(span,span[1:])):
            continue
        candidates.setdefault(span[-1],(sum(v[0] for v in values),values[0][1],"yahoo_four_quarters"))
    return candidates


def shares_verified(series,prices,day,cutoff):
    """Use Yahoo's quoted security share units only if its dated cap confirms the unit basis."""
    close_by_day={r["date"]:r["close"] for r in prices.get("history",()) if r.get("close") and r["date"]<=day}
    shares={d:v for d,v in series.get("shares_out",()) if d<=cutoff and isinstance(v,(float,int)) and 0<v<1e14}
    if not shares or day not in close_by_day:return None,"Yahoo에 현재 종가 또는 날짜가 있는 발행주식 수 없음"
    measured=max(shares)
    if (date.fromisoformat(cutoff)-date.fromisoformat(measured)).days>160:
        return None,f"Yahoo 발행주식 수 마지막 기준일 {measured}"
    caps=fiscal_values(series,"quarterlyMarketCap",day)
    for quarter,(cap,unit,_) in sorted(caps.items(),reverse=True):
        if unit!="USD" or not cap or (date.fromisoformat(day)-date.fromisoformat(quarter)).days>190:continue
        if any(d>quarter for d in prices.get("splits",{})):continue
        price_day=max((d for d in close_by_day if d<=quarter),default="")
        if not price_day or (date.fromisoformat(quarter)-date.fromisoformat(price_day)).days>7:continue
        effective=cap/close_by_day[price_day]
        nearest=sorted(shares,key=lambda d:abs((date.fromisoformat(d)-date.fromisoformat(quarter)).days))[:7]
        if any(abs((date.fromisoformat(d)-date.fromisoformat(quarter)).days)<=20 and
               math.isclose(shares[d],effective,rel_tol=.035) for d in nearest):
            return (measured,shares[measured],quarter),""
    return None,"Yahoo 발행주식 수를 분기말 SEC·거래소 종가와 Yahoo 시총으로 대조할 수 없음"


def apply(record,result,prices,latest,meta,data,cutoff):
    if record.get("status")!="ok":
        return result
    ticker=meta.get("valuation_ticker")
    if record.get("ticker")!=ticker or record.get("cik")!=meta.get("valuation_cik"):
        return result
    stamp=datetime.fromtimestamp(record["checked"],timezone.utc).date()
    if abs((date.fromisoformat(cutoff)-stamp).days)>7:return result
    observed=min(cutoff,stamp.isoformat())
    symbol=quote(record["symbol"],safe="-.")
    home="https://finance.yahoo.com/quote/"+symbol+"/"
    series=record["series"]
    day=result.get("price_date")
    if not day or not result.get("quarter_close"):return result
    statement=result.get("fundamentals_date") or ""
    amounts={key:denominator(series,key,cutoff) for key in YAHOO_TYPES}
    yahoo_period=max((d for values in amounts.values() for d in values),default="")
    if not yahoo_period and not statement:return result
    # Yahoo normalizes 52/53-week reporting dates to a nearby month end.
    near=bool(statement and yahoo_period and abs((date.fromisoformat(statement)-date.fromisoformat(yahoo_period)).days)<=10)
    target=statement if near else max(statement,yahoo_period)
    if (date.fromisoformat(cutoff)-date.fromisoformat(target)).days>400:return result
    if target>statement:
        result.update(fundamentals_date=target,fundamentals_filed="",fundamentals_source=home+"financials/",fundamentals_observed=observed)
    cap=result.get("market_cap")
    cap_error=""
    if not cap and (date.fromisoformat(cutoff)-date.fromisoformat(day)).days<=14:
        checked,cap_error=shares_verified(series,prices,day,cutoff)
        if checked:
            measured,count,reference=checked
            cap=count*result["quarter_close"]
            result.update(market_cap=cap,shares_date=measured,shares_value=count,shares_source=home+"key-statistics/",
                          valuation_status=f"Yahoo 발행주식 수 × 확인 종가 · {reference} 시가총액으로 주식 단위 대조",
                          valuation_estimated=True)
    for key,values in amounts.items():
        period=result.get(key+"_fundamentals_date") or statement
        same=period==target
        if same and (result.get(key) is not None or result.get(key+"_status") in NON_APPLICABLE):continue
        amount=result.get(key+"_denominator") if same else None
        currency=result.get("currency","") or ""
        values={d:v for d,v in values.items() if d==target or (near and abs((date.fromisoformat(d)-date.fromisoformat(target)).days)<=10)}
        end=min(values,key=lambda d:abs((date.fromisoformat(d)-date.fromisoformat(target)).days),default="")
        if amount is None and end:
            amount,currency,method=values[end]
            filed=latest.get("filed","") if latest.get("period")==target else ""
            source=home+YAHOO_TYPES[key][1]+"/"
            result.update({key+"_denominator":amount,key+"_method":method,key+"_fundamentals_date":target,
                           key+"_fundamentals_filed":filed,key+"_fundamentals_observed":observed,key+"_fundamentals_source":source,
                           key+"_sources":[source]+([latest["url"]] if filed and latest.get("url") else []),key+"_currency":currency})
            if key!="pbr":
                result.pop(key+"_start",None)
        elif amount is None:
            if not same:
                result.update({key:None,key+"_denominator":None,key+"_fundamentals_date":"",key+"_fundamentals_filed":"",
                               key+"_fundamentals_source":"",key+"_fundamentals_observed":"",key+"_sources":[],key+"_method":""})
                result.pop(key+"_start",None)
            result[key+"_status"]=f"{target} 기준 " + {"per":"보통주 귀속 12개월 순이익", "psr":"12개월 매출", "pbr":"보통주 자본"}[key] + " 미확인"
            continue
        if amount<=0:
            negative,zero={"per":("적자","순이익 0"),"psr":("음수 매출","매출 0"),"pbr":("자본잠식","자본 0")}[key]
            result.update({key:None,key+"_status":negative if amount<0 else zero})
            continue
        if not cap:
            result.update({key:None,key+"_status":(result.get("valuation_status") or "시가총액 미확인")+ (" · "+cap_error if cap_error else "")})
            continue
        fx=dict(rate=1.) if currency=="USD" else (rate_on(table(data),ars_table(data),day,currency,"USD") or yahoo_rate(data,day,currency))
        if not fx:
            result.update({key:None,key+"_status":currency+"→USD 환율 없음"})
            continue
        result.update({key:cap/(amount*fx["rate"]),key+"_status":"",key+"_fx":fx["rate"],key+"_currency":currency})
        if fx.get("source"):
            result.update({key+"_fx_source":fx["source"],key+"_fx_date":fx["date"]})
    return result
