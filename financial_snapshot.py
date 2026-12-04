"""Access precomputed SEC quarterly CSVs when a newer issuer pack is pending."""
import csv
import io
import json
import re
import sqlite3
import zipfile
from contextlib import closing, nullcontext
from datetime import date
from functools import lru_cache
from pathlib import Path


_worker_archives=None


def enable_archive_reuse():
    # Keep central directories open only in short-lived batch workers.
    global _worker_archives
    _worker_archives={}


def reference_archive(path):
    if _worker_archives is None:
        return zipfile.ZipFile(path)
    path=Path(path)
    if path not in _worker_archives:
        _worker_archives[path]=zipfile.ZipFile(path)
    return nullcontext(_worker_archives[path])


@lru_cache(maxsize=2)
def _manifest(path,mtime):
    with zipfile.ZipFile(path) as archive:
        return json.loads(archive.read("manifest.json"))


def latest_periodic_filing(data_dir, cik, cutoff):
    from filing_window import NAME
    path = Path(data_dir) / NAME
    if not cik or not path.is_file():
        return {}
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        issuer=str(cik).lstrip("0")
        row = db.execute("""SELECT period,filed,url FROM filings WHERE issuer=? AND period!=''
            AND period<=filed AND filed<=? AND form IN ('10-K','10-Q','20-F','40-F')
            ORDER BY period DESC,filed DESC LIMIT 1""", (issuer,cutoff)).fetchone()
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='exhibits'").fetchone():
            for interim in db.execute("""SELECT f.period,f.filed,e.url,e.label FROM filings f JOIN exhibits e USING(issuer,accession)
                WHERE f.issuer=? AND f.form IN ('6-K','6-K/A') AND f.period>? AND f.period<f.filed AND f.filed<=?
                ORDER BY f.period DESC,f.filed DESC""",(issuer,row["period"] if row else "",cutoff)):
                label=interim["label"] or ""
                if not re.search(r"\b(?:financial statements|financial results|earnings (?:release|results))\b",label,re.I):continue
                if re.search(r"\b(?:presentation|carve.out|subsidiary|pro forma|revenue only|monthly sales)\b",label,re.I):continue
                matches=re.findall(r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+20\d\d\b",label,re.I)
                from datetime import datetime
                periods={datetime.strptime(s.replace(",",""),"%B %d %Y").date().isoformat() for s in matches}
                if interim["period"] in periods or (not periods and re.search(r"\b(?:quarter|half.year|interim)\b",label,re.I) and interim["period"][-2:] in {"28","29","30","31"}):
                    return {k:interim[k] for k in ("period","filed","url")}
    return dict(row) if row else {}


def valuation_facts(cik,data_dir):
    """Read the same dated filings for the issuer chart and peer comparison."""
    from market_data import _csv
    from fiscal_periods import headers
    from forecast import _labels
    from shareholder import filed_rows
    from shareholder_eps import restrict_predecessor
    from statement_revenue import observations
    from sec_bulk import read as bulk_facts
    base=Path(data_dir)
    key=str(cik or "").lstrip("0")
    if not key:
        return [],{}
    year_ends=set(_labels(key,base)) | {r["end"] for r in headers(key,base) if r["precision"]=="day"}
    folder=base/key
    rows=_csv(folder/"facts.csv")+_csv(folder/"supplemental_facts.csv")+observations(base,key)+bulk_facts(base,key)
    rows.extend(r for r in filed_rows(key,base) if r["metric"]=="cash_income")
    path=base/"financials_10y.zip"
    index=_manifest(path,path.stat().st_mtime_ns).get("issuers",{}).get(key,{}) if path.is_file() else {}
    if index:
        with reference_archive(path) as archive, archive.open(key+"/facts.csv") as member:
            rows.extend(csv.DictReader(io.TextIOWrapper(member,encoding="utf-8-sig")))
    # Local corrections win ties with an archived copy of the same observation.
    unique={}
    for r in rows:
        identity=(r["metric"],r["start"],r["end"],r["filed"],r["currency"],r["priority"])
        if identity not in unique:
            if r["start"] and r["metric"] in {"cash_income","income","revenue"}:
                r={**r,"fiscal_year_end":r["end"] in year_ends}
            unique[identity]=r
    result=restrict_predecessor(list(unique.values()),key,base)
    if result:
        index = _latest_metadata(result,index)
    return result,index


def _latest_metadata(rows,index):
    dated=[r for r in rows if r["metric"] in {"revenue","operating_income","income"} and r["start"]]
    if not dated:
        return index
    return {**index,"last_period":max(index.get("last_period",""),max(r["end"] for r in dated)),
            "last_filed":max(index.get("last_filed",""),max(r["filed"] for r in dated))}


def reported_results(facts):
    """Keep the filing's actual duration and currency when a quarterly series is unavailable."""
    flows={"revenue":"매출","operating_income":"영업이익","income":"순이익","reported_profit":"연결 당기순손익"}
    balances={"equity":"지배기업 자본","total_equity":"총자본","cash":"현금 및 현금성 자산","liabilities":"부채",
              "current_liabilities":"유동부채","other_current":"기타 유동부채","shares":"공시 보통주 발행주식수","preferred":"우선주 자본"}
    dated=[r for r in facts if r.get("start") and r["metric"] in flows]
    labels=flows if dated else balances
    candidates=dated if dated else [r for r in facts if not r.get("start") and r["metric"] in balances]
    selected={}
    for r in candidates:
        if not r.get("source") or not r.get("filed") or not r.get("end"):
            continue
        key=(r["end"],r.get("start",""),r["currency"],r["metric"])
        prior=selected.get(key)
        if prior is None or (r["filed"],-int(r["priority"]))>(prior["filed"],-int(prior["priority"])):
            selected[key]=r
    periods=sorted({k[:3] for k in selected},reverse=True)[:5]
    result=[]
    for end,start,currency in periods:
        span=(date.fromisoformat(end)-date.fromisoformat(start)).days+1 if start else 0
        frequency="연간" if 345<=span<=380 else "반기" if 160<=span<=200 else "누적 9개월" if 250<=span<=288 else "공시기간" if start else "기준일"
        for metric,label in labels.items():
            r=selected.get((end,start,currency,metric))
            if r:
                if metric=="income":
                    label={"0":"보통주 귀속 순이익","1":"지배기업 귀속 순이익","2":"지배기업 귀속 순이익"}.get(str(r["priority"]),label)
                result.append(dict(start=start,end=end,frequency=frequency,label=label,value=float(r["value"]),
                                   currency=currency,source=r["source"],filed=r["filed"]))
    return result


@lru_cache(maxsize=4)
def _source_index(path,mtime):
    with path.open(encoding="utf-8-sig",newline="") as source:
        return {r["cik"]:r["status"] for r in csv.DictReader(source)}


def disclosure_availability(data,ticker,cik):
    from market_data import _csv
    data=Path(data)
    bank=next((r for r in _csv(data/"fdic_bank_review.csv") if r["ticker"]==ticker),None)
    if bank:
        period=bank["period"]
        amounts=[]
        for key,label in (("assets_usd_thousands","총자산"),("deposits_usd_thousands","예수금"),
                          ("equity_usd_thousands","자본총계"),("net_income_ytd_usd_thousands","연초 이후 순이익")):
            if bank.get(key):
                ytd=key=="net_income_ytd_usd_thousands"
                amounts.append(dict(start=period[:4]+"-01-01" if ytd else "",end=period,frequency="연초 누적" if ytd else "기준일",
                               label=label,value=float(bank[key])*1000,currency="USD",source=bank["source"],filed=""))
        return amounts,dict(status="fdic",message="FDIC 분기 Call Report에 공시된 은행 재무입니다.",
                            source=bank["source"],source_label="FDIC 원문")
    path=data/"sec_companyfacts"/"coverage.csv"
    status=_source_index(path,path.stat().st_mtime_ns).get(str(cik)) if cik and path.is_file() else None
    messages={"absent_from_sec_bulk":"SEC에서 이 발행사의 표준 XBRL 재무 데이터를 제공하지 않습니다.",
              "no_supported_facts":"SEC XBRL에 현재 재무 표에 표시할 수 있는 정기·수시 공시 항목이 없습니다.",
              "issuer_id_unverified":"SEC 자료에서 해당 발행사의 재무 항목을 확인 중입니다."}
    message=messages.get(status,"SEC 재무 원자료 수집 대기 중입니다." if cik else "거래소 상장 목록에서 발행사의 재무 공시 경로를 확인 중입니다.")
    return [],dict(status=status or "pending",message=message,
                   source=f"https://www.sec.gov/edgar/browse/?CIK={int(cik)}&owner=exclude" if cik else "",
                   source_label="SEC EDGAR 공시")


def historical(ticker,cik,data_dir,prices,meta,supplemental=()):
    from market_data import _stored_quarters, financial_rows
    from sec_bulk import read as bulk_facts
    path=Path(data_dir)/"financials_10y.zip"
    key=str(cik or "").lstrip("0")
    bulk=bulk_facts(data_dir,key) if key else []
    if bulk:
        supplemental=[*supplemental,*bulk]
    index=_manifest(path,path.stat().st_mtime_ns).get("issuers",{}).get(key) if path.is_file() else None
    if not index:
        result=financial_rows(supplemental,prices,meta) if supplemental else []
        if result and bulk:
            meta["financials_through"]=result[-1]["date"]
            meta["financials_source"]="https://data.sec.gov/api/xbrl/companyfacts/CIK"+key.zfill(10)+".json"
            if not meta.get("updated_at"):
                meta["updated_at"]=max(r["filed"] for r in bulk)
        return result
    if bulk:
        index=_latest_metadata(bulk,index)
    meta["financials_through"]=index["last_period"]
    meta["financials_source"]="https://data.sec.gov/api/xbrl/companyfacts/CIK"+key.zfill(10)+".json"
    if not meta.get("updated_at"):
        meta["updated_at"]=index["last_filed"]
    with zipfile.ZipFile(path) as archive:
        def read(filename):
            with archive.open(key+"/"+filename) as f:
                return list(csv.DictReader(io.TextIOWrapper(f,encoding="utf-8")))
        if prices.get("history") or supplemental:
            # A local correction on the same filing date takes precedence over the bundled record.
            result=financial_rows(list(supplemental)+read("facts.csv"),prices,{**index,**meta})
            if result:
                meta["financials_through"]=result[-1]["date"]
            return result
        return _stored_quarters(read("fundamentals.csv"))
