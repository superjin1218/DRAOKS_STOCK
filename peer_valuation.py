"""Point-in-time cross-sectional multiples on one explicitly observed trading session."""
from functools import lru_cache
from pathlib import Path

from market_data import _read_json, _valuation_inputs, companion_tickers, load_prices


def last_session(data,symbol):
    from market_data import last_valuation_day
    return last_valuation_day(load_prices(symbol,data))


@lru_cache(maxsize=160)
def _value(data,symbol,cik,day,version):
    from financial_snapshot import valuation_facts
    from market_data import attach_per_review, valuation_on
    from industry_analysis import csv_rows
    registered=next((r.get("cik") for path in ("universe.csv","exchange_peer_metrics.csv")
                     for r in csv_rows(data/path) if r["ticker"]==symbol and r.get("cik")),None)
    if registered and str(registered).lstrip("0")!=cik:
        return {"valuation_status":"티커와 발행사 CIK 불일치"}
    prices=load_prices(symbol,data)
    if prices.get("partial_session")==day or not any(r["date"]==day for r in prices.get("history",())):
        return {}
    facts,archive_meta=valuation_facts(cik,data)
    meta={**archive_meta,**_read_json(data/cik/"metadata.json")}
    _valuation_inputs(symbol,meta,prices,data)
    row=valuation_on(facts,prices,meta,day)
    attach_per_review([row],symbol,cik,data)
    price_source=next((r.get("source") for r in reversed(prices["history"]) if r["date"]==day),None)
    return {**row,"price_source":price_source or prices.get("source","")} if row.get("price_date")==day else {}


def value_on(data,symbol,cik,day):
    from sec_bulk import live_path, snapshot_path
    data=Path(data)
    cik=str(cik or "").lstrip("0")
    if not day or not symbol or not cik.isdigit():
        return {}
    files=[data/"prices"/(s+ext) for s in {symbol,*companion_tickers(symbol,data),"AAPL","MSFT"} for ext in (".csv",".json")]
    files.extend(data/"listing_closes"/(s+".csv") for s in {symbol,*companion_tickers(symbol,data)})
    files.extend((snapshot_path(data,cik),live_path(data,cik)))
    files.append(data/cik/(symbol+"-cover.csv"))
    files.extend(data/name for name in ("financials_10y.zip","shareholder_10y.zip","shareholder_eps.zip","shareholder_allocations.zip","statement_revenue.zip","ecb_reference.zip","fiscal_filings.csv.gz",
                 "eur_usd.csv","ars_usd.csv","universe.csv","exchange_peer_metrics.csv","valuation_units.csv","class_shares.csv","share_splits.csv","cover_share_counts.csv.gz","verified_share_observations.csv","per_review_flags.csv","listing_changes.csv","listing_halts.csv","verified_listing_closes.csv"))
    files.extend(data/cik/name for name in ("metadata.json","facts.csv","supplemental_facts.csv","class_shares.csv","shareholder_facts.csv",
                 "shareholder_supplement.csv","shareholder_eps.csv","shareholder_allocations.csv","shareholder_successions.csv","statement_revenue.csv","bank_statement.csv","fiscal_years.csv","annual_filings.csv"))
    row=dict(_value(data,symbol,cik,day,tuple(p.stat().st_mtime_ns if p.is_file() else 0 for p in files)))
    if row:
        from diligence_financials import apply_review, saved
        apply_review([row],saved(data,symbol,cik,day))
    return row


def on_session(obs,data,symbol,cik,day):
    from diligence_financials import MULTIPLES, saved
    current=saved(data,symbol,cik,day,latest=True)
    review=current or saved(data,symbol,cik,day)
    if review:
        row={}
        for key in MULTIPLES:
            point=review["metrics"][key]
            row.update({key:point["value"],key+"_status":point["reason"],key+"_fundamentals_date":point.get("period"),
                        key+"_fundamentals_filed":point.get("filed"),key+"_fundamentals_source":point.get("source")})
        row["valuation_status"]=("동일 거래일 재무 점검표" if any(row[k] is not None for k in MULTIPLES)
                                  else row["per_status"])
    else:
        row=value_on(data,symbol,cik,day)
    obs["valuation_session"]=day
    obs["valuation_status"]=row.get("valuation_status") or "비교 기준 거래일의 검증 시세·분모 없음"
    obs["metric_status"]={key:row.get(key+"_status") or obs["valuation_status"] for key in ("per","pbr","psr")}
    if row.get("per_review"):
        obs["metric_status"]["per"]="보통주 순이익 공시 대조 차이"
    obs["metric_fundamentals_dates"]={}
    obs["metric_fundamentals_filed"]={}
    for key in ("per","pbr","psr"):
        if row.get(key) is None:
            for field in ("metrics","metric_dates","metric_sources"):
                obs[field].pop(key,None)
            continue
        obs["metrics"][key]=row[key]
        obs["metric_dates"][key]=day
        basis=key+"_fundamentals_"
        obs["metric_sources"][key]=row.get(basis+"source") or row.get("fundamentals_source","")
        obs["metric_fundamentals_dates"][key]=row.get(basis+"date") or row.get("fundamentals_date","")
        obs["metric_fundamentals_filed"][key]=row.get(basis+"filed") or row.get("fundamentals_filed","")
