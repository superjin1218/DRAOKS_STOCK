"""Verified product peers, original issuer passages and comparable financial observations."""
import csv
import json
import math
import re
import time
from collections import defaultdict
from datetime import date
from functools import lru_cache
from pathlib import Path

from filing_research import DATA, confirms_product, open_store
from filing_window import bounds
import clinical_markets
import segment_markets
import spac_peers
import industry_roles
import classification_review

BANK_LOANS={"LNCI":"CI","LNRENRES":"CRE","LNRERES":"RES","LNREMULT":"MULTI","LNRECONS":"BUILD","LNAG":"AG"}
BANK_RATIOS={"net_interest_margin_fdic":"은행법인 순이자마진","regulated_roa":"은행법인 ROA",
             "regulated_roe":"은행법인 ROE","deposit_assets":"은행법인 예금/총자산"}


def bank_portfolio(b):
    for field,suffix in BANK_LOANS.items():
        ratio=float(b[field])
        if ratio>=.25:
            yield "FIN.BANK.REG."+suffix,f"{b['bank']} · FDIC {field}/LNLSGR = {ratio*100:.1f}% (총대출·리스 대비)"


@lru_cache(maxsize=48)
def _read_csv(path,stamp):
    with path.open(encoding="utf-8-sig",newline="") as stream:
        return list(csv.DictReader(stream))


def csv_rows(path):
    return _read_csv(path,path.stat().st_mtime_ns) if path.is_file() else []


def pilots():
    paths=[DATA/"peer_cases.json",DATA/"semiconductor_peer_cases.json"]
    return _pilot_cases(tuple((p,p.stat().st_mtime_ns) for p in paths if p.is_file()))


@lru_cache(maxsize=4)
def _pilot_cases(files):
    cases={}
    for path,_ in files:cases.update(json.loads(path.read_text(encoding="utf-8-sig")))
    return cases


def _terms(db,data=None):
    from research import active_taxonomy_rows
    result={r["code"]:r for r in active_taxonomy_rows(db,data)}
    for code,row in result.items():
        path=[row["name_ko"]]
        parent=row["parent"]
        while parent in result and len(path)<12:
            path.insert(0,result[parent]["name_ko"])
            parent=result[parent]["parent"]
        row["path"]=" › ".join(path)
    return result


def _evidence(data,cik):
    path=data/"filing_research.sqlite3"
    if not path.is_file():
        return [],[],{}
    with open_store(data) as db:
        issuer=db.execute("SELECT * FROM issuers WHERE cik=?",(cik,)).fetchone()
        filings=[dict(r) for r in db.execute("""SELECT accession,form,filed,period,url,items,status,priority
                   FROM filings WHERE cik=? AND active=1 ORDER BY filed DESC,priority""",(cik,))]
        exhibits=defaultdict(list)
        for row in db.execute("""SELECT x.accession,x.url,x.description,x.status FROM reviewed_exhibits x JOIN filings f USING(accession)
                WHERE f.active=1 AND f.cik=? ORDER BY x.url""",(cik,)):
            exhibits[row["accession"]].append(dict(row))
        for f in filings:
            f["exhibits"]=exhibits[f["accession"]]
        items=[dict(r) for r in db.execute("""SELECT e.category,e.code,e.label,e.value,e.quote,e.section,
               f.form,f.filed,f.period,e.source_url AS url FROM filing_evidence e JOIN filings f USING(accession)
               WHERE e.cik=? AND f.active=1 ORDER BY f.filed DESC""",(cik,))]
        for r in clinical_markets.rows(db,cik):
            if not r["stage"]:
                continue
            items.append(dict(category="kpi",code=r["code"],label=clinical_markets.lexicon()[0][r["code"]]["name_ko"],
                         value=r["stage"],quote=r["quote"],section="공시에 보고한 연구 단계",form=r["form"],
                         filed=r["filed"],period=r["period"],url=r["url"]))
    return filings,[r for r in items if r["category"]!="business" or confirms_product(r["code"],r["quote"])],dict(issuer or {})


def filing_review(data,ticker,cik):
    filings,items,issuer=_evidence(data,cik or ticker)
    bank=next((r for r in csv_rows(data/"fdic_bank_review.csv") if r["ticker"]==ticker),None)
    bank_items=[]
    if bank:
        bank_items=[dict(category="kpi",code=key,label=label,value=f"{float(bank[key])*1000:,.0f} USD",
               quote="FDIC Call Report · "+key,section="Call Report",form="FDIC",filed="",period=bank["period"],url=bank["source"])
               for key,label in (("assets_usd_thousands","총자산"),("deposits_usd_thousands","예수금"),
                   ("equity_usd_thousands","자본총계"),("net_income_ytd_usd_thousands","연초 이후 순이익")) if bank.get(key)]
        bank_filings=[dict(form="FDIC Call Report",filed="",period=bank["period"],url=bank["source"],
                      priority=1,status="reviewed",items="",accession=bank["cert"])]
        if not filings:
            return dict(status="fdic",items=bank_items,filings=bank_filings,issuer=bank,
                   coverage=dict(indexed=1,reviewed=1,annual=0,method="FDIC 인증번호와 본점 주를 대조한 규제기관 분기 보고입니다. 손익계산서는 연초 이후 누적 기준입니다."))
        filings=[*filings,*bank_filings]
    inspected=sum(r["status"]=="reviewed" for r in filings)
    annual=sum(r["status"]=="reviewed" and r["priority"]==0 for r in filings)
    status="reviewed" if filings and inspected==len(filings) and annual else "partial" if inspected else "indexed" if filings else "pending"
    grouped=defaultdict(list)
    for r in items:
        if len(grouped[r["category"]])<8:
            grouped[r["category"]].append(r)
    return {"status":status,"filings":filings,"items":bank_items+[r for group in grouped.values() for r in group],"issuer":issuer,
            "coverage":{"indexed":len(filings),"reviewed":inspected,"annual":annual,
            "exhibits_reviewed":sum(e["status"]=="reviewed" for f in filings for e in f.get("exhibits",[])),
            "method":"최신 정기보고서와 후속 분기·수시공시 본문 및 수집한 실적·연차 첨부서류에서 추출했습니다. 본문과 첨부서류 검토 건수를 따로 집계합니다."+(" FDIC 분기보고의 순이익은 연초 이후 누적 기준입니다." if bank else "")}}


def businesses(data,ticker,cik,review,terms,existing=()):
    case=pilots().get(ticker,{})
    segs=csv_rows(data/str(cik)/"segments.csv") if cik else []
    out={}
    if review.get("status")=="fdic":
        bank=review["issuer"]
        out["FIN.BANK.REG"]=dict(code="FIN.BANK.REG",quote=bank["name"]+" · FDIC CERT "+str(bank["cert"]),
            source=bank["identity_source"],date=bank["period"],weight=None,verification="fdic_report")
    for code,quote,*tag in case.get("units",[]):
        segment=next((s for s in segs if tag and s["name"]==tag[0]),{})
        out[code]=dict(code=code,quote=quote,source=case["source"],date=case["date"],weight=float(segment["pct"]) if segment else None,
                       weight_period=segment.get("period",""),weight_source=segment.get("source",""),verification="filing_review",
                       weight_quote=f"{segment['name']} · {float(segment['pct']):.2f}%" if segment else "")
    for m in existing:
        if m.get("level")!="broad" and not m["code"].startswith("NQ.") and m["code"] not in out:
            out[m["code"]]=dict(code=m["code"],quote=m.get("quote") or m.get("evidence",""),source=m.get("url",""),
                                date=m.get("date",""),weight=None,verification=m.get("verification","filing_review"))
    for r in review["items"]:
        if r["category"]=="business" and r["code"] in terms and r["code"] not in out:
            out[r["code"]]=dict(code=r["code"],quote=r["quote"],source=r["url"],date=r["filed"],
                                weight=None,verification="filing_rule")
    for b in csv_rows(data/"fdic_profiles.csv"):
        if b["ticker"]==ticker:
            for code,quote in bank_portfolio(b):
                out[code]=dict(code=code,quote=quote,source=b["source"],date=b["period"],weight=None,verification="fdic_report")
    if cik and (data/"filing_research.sqlite3").is_file():
        with open_store(data) as db:
            for r in clinical_markets.rows(db,cik):
                out[r["code"]]=dict(code=r["code"],quote=r["quote"],source=r["url"],date=r["filed"],
                                    weight=None,verification="filing_program",reported_stage=r["stage"])
    for r in segment_markets.mapped(cik,segs):
        row=out.setdefault(r["code"],dict(code=r["code"],quote=r["quote"],source=r["url"],date=r["date"],verification="reported_revenue"))
        row.update(weight=r["weight"],weight_period=r["period"],weight_source=r["url"],weight_quote=r["quote"])
    for r in industry_roles.by_issuer(data).get(str(cik),()):
        if r["code"] not in terms:continue
        entry=out.setdefault(r["code"],{})
        weight=entry.get("weight")
        evidence=industry_roles.public(r,terms)
        entry.setdefault("roles",[]).append(evidence)
        if (entry.get("relation","project")=="project" or evidence["relation"]=="direct"):entry.update(evidence)
        entry["weight"]=weight
    from sector_watch import END_USE
    for code,row in out.items():
        term=terms.get(code,{})
        row.update(label=term.get("name_ko",code),path=term.get("path",code))
        if end_use:=END_USE.search(row.get("quote") or ""):
            row["end_market"]=end_use[1].strip()
    exits={r["code"]:r["date"] for r in csv_rows(data/"operating_exits.csv") if r["cik"]==cik}
    first,last=bounds()
    return [r for r in out.values() if first<=(r.get("date") or "")[:10]<=last and
            (r["code"] not in exits or r["date"]>exits[r["code"]])]


@lru_cache(maxsize=600)
def _local_metrics(path,ticker,cik,version):
    from market_data import load_company
    from financial_snapshot import historical
    data=Path(path)
    if not cik:
        return {}
    if (data/"prices"/(ticker+".csv")).is_file() or (data/cik/"fundamentals.csv").is_file():
        points=load_company(ticker,cik,data).get("fundamentals",[])
    else:
        points=historical(ticker,cik,data,{}, {})
    if not points:
        return {}
    r=points[-1]
    # Price multiples enter the comparison only after the same trading session
    # is confirmed for this issuer and the security being compared.
    fields=("roic","operating_margin")
    values={k:r[k] for k in fields if isinstance(r.get(k),(int,float)) and math.isfinite(r[k])}
    dates={k:r["date"] for k in values}
    sources={k:r.get("source","") for k in values}
    return dict(metrics=values,metric_dates=dates,metric_sources=sources,date=r["date"],source=r.get("source",""))


@lru_cache(maxsize=8)
def _financial_peers(inputs,asof):
    rows=defaultdict(list)
    for path,stamp in inputs:
        for r in _read_csv(path,stamp):
            if r["period"] and 0<=(asof-date.fromisoformat(r["period"])).days<800:rows[r["ticker"]].append(r)
    return {t:max(group,key=lambda r:r["period"]) for t,group in rows.items()}


def metrics(data,ticker,cik):
    from diligence_financials import saved
    snapshot=saved(data,ticker,cik)
    if snapshot:
        review=snapshot["metrics"]
        accepted={k:review[k] for k in ("roic","operating_margin") if review.get(k,{}).get("value") is not None}
        result=dict(metrics={k:r["value"] for k,r in accepted.items()},metric_dates={k:r["period"] for k,r in accepted.items()},
                    metric_sources={k:r["source"] for k,r in accepted.items()},date=review["roic"].get("period") or "",
                    source=review["roic"].get("source") or "")
    else:
        paths=[data/"financials_10y.zip",data/"prices"/(ticker+".csv")]
        if cik:
            paths.append(data/"sec_companyfacts"/(str(cik)+".csv.gz"))
            paths.extend(data/cik/name for name in ("facts.csv","supplemental_facts.csv","fundamentals.csv"))
        result=_local_metrics(str(data),ticker,cik,tuple(p.stat().st_mtime_ns if p.is_file() else 0 for p in paths))
    paths=[data/f for f in ("global_peer_financials.csv","peer_financials.csv","exchange_peer_metrics.csv")]
    external=_financial_peers(tuple((p,p.stat().st_mtime_ns) for p in paths if p.is_file()),date.today()).get(ticker,{})
    if external.get("cik") and cik and external["cik"]!=cik:external={}
    values=dict(result.get("metrics",{}))
    dates=dict(result.get("metric_dates",{}))
    sources=dict(result.get("metric_sources",{}))
    for k in ("annual_operating_margin","annual_revenue_growth"):
        if external.get(k):
            values[k]=float(external[k])
            dates[k]=external.get(k+"_date") or external["period"]
            sources[k]=external.get(k+"_source") or external["source"]
    units={}
    notes={k:r["reason"] for k,r in accepted.items()} if snapshot else {}
    for r in csv_rows(data/"sector_kpis.csv"):
        if r["ticker"]!=ticker:
            continue
        k=r["metric"]
        if k in {"per","pbr","psr"}:continue
        if dates.get(k,"")>r["period"]:
            continue
        values[k],dates[k],sources[k]=float(r["value"]),r["period"],r["source"]
        units[k],notes[k]=r["unit"],r["basis"]
    for b in csv_rows(data/"fdic_profiles.csv"):
        if b["ticker"]!=ticker:
            continue
        for k,label in BANK_RATIOS.items():
            if b[k]:
                values[k],dates[k],sources[k]=float(b[k]),b["period"],b["source"]
                units[k]="%"
                notes[k]=f"{b['bank']} · FDIC {b['cert']} · {label} · "+("기말 기준" if k=="deposit_assets" else "연초 이후 누적 연율")
    bank=any(r["ticker"]==ticker and r["industry"] in {"Banks","Commercial Banks","Major Banks","Savings Institutions"} for r in csv_rows(data/"nasdaq_industries.csv"))
    if bank:
        for key in ("operating_margin","roic","psr","annual_operating_margin","annual_revenue_growth"):
            for part in (values,dates,sources):
                part.pop(key,None)
        notes["psr"]="은행의 수수료·계약 매출은 순이자수익을 포함한 총영업수익과 다를 수 있어 제외했습니다."
    return dict(metrics=values,metric_dates=dates,metric_sources=sources,metric_units=units,metric_notes=notes,date=result.get("date") or external.get("period",""),
                source=result.get("source") or external.get("source",""))


def _percentile(values,q):
    ix=(len(values)-1)*q
    lo=int(ix)
    return values[lo]+(values[min(lo+1,len(values)-1)]-values[lo])*(ix-lo)


def distribution(rows,issuer=None):
    output=[]
    keys=set().union(*(r["metrics"] for r in rows)) if rows else set()
    for key in sorted(keys):
        values=[r for r in rows if r.get("include_in_distribution",True) and key in r["metrics"] and
                r["metric_dates"].get(key) and (key not in {"per","pbr","psr"} or r["metrics"][key]>0)]
        if not values:
            continue
        anchor=issuer["metric_dates"].get(key) if issuer else None
        anchor=anchor or max(r["metric_dates"][key] for r in values)
        age=0 if key in {"per","pbr","psr","spac_price_to_redemption",*spac_peers.METRICS} else 400 if key.startswith("annual_") else 125
        dated=[r for r in values if abs((date.fromisoformat(anchor)-date.fromisoformat(r["metric_dates"][key])).days)<=age]
        if not dated:
            continue
        series=sorted(r["metrics"][key] for r in dated)
        med=_percentile(series,.5)
        val=issuer["metrics"].get(key) if issuer else None
        multiple=key in {"per","pbr","psr","spac_price_to_redemption"}
        output.append(dict(metric=key,n=len(series),p25=_percentile(series,.25),median=med,p75=_percentile(series,.75),
                           issuer_value=val,premium_pct=(val/med-1)*100 if multiple and val is not None and med>0 else None,
                           gap_pp=val-med if val is not None and not multiple and key not in {"tce",*spac_peers.METRICS} else None,
                           tickers=[r["ticker"] for r in dated],asof_min=min(r["metric_dates"][key] for r in dated),
                           asof_max=max(r["metric_dates"][key] for r in dated),low_sample=len(series)<3))
    return output


def _peer_rows(data,ticker,case,markets,terms,graph_peers):
    from peer_passages import ALIAS
    roster={r["ticker"]:r for r in csv_rows(data/"universe.csv")}
    rows=[]
    for symbol,name,code,relation,scope,limit,other in case.get("rows",[]):
        row=dict(ticker=symbol,name=name,code=code,market=terms.get(code,{}).get("name_ko",code),relation=relation,
                 role="auxiliary" if scope=="auxiliary" else "direct",similarity_limit=limit,
                 include_in_distribution=scope=="company",scope=scope,url=case["source"],other_url=other,
                 evidence=(case.get("peer_quotes",{}).get(symbol or name) or case.get("peerQuote","")) if relation=="issuer_named" else next((m["quote"] for m in markets if m["code"]==code),""))
        rows.append(row)
    def normalized(name):
        return re.sub(r"[^a-z0-9]","",re.sub(r"\b(inc|corporation|corp|limited|ltd|plc|company)\b","",name.lower()))
    names={normalized(r["name"]) for r in rows}
    ticker_by_name={normalized(r["name"]):r["ticker"] for r in roster.values()}
    for symbol in ALIAS.keys() & roster.keys():
        for alias in ALIAS[symbol]:
            ticker_by_name.setdefault(normalized(alias),symbol)
    for p in graph_peers:
        name=p["name"]
        key=normalized(name)
        if key and key in names:
            continue
        names.add(key)
        symbol=ticker_by_name.get(key,"")
        rows.append(dict(ticker=symbol,name=name,code=p["code"],market=p.get("market") or terms.get(p["code"],{}).get("name_ko",p["code"]),
                         relation="issuer_named" if p["type"]=="direct" else "product_overlap",role="direct",
                         similarity_limit="제품 경쟁 근거를 확인했습니다. 연결 재무의 사업 비중 대조 전입니다.",
                         include_in_distribution=False,scope="product",url=p["url"],other_url=p.get("other_url",""),evidence=p.get("evidence","")))
    for row in rows:
        symbol=row["ticker"]
        row.update(metrics(data,symbol,roster.get(symbol,{}).get("cik","")) if symbol else
                   dict(metrics={},metric_dates={},metric_sources={},date="",source=""))
        row["reason"]="" if row["metrics"] else "동일 기간의 검증 재무·시세 미수집"
    return rows


def _specific_overlap(data,ticker,markets,terms,roster):
    if not (data/"filing_research.sqlite3").is_file():
        return []
    by_cik={r["cik"]:r for r in roster}
    found={}
    with open_store(data) as db:
        for m in markets:
            code=m["code"]
            if (code.count(".")<2 or code.startswith(("NQ.","SIC.","HEALTH.DRUG."))
                  or code in {"FIN.BANK.REG","FIN.BANK.REG.COMM","SOFT.APP.VERT","HEALTH.CRO.CDMO"}):
                continue
            matches=db.execute("""SELECT e.cik,e.quote,e.source_url AS url,f.filed FROM filing_evidence e JOIN filings f USING(accession)
                WHERE category='business' AND code=? AND f.active=1 AND priority=0
                ORDER BY f.filed DESC,e.cik LIMIT 40""",(code,))
            for match in matches:
                other=by_cik.get(match["cik"])
                if not other or other["ticker"]==ticker or other["ticker"] in found or not confirms_product(code,match["quote"]):
                    continue
                # Overlap between two specific offerings is a product comparison.
                # Similarity of consolidated revenues/earnings still needs review.
                found[other["ticker"]]=dict(ticker=other["ticker"],name=other["name"],code=code,market=terms[code]["name_ko"],
                    relation="product_overlap",role="auxiliary",scope="product",include_in_distribution=False,
                    evidence=m["quote"],other_quote=match["quote"],url=m["source"],other_url=match["url"],similarity_limit=
                    "양사 공시의 같은 세부 제품·서비스를 대조했습니다. 고객 지리와 연결 매출 비중은 미검증입니다.")
                if len(found)>=5:
                    break
            if len(found)>=5:
                break
    for r in found.values():
        other=next(x for x in roster if x["ticker"]==r["ticker"])
        r.update(metrics(data,r["ticker"],other["cik"]))
        r["reason"]="" if r["metrics"] else "검증 수치 수집 전"
    return list(found.values())


def unique_peer_issuers(rows,roster,aliases,issuer,control=()):
    identity={r["ticker"]:r["cik"] for r in roster if r["cik"]}
    identity.update({r["ticker"]:r["cik"] for r in aliases if identity.get(r["local_ticker"])==r["cik"]})
    local={r["ticker"] for r in roster}
    unique={}
    for r in rows:
        key=identity.get(r["ticker"]) or r.get("cik") or r["ticker"] or r["name"]
        if issuer and (key==issuer or (issuer,key) in control or (key,issuer) in control):continue
        if key not in unique:
            unique[key]=r
            continue
        old=unique[key]
        if r["ticker"] in local and old["ticker"] not in local:
            main,second=r,old
        else:
            main,second=old,r
        named=next((p for p in (main,second) if p.get("relation") in {"issuer_named","competitor_named_issuer"}),None)
        if named and main is not named:
            main.update(relation=named["relation"],role="direct",url=named["url"],evidence=named["evidence"])
        for metric in ("annual_revenue_growth","annual_operating_margin"):
            if metric in second["metrics"] and metric not in main["metrics"]:
                for field in ("metrics","metric_dates","metric_sources"):
                    if metric in second.get(field,{}):main.setdefault(field,{})[metric]=second[field][metric]
        main["other_listings"]=sorted(set(main.get("other_listings",[])+[second["ticker"]])-{main["ticker"]})
        unique[key]=main
    for parent,child in control:
        if parent in unique and child in unique:
            r=unique[parent]
            r.update(include_in_distribution=False,include_in_screened_distribution=False)
            if "연결 자회사" not in r.get("similarity_limit",""):
                r["similarity_limit"]=r.get("similarity_limit","")+" 연결 자회사도 비교 표본에 있어 모회사 배수는 제외했습니다."
    return list(unique.values())


def company_markets(db_path,ticker,cik,data):
    import research
    data=Path(data)
    with research._connection(db_path) as db:
        terms=_terms(db,data)
    graph=research.profile(db_path,ticker,cik,data_dir=data)
    review=filing_review(data,ticker,cik)
    markets=businesses(data,ticker,cik,review,terms,graph["classification"])
    return terms,graph,review,markets


def company(db_path,ticker,cik,data):
    data=Path(data)
    terms,graph,review,markets=company_markets(db_path,ticker,cik,data)
    spacs=spac_peers.eligible(data) if review.get("issuer",{}).get("sic")=="6770" else {}
    shell=spacs.get(ticker)
    matched_shell,matched_peers=spac_peers.comparison(ticker,spac_peers.periods(data)) if shell else (None,[])
    if shell:
        markets.append(dict(code="FIN.SPAC",label="합병 전 기업인수목적회사",path="금융 › 합병 전 기업인수목적회사",
            source=shell["source"],date=shell["filed"],quote=shell["quote"],weight=None,verification="sec_redemption"))
        for k,(label,unit) in spac_peers.METRICS.items():
            if shell.get(k):
                review["items"].append(dict(category="kpi",code=k,label=label,value=f"{float(shell[k]):,.2f} {unit}",
                     quote=shell["quote"],section="재무상태표",form="SEC",filed=shell["filed"],period=shell["period"],url=shell["source"]))
    if not markets:
        markets=[dict(code=m["code"],label=m["name"],path=m["path"],source=m["url"],date=m["date"],quote=m["evidence"],
                      weight=None,verification="nasdaq_broad") for m in graph["classification"] if m["level"]=="broad"]
        sic=review.get("issuer") or {}
        if sic.get("sic"):
            markets.append(dict(code="SIC."+sic["sic"],label=sic["sic_name"],path="SEC SIC › "+sic["sic_name"],weight=None,
                    source="https://data.sec.gov/submissions/CIK"+str(cik).zfill(10)+".json",
                    date=sic["checked"],quote="SEC SIC "+sic["sic"],verification="sec_sic"))
    case=pilots().get(ticker,{})
    first,last=bounds()
    peer_rows=_peer_rows(data,ticker,case,markets,terms,[p for p in graph["peers"] if first<=(p.get("date") or "")[:10]<=last])
    roster=csv_rows(data/"universe.csv")
    roles=industry_roles.comparable_rows(data,cik,terms,roster)
    if roles:
        direct=[r for r in roles if r["role"]=="direct"]
        adjacent=[r for r in roles if r["role"]=="auxiliary"]
        for r in direct+adjacent:
            when=r["date"]
            r.update(metrics(data,r["ticker"],r["cik"]))
            r.update(evidence_date=when,reason="" if r["metrics"] else "검증 수치 수집 전")
        peer_rows=peer_rows+direct+adjacent
    if shell:
        peer_rows=[]
        for p in matched_peers:
            item=dict(ticker=p["ticker"],name=p["name"],code="FIN.SPAC",market="합병 전 보통주 환매권",role="auxiliary",
                      relation="spac_redemption",scope="screened",include_in_distribution=False,include_in_screened_distribution=True,
                      url=matched_shell["source"],other_url=p["source"],evidence=matched_shell["quote"],other_quote=p["quote"],
                      similarity_limit="같은 분기의 환매 대상 보통주 장부액이 0.33~3배인 상장사입니다. 합병 만기·세금·계약상 인출액은 다를 수 있으며 실제 지급액은 추후 확정됩니다.",
                      reason="",metrics={},metric_dates={},metric_sources={},metric_units={},metric_notes={},date=p["period"],source=p["source"])
            peer_rows.append(spac_peers.attach(item,p))
    if not case:
        banks={b["ticker"]:b for b in csv_rows(data/"fdic_profiles.csv")}
        bank=banks.get(ticker)
        selected={r["ticker"] for r in peer_rows}
        for p in csv_rows(data/"fdic_peers.csv") if bank else ():
            if p["ticker"]!=ticker or p["peer"] in selected:
                continue
            other=banks[p["peer"]]
            selected.add(p["peer"])
            peer_rows.append(dict(ticker=other["ticker"],name=other["name"],code="FIN.BANK.REG",market=p["lead"],role="auxiliary",
                 relation="fdic_loan_mix",scope="screened",include_in_distribution=False,include_in_screened_distribution=True,
                 url=bank["source"],other_url=other["source"],evidence=f"{bank['bank']} · {p['lead']} {float(p['weight']):.1f}%",
                 other_quote=f"{other['bank']} · {p['lead']} {float(p['peer_weight']):.1f}%",
                 similarity_limit="동일 분기 은행법인의 주요 대출 분야·대출 구성·예금조달·자산 규모를 대조했습니다. 지주회사 연결 재무와 영업 지역은 다를 수 있습니다.",
                 reason="",**metrics(data,other["ticker"],other["cik"])))
    direct_count=sum(bool(r.get("ticker")) and r["role"]=="direct" for r in peer_rows)
    if not shell:
        from peer_screen import candidates
        seen={r["ticker"] for r in peer_rows if r["ticker"]}
        named_symbols={r["ticker"] for r in peer_rows if r.get("relation") in {"issuer_named","competitor_named_issuer"}}
        names={r["ticker"]:r for r in csv_rows(data/"exchange_peer_metrics.csv")}
        names.update({r["ticker"]:r for r in roster})
        remaining=max(3-direct_count,10-len(peer_rows))
        for c in candidates(data,cik):
            symbol=c["other_ticker"]
            reverse=c["scope"]=="competitor_named_issuer"
            named=c["scope"].startswith("issuer_named") or reverse
            if symbol not in names or (named and symbol in named_symbols) or (not named and (symbol in seen or remaining<=0)):
                continue
            seen.add(symbol)
            if named:
                named_symbols.add(symbol)
            other=names[symbol]
            same_product=c["scope"]=="same_specific_offering"
            same_trial=c["scope"]=="matched_clinical_program"
            peer_rows.append(dict(ticker=symbol,name=other["name"],code=c["phrase"] if same_product or same_trial else "",market=c["label"],
                 role="direct" if named else "auxiliary",
                 relation="competitor_named_issuer" if reverse else "issuer_named" if named else "screened_product_overlap",
                 scope="screened",include_in_distribution=False,include_in_screened_distribution=True,url=c["url"],other_url=c["other_url"],
                 evidence=c["quote"],other_quote=c["other_quote"],similarity_limit=
                 ("상대 회사가 자체 공시에서 이 회사를 경쟁사로 지목했습니다." if reverse else
                 "발행사 공시에 지명된 상장사입니다. 비교사 연차 재무는 확인했고 제품별 매출 비중은 미확인입니다." if c["scope"]=="issuer_named_external" else
                 "발행사의 경쟁사 명시와 상대 회사 사업 설명을 확인했습니다. 연결 실적 비교는 사업 비중·지역·회계 차이를 고려해야 합니다." if named else
                 "양사 공시에 적응증과 보고된 임상 단계가 일치합니다. 약물 기전·환자군·개발 권리·후속 결과·승인 여부에 따라 가치가 달라집니다." if same_trial else
                 "두 공시의 판매 품목을 동일 세부 업종에서 확인했습니다. 연결 매출 비중·영업지역·제품세대는 별도 검토 대상입니다." if same_product else
                 "양사 사업 설명에서 구체적 제품·고객 표현과 업종이 일치합니다. 그룹 매출 비중·지역·회계 차이의 별도 검토가 필요합니다."),
                 reason="",**metrics(data,symbol,other["cik"])))
            if not named:
                remaining-=1
    if not peer_rows and not shell:
        peer_rows=_specific_overlap(data,ticker,markets,terms,roster)
    peer_rows=unique_peer_issuers(peer_rows,roster,csv_rows(data/"peer_listing_aliases.csv"),cik,industry_roles.control_pairs(data))
    issuer=metrics(data,ticker,cik)
    if shell:
        for part in ("metrics","metric_dates","metric_sources"):
            issuer[part].clear()
        spac_peers.attach(issuer,matched_shell)
    from peer_valuation import last_session,on_session
    session=last_session(data,ticker)
    if session:
        on_session(issuer,data,ticker,cik,session)
        companies={r["ticker"]:r["cik"] for r in roster}
        for r in peer_rows:
            on_session(r,data,r["ticker"],r.get("cik") or companies.get(r["ticker"],""),session)
        if shell:
            same_period={r["ticker"]:r for r in (matched_shell,*matched_peers)}
            for s,point in [(ticker,issuer),*((r["ticker"],r) for r in peer_rows)]:
                for k in ("per","pbr","psr","roic","operating_margin","annual_operating_margin","annual_revenue_growth"):
                    for part in ("metrics","metric_dates","metric_sources"):
                        point[part].pop(k,None)
                spac_peers.quoted(point,same_period[s],data,s,session)
        for observed in (issuer,*peer_rows):
            if observed.get("metric_notes",{}).get("psr"):
                for k in ("metrics","metric_dates","metric_sources"):
                    observed[k].pop("psr",None)
    local_symbols={r["ticker"] for r in roster}
    for r in peer_rows:r["local"]=r["ticker"] in local_symbols
    for r in csv_rows(data/"sector_kpis.csv"):
        if r["ticker"]==ticker and r["metric"] in issuer.get("metrics",{}):
            review["items"].append(dict(category="kpi",code=r["metric"],label=r["basis"],value=f"{float(r['value']):,g} {r['unit']}",
                                   quote=r["basis"],section="사업 운영 지표",form="발행사 자료",filed="",period=r["period"],url=r["source"]))
    comparison=dict(scope="공시 제품·서비스 기준",asof=session or issuer["date"],valuation_session=session,rows=peer_rows,issuer=issuer,
                    distribution=distribution(peer_rows,issuer),method="해당 회사를 제외한 비교 기업의 연결 재무를 집계합니다. 주가 배수는 같은 거래일 종가를 사용합니다. 최근 12개월 영업이익률·ROIC 등 분기 갱신 지표는 결산일 차이 125일 이내, 연간 지표는 400일 이내로 맞춥니다.")
    screened=[dict(r,include_in_distribution=True) for r in peer_rows if r.get("include_in_screened_distribution")]
    comparison["screened_distribution"]=distribution(screened,issuer)
    if shell:
        comparison["comparison_period"]=matched_shell["period"]
        comparison["method"]="환매권 장부액이 유사한 보통주를 같은 분기로 대조합니다. "+matched_shell["period"]+" 기준 표본이며, 발행사 최근 검증 분기는 "+shell["period"]+"입니다."
    usable={r["ticker"] for r in peer_rows if r["ticker"] and r["scope"] not in {"private","auxiliary"} and r["metrics"]}
    comparison["coverage"]={"direct":sum(r["role"]=="direct" for r in peer_rows),"screened":len(screened),
        "comparable":sum(bool(r["include_in_distribution"]) for r in peer_rows),
        "with_metrics":sum(bool(r["metrics"]) for r in peer_rows),
        "listed_with_metrics":len(usable),"three_in_one_verified_metric":any(d["n"]>=3 for d in comparison["distribution"]),
        "three_in_one_screened_metric":any(d["n"]>=3 for d in comparison["screened_distribution"]),
        "status":"at_least_three" if len(usable)>=3 else "fewer_than_three"}
    verified=[m for m in markets if m["code"].split(".")[0] not in {"NQ","SIC"} and m.get("source")]
    issuer=next((r for r in roster if r["ticker"]==ticker),dict(ticker=ticker,cik=cik))
    check=classification_review.status(issuer,max(verified,key=lambda r:r.get("date") or "",default=None),
                                       classification_review.notes(data).get(cik or ticker))
    changes=classification_review.business_changes(data,cik)
    from sector_watch import for_company
    return dict(businesses=markets,classification_review=check,filing_business_changes=changes,classification_history=classification_review.history(data,cik),
                filing_review=review,peer_comparison=comparison,summary=case.get("summary",graph.get("summary","")),
                **for_company(data,ticker,cik,markets))


def sic_term(sic,name):
    source="https://www.sec.gov/search-filings/standard-industrial-classification-sic-code-list"
    if not sic:
        return dict(code="SIC",parent="",name_ko="SEC 표준산업분류",name_en="SEC Standard Industrial Classification",
                path="SEC 표준산업분류",definition="EDGAR 발행사에 부여한 네 자리 표준산업분류",
                inclusion="SEC 제출자료의 SIC 코드",exclusion="제품별 매출 비중 및 경쟁 관계",examples="SEC SIC 3674",basis=source)
    return dict(code="SIC."+sic,parent="SIC",name_ko=name,name_en=name,path="SEC 표준산업분류 › "+name,
                definition=name,inclusion="EDGAR 등록 SIC "+sic,exclusion="공급 제품이나 고객군에 대한 직접 검증",examples="",basis=source)


@lru_cache(maxsize=4)
def _membership(db_path,data_dir,bucket):
    import research
    data=Path(data_dir)
    roster=csv_rows(data/"universe.csv")
    by_id=defaultdict(list)
    for r in roster:
        by_id[r["cik"] or r["ticker"]].append(r)
    result=defaultdict(dict)
    exits={(r["code"],r["cik"]):r["date"] for r in csv_rows(data/"operating_exits.csv")}
    first,last=bounds()
    def add(code,cik,url,asof,level,quote=""):
        if level not in {"broad","sec_sic"} and not first<=(asof or "")[:10]<=last:return
        if (code,cik) in exits and (asof or "")<=exits[code,cik]:return
        for s in by_id.get(cik,()):
            result[code][s["ticker"]]=dict(ticker=s["ticker"],name=s["name"],cik=s["cik"],source=url,date=asof,level=level,quote=quote)
    with research._connection(db_path) as db:
        terms=_terms(db,data)
        for r in db.execute("SELECT code,issuer,source,asof FROM rg_baseline"):
            add(*r,"broad")
        for r in db.execute("SELECT code,issuer,url,asof,quote FROM rg_market"):
            add(*r[:4],"deep",r[4])
    if (data/"filing_research.sqlite3").is_file():
        with open_store(data) as db:
            terms["SIC"]=sic_term("","")
            for r in db.execute("SELECT cik,sic,sic_name,checked FROM issuers WHERE sic!='' AND sic_name!=''"):
                code="SIC."+r["sic"]
                if code not in terms:
                    terms[code]=sic_term(r["sic"],r["sic_name"])
                add(code,r["cik"],"https://data.sec.gov/submissions/CIK"+r["cik"].zfill(10)+".json",r["checked"],"sec_sic")
            for r in db.execute("""SELECT e.code,e.cik,e.source_url AS url,f.filed,e.quote FROM filing_evidence e JOIN filings f USING(accession)
                    WHERE e.category='business' AND f.active=1 ORDER BY f.filed"""):
                if confirms_product(r["code"],r["quote"]):
                    add(*r[:4],"filing_rule",r["quote"])
            for r in clinical_markets.rows(db):
                add(r["code"],r["cik"],r["url"],r["filed"],"filing_program",r["quote"])
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='disclosed_segments'").fetchone():
                for r in db.execute("SELECT code,cik,url,date,quote FROM disclosed_segments"):
                    add(*r[:4],"reported_revenue",r[4])
    symbols={r["ticker"]:r["cik"] for r in roster}
    for ticker,case in pilots().items():
        for code,quote,*_ in case["units"]:
            add(code,symbols.get(ticker,""),case["source"],case["date"],"deep",quote)
    for r in csv_rows(data/"fdic_bank_review.csv"):
        add("FIN.BANK.REG",symbols.get(r["ticker"]) or r["ticker"],r["identity_source"],r["period"],"fdic")
    for b in csv_rows(data/"fdic_profiles.csv"):
        for code,quote in bank_portfolio(b):
            add(code,b["cik"] or b["ticker"],b["source"],b["period"],"fdic",quote)
    for s in spac_peers.eligible(data).values():
        add("FIN.SPAC",s["cik"],s["source"],s["period"],"sec_redemption",s["quote"])
    for cik,rows in industry_roles.by_issuer(data).items():
        for role in rows:
            code=role["code"]
            if code not in terms:continue
            evidence=industry_roles.public(role,terms)
            for s in by_id.get(cik,()):
                row=result[code].setdefault(s["ticker"],dict(ticker=s["ticker"],name=s["name"],cik=cik))
                row.setdefault("roles",[]).append(evidence)
                if "relation" not in row or row["relation"]=="project" or evidence["relation"]=="direct":
                    row.update(source=role["source"],date=role["date"],level="issuer_offering",relation=evidence["relation"])
    # Parent nodes include descendant issuers, deduplicating shared markets.
    for code in sorted(terms,key=lambda k:terms[k]["path"].count(" › "),reverse=True):
        parent=terms[code]["parent"]
        if parent:
            for symbol,r in result[code].items():
                target=result[parent].setdefault(symbol,dict(r))
                if r.get("roles"):
                    evidence={(v["code"],v["source"],v["detail"]):v for v in target.get("roles",())}
                    evidence.update({(v["code"],v["source"],v["detail"]):v for v in r["roles"]})
                    target["roles"]=list(evidence.values())
                    target["relation"]=min((v["relation"] for v in evidence.values()),key=("direct","contracted","project").index)
    return terms,result


def directory(db_path,data_dir):
    terms,members=_membership(str(db_path),str(data_dir),int(time.monotonic()//45))
    industries=[dict(**r,name=r["name_ko"],member_count=len(members[r["code"]]),
                verified_count=len({s["cik"] or s["ticker"] for s in members[r["code"]].values() if s["level"] not in ("broad","sec_sic") or s.get("roles")}),
                level="broad" if r["code"].startswith(("NQ","SIC")) else "product")
                for r in terms.values()]
    parents={r["parent"] for r in industries}
    return dict(industries=industries,coverage={"definitions":len(industries),"with_members":sum(bool(r["member_count"]) for r in industries),
                "occupied_leaf_markets":sum(r["level"]=="product" and r["code"] not in parents and bool(r["verified_count"]) for r in industries),
                "product_issuers":len({v["cik"] or v["ticker"] for k,rows in members.items() if not k.startswith(("NQ","SIC")) for v in rows.values()})})


def issuer_reviews(db_path,data_dir):
    data=Path(data_dir)
    terms,members=_membership(str(db_path),str(data),int(time.monotonic()//45))
    proofs={}
    for code,rows in members.items():
        if code not in terms or code.split(".")[0] in {"NQ","SIC"}:continue
        for r in rows.values():
            cik=r["cik"] or r["ticker"]
            if r.get("source") and (cik not in proofs or (r.get("date") or "")>(proofs[cik].get("date") or "")):proofs[cik]=r
    roster={r["cik"] or r["ticker"]:r for r in reversed(csv_rows(data/"universe.csv"))}
    notes=classification_review.notes(data)
    return {k:classification_review.status(r,proofs.get(k),notes.get(k)) for k,r in roster.items()}


def classification_audit(db_path,data_dir):
    terms,members=_membership(str(db_path),str(data_dir),int(time.monotonic()//45))
    by_symbol=defaultdict(dict)
    for code,rows in members.items():
        if code in terms:
            for ticker,r in rows.items():by_symbol[ticker][code]=r
    reviews=issuer_reviews(db_path,data_dir)
    for company in csv_rows(Path(data_dir)/"universe.csv"):
        review=reviews[company["cik"] or company["ticker"]]
        entries=by_symbol[company["ticker"]]
        parents={terms[k]["parent"] for k in entries}
        leaves=[(k,r) for k,r in entries.items() if k not in parents]
        deep=[(k,r) for k,r in leaves if k.split(".")[0] not in {"NQ","SIC"}]
        for code,r in deep or leaves or [("",{})]:
            for role in r.get("roles") or [{}]:
                yield dict(**{k:company[k] for k in ("ticker","name","cik")},status=review["label"],review_state=review["state"],review_reason=review["reason"],review_source=review["source"],
                     code=code,path=terms.get(code,{}).get("path",""),role=role.get("stage",""),scope=role.get("scope",""),
                     evidence=role.get("quote") or r.get("quote",""),source=role.get("source") or r.get("source",""),date=role.get("date") or r.get("date",""))


def coverage(db_path,data_dir):
    data=Path(data_dir)
    result={}
    screened={}
    links=defaultdict(set)
    active=csv_rows(data/"universe.csv")
    if (data/"filing_research.sqlite3").exists():
        with open_store(data) as db:
            db.execute("CREATE TEMP TABLE coverage_roster(cik TEXT PRIMARY KEY)")
            db.executemany("INSERT OR IGNORE INTO coverage_roster VALUES(?)",((r["cik"],) for r in active if r["cik"]))
            result["indexed_issuers"]=db.execute("SELECT count(*) FROM issuers JOIN coverage_roster USING(cik)").fetchone()[0]
            result["annual_body_reviewed"],result["filings_indexed"],result["filings_reviewed"]=db.execute("""
                SELECT count(DISTINCT CASE WHEN priority=0 AND status='reviewed' THEN cik END),
                       count(*),count(CASE WHEN status='reviewed' THEN 1 END)
                FROM filings JOIN coverage_roster USING(cik) WHERE active=1""").fetchone()
            result["exhibits_reviewed"]=db.execute("""SELECT count(*) FROM reviewed_exhibits x JOIN filings f USING(accession)
                      JOIN coverage_roster a ON a.cik=f.cik WHERE f.active=1 AND x.status='reviewed'""").fetchone()[0]
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='screen_meta'").fetchone():
                screened={k:int(v) if str(v).isdigit() else v for k,v in db.execute("SELECT key,value FROM screen_meta")}
                for key,symbol in db.execute("SELECT cik,other_ticker FROM screened_peers"):
                    links[key].add(symbol)
    result.update(screened)
    pilot_cases=pilots()
    result["fdic_banks"]=len(csv_rows(data/"fdic_bank_review.csv"))
    result["pilot_issuers"]=len(pilot_cases)
    result["pilots_with_three_listed_product_peers"]=sum(sum(r[4]!="private" for r in p["rows"])>=3 for p in pilot_cases.values())
    result["pilots_with_three_consolidated_comparables"]=sum(sum(r[4]=="company" for r in p["rows"])>=3 for p in pilot_cases.values())
    observations=defaultdict(set)
    for filename in ("industry_metrics.csv","peer_financials.csv","global_peer_financials.csv","sector_kpis.csv","exchange_peer_metrics.csv"):
        for point in csv_rows(data/filename):
            when=point.get("period") or point.get("date")
            if not when or (date.today()-date.fromisoformat(when)).days>800:
                continue
            observations[point["ticker"]].update(k for k in ("per","pbr","psr","annual_operating_margin","annual_revenue_growth","operating_margin","roic") if point.get(k))
            if point.get("metric") and point.get("value"):
                observations[point["ticker"]].add(point["metric"])
    roster={r["ticker"]:r["cik"] or r["ticker"] for r in active}
    for cik,symbols in industry_roles.direct_peer_links(data,active).items():
        links[cik].update(symbols)
    for b in csv_rows(data/"fdic_profiles.csv"):
        observations[b["ticker"]].update(k for k in BANK_RATIOS if b[k])
    shell_history=spac_peers.periods(data)
    shells=spac_peers.latest_by_ticker(shell_history)
    result["spac_verified_issuers"]=len(shells)
    shell_links={t:[p["ticker"] for p in spac_peers.comparison(t,shell_history)[1]] for t in shells}
    result["spac_three_redemption_comparables"]=sum(len(peers)>=3 for peers in shell_links.values())
    for t,s in shells.items():
        observations[t].update(k for k in spac_peers.METRICS if s.get(k))
        links[s["cik"]]=set(shell_links[t])
    for p in csv_rows(data/"fdic_peers.csv"):
        if p["ticker"] not in pilot_cases:
            links[roster.get(p["ticker"],p["ticker"])].add(p["peer"])
    for ticker,p in pilot_cases.items():
        links[roster.get(ticker,ticker)].update(r[0] for r in p["rows"] if r[0] and r[4] not in {"private","auxiliary"})
    ids={r["ticker"]:r["cik"] for r in csv_rows(data/"exchange_peer_metrics.csv") if r["cik"]}
    ids.update(roster)
    for r in csv_rows(data/"peer_listing_aliases.csv"):
        if ids.get(r["local_ticker"])==r["cik"]:ids[r["ticker"]]=r["cik"]
    control=industry_roles.control_pairs(data)
    def independent(peers,issuer):
        companies={ids.get(s,s) for s in peers if s}
        exclude={issuer}|{p for p,c in control if c in companies or c==issuer}|{c for p,c in control if p==issuer}
        return len(companies-exclude)
    pilot_metrics=sum(sum(bool(observations[r[0]]) for r in c["rows"] if r[0] and r[4] not in {"private","auxiliary"})>=3 for c in pilot_cases.values())
    result["pilots_three_listed_with_metrics"]=pilot_metrics
    result["at_least_three_listed_with_metrics"]=sum(independent((s for s in peers if observations[s]),cik)>=3 for cik,peers in links.items())
    shell_ids={s["cik"] for s in shells.values()}
    result["at_least_three_listed_product_peers"]=sum(independent(peers,cik)>=3 for cik,peers in links.items() if cik not in shell_ids)
    result["at_least_three_listed_structural_or_product_peers"]=sum(independent(peers,cik)>=3 for cik,peers in links.items())
    result["fdic_mapped_issuers"]=len(csv_rows(data/"fdic_profiles.csv"))
    result["fdic_portfolio_matches"]=len(csv_rows(data/"fdic_peers.csv"))
    result["roster_issuers"]=len(set(roster.values()))
    result["peer_coverage_method"]="양사의 공시 사업자료와 발행사가 명시한 경쟁사, 같은 분기의 은행 여신 구성·SPAC 환매구조를 대조한 후보 중 원문 재무 수치가 있는 상장사 수입니다. 거래일이 같은 주가배수 표본은 각 종목에 따로 표시합니다."
    return result


def industry(db_path,code,data_dir):
    data=Path(data_dir)
    terms,members=_membership(str(db_path),str(data),int(time.monotonic()//45))
    if code not in terms:
        return None
    rows=sorted(members[code].values(),key=lambda r:r["ticker"])
    # Read archived precomputed fundamentals; sibling share classes count once.
    unique={r["cik"] or r["ticker"]:r for r in reversed(rows)}
    parents={p for p,c in industry_roles.control_pairs(data) if c in unique}
    comparisons=[]
    from diligence_financials import distribution_index
    session,index=distribution_index(data)
    if not session:
        index={r["ticker"]:r for r in csv_rows(data/"industry_metrics.csv")}
    banks={b["ticker"]:b for b in csv_rows(data/"fdic_profiles.csv")}
    shells=spac_peers.eligible(data)
    for cik,r in unique.items():
        if cik in parents:continue
        obs=index.get(r["ticker"],{})
        fields={k:float(obs[k]) for k in ("per","pbr","psr","operating_margin","roic") if obs.get(k) not in (None,"")
                and (k not in {"per","pbr","psr"} or obs.get("price_date")) and (not obs.get("cik") or obs["cik"]==cik)}
        dates={k:obs.get("price_date","") if k in {"per","pbr","psr"} else obs["date"] for k in fields}
        if r["ticker"] in banks:
            b=banks[r["ticker"]]
            for k in BANK_RATIOS:
                if b.get(k):
                    fields[k]=float(b[k])
                    dates[k]=b["period"]
        if r["ticker"] in shells:
            s=shells[r["ticker"]]
            fields={k:float(s[k]) for k in spac_peers.METRICS if s.get(k)}
            dates={k:s["period"] for k in fields}
        comparisons.append(dict(ticker=r["ticker"],metrics=fields,metric_dates=dates))
    from sector_watch import for_industry
    return dict(code=code,name=terms[code]["name_ko"],path=terms[code]["path"],members=rows,distribution=distribution(comparisons),
                **for_industry(data,code,terms[code],rows),
                definition=terms[code],coverage={"securities":len(rows),"issuers":len(unique),"with_metrics":sum(bool(r["metrics"]) for r in comparisons)},
                method=(f"{session} 종가와 그 전에 공개된 실적으로 검산한 종목만 포함합니다. 발행사별 한 번 집계합니다." if session
                        else "발행사별 한 번씩 집계합니다. 업종의 주가배수는 분기 말 스냅샷에 기록된 종가일이 같은 관측값끼리 집계합니다."))
