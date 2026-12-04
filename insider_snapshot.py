"""Read the bundled SEC ownership snapshot; layer newer EDGAR filings on top."""
import csv
import io
import json
import re
import sqlite3
import zipfile
from datetime import date,datetime,timedelta,timezone
from functools import lru_cache
from pathlib import Path
from filing_window import bounds as window

TRANSACTION_LABELS = {
    "P":"매수 (장내·장외)", "S":"매도 (장내·장외)", "A":"보상·기타 취득", "D":"발행사에 처분",
    "F":"행사가·세금 정산", "M":"행사·전환", "G":"증여", "C":"전환", "X":"행사", "J":"기타 거래",
}


def reconcile(reports,since=""):
    """Keep unrelated original lots when a Form 4/A replaces a single transaction."""
    originals={}
    unresolved=0
    effective=[]
    ordered=sorted(reports,key=lambda r:(r["filed"],r["form"].endswith("/A"),r["accession"]))
    for report in ordered:
        rows=[dict({"review_state":"확인"},**r) for r in report["rows"]]
        owner=tuple(sorted(report["owner_ids"]))
        if not report["form"].endswith("/A"):
            originals.setdefault((owner,report["filed"]),[]).append(rows)
            effective.extend(rows)
            continue
        previous=originals.get((owner,report["original"]),[])
        if len(previous)!=1 or not rows:
            unresolved+=int(report["filed"]>=since)
            for r in [*rows,*(r for group in previous for r in group)]:
                if r["review_state"]!="대체됨":r["review_state"]="정정 확인 필요"
            effective.extend(rows)
            continue
        amended_lots=[]
        for row in rows:
            key=("date","security","kind","code","direct_indirect")
            matches=[r for r in previous[0] if r["review_state"]!="대체됨" and all(r.get(k)==row.get(k) for k in key)]
            if len(matches)>1:
                exact=[r for r in matches if r.get("shares")==row.get("shares") and r.get("price")==row.get("price")]
                if len(exact)==1:matches=exact
            if len(matches)==1:
                matches[0]["review_state"]="대체됨"
            else:
                unresolved+=int(report["filed"]>=since)
                row["review_state"]="정정 확인 필요"
                for r in matches or previous[0]:
                    if r["review_state"]!="대체됨":r["review_state"]="정정 확인 필요"
            amended_lots.append(row)
        previous[0].extend(amended_lots)
        effective.extend(rows)
    return [r for r in effective if r["review_state"]!="대체됨"],unresolved


def record_ownership(data_dir,cik,filing,raw,*,parsed=None):
    from market_data import parse_form4
    if filing["form"] not in ("4","4/A","5","5/A"):return
    if not re.fullmatch(r"\d{10}-\d{2}-\d{6}",filing["accession"]):raise ValueError("소유권 공시 식별자 불일치")
    parsed=parsed if parsed is not None else parse_form4(raw,filing,all_transactions=True)
    if not parsed["issuer"] or parsed["issuer"]!=str(cik).lstrip("0"):raise ValueError("소유권 보고서 발행사 불일치")
    path=Path(data_dir)/"insider_live.sqlite3"
    with sqlite3.connect(path,timeout=20) as db:
        db.execute("CREATE TABLE IF NOT EXISTS reports(cik TEXT, accession TEXT, filed TEXT, payload TEXT, PRIMARY KEY(cik,accession))")
        db.execute("INSERT OR REPLACE INTO reports VALUES (?,?,?,?)",(str(cik),filing["accession"],filing["date"],json.dumps({**parsed,"accession":filing["accession"]},ensure_ascii=False)))
    return parsed


def activity(cik,data_dir,asof=None,limit=100,offset=0):
    start,end=window(asof)
    result=dict(rows=[],total=0,purchases=None,period_start=start,period_end=end,period_basis="공시 제출일",through=None,status="검토 대기",unresolved_amendments=0)
    offset=max(0,int(offset));limit=max(0,min(int(limit),1000))
    live=Path(data_dir)/"insider_live.sqlite3"
    live_rows=[]
    if cik and live.is_file():
        with sqlite3.connect(live.resolve().as_uri()+"?mode=ro",uri=True) as additional:
            live_rows=additional.execute("SELECT accession,payload FROM reports WHERE cik=? AND filed BETWEEN ? AND ?",(str(cik),start,end)).fetchall()
    def live_only():
        if not live_rows:return result
        reports=[json.loads(payload) for _,payload in live_rows]
        rows,pending=reconcile(reports,start)
        rows=sorted((r for r in rows if r["date"]<=end),key=lambda r:(r["date"],r["filed"],r["accession"]),reverse=True)
        buys=[r for r in rows if r["code"]=="P" and r["review_state"]=="확인"]
        for row in rows:row["label"]=TRANSACTION_LABELS.get(row["code"],row["code"])
        return dict(result,rows=rows[offset:offset+limit],total=len(rows),purchases=len(buys) or None,
                    observed_nonderivative_purchases=sum(r["kind"]=="nonderiv" for r in buys),
                    observed_derivative_purchases=sum(r["kind"]=="deriv" for r in buys),
                    last_filing=max(r["filed"] for r in reports),unresolved_amendments=pending,
                    status="정정 확인 필요" if pending else "후속 원문 확인 · 과거 공시 대조 중",source_scope="SEC Form 4·5 및 정정 공시")
    path=Path(data_dir)/"insider_activity.sqlite3"
    if not cik or not path.is_file():return live_only()
    with sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True) as db:
        db.row_factory=sqlite3.Row
        issuer=db.execute("SELECT * FROM coverage WHERE cik=?",(str(cik),)).fetchone()
        if issuer is None:return live_only()
        # Point-in-time requests before the snapshot need the original pre-amendment lots.
        if end < issuer["last_filing"]:
            result["status"]="과거 기준일 정정 이력 대조 대기"
            return result
        args=(str(cik),start,end,end)
        extra=[]
        live_ids={acc for acc,_ in live_rows}
        for acc,payload in live_rows:
            if not db.execute("SELECT 1 FROM forms WHERE accession=?",(acc,)).fetchone():
                extra.append(json.loads(payload))
        clause=" FROM trades t JOIN forms f USING(accession) WHERE t.cik=? AND f.filed BETWEEN ? AND ? AND t.date<=?"
        through=issuer["through"]
        checked=issuer["registry_checked"] if "registry_checked" in issuer.keys() else None
        missing=issuer["missing_forms"] if "missing_forms" in issuer.keys() else None
        registry=Path(data_dir)/"filing_window.sqlite3"
        if registry.exists() and through<end:
            with sqlite3.connect(registry.resolve().as_uri()+"?mode=ro",uri=True) as book:
                head=book.execute("SELECT observed_through FROM issuers WHERE issuer=? AND status='indexed'",(str(cik),)).fetchone()
                if head and head[0]:
                    stamp=datetime.fromisoformat(head[0].replace("Z","+00:00"))
                    safe_end=min(end,(stamp.astimezone(timezone(timedelta(hours=-5))).date()-timedelta(days=1)).isoformat())
                    if safe_end>through:
                        absent=[]
                        for acc,day in book.execute("SELECT accession,filed FROM filings WHERE issuer=? AND form IN ('4','4/A','5','5/A') AND filed>? AND filed<=?",(str(cik),through,safe_end)):
                            if acc not in live_ids and not db.execute("SELECT 1 FROM forms WHERE accession=?",(acc,)).fetchone():
                                absent.append(day)
                        through=(date.fromisoformat(min(absent))-timedelta(days=1)).isoformat() if absent else safe_end
                        checked,missing=safe_end,len(absent)
        n,p,equity,derivative=db.execute("""SELECT COUNT(*),SUM(t.code='P' AND t.review_state='확인'),
                            SUM(t.code='P' AND t.kind='nonderiv' AND t.review_state='확인'),
                            SUM(t.code='P' AND t.kind='deriv' AND t.review_state='확인')"""+clause,args).fetchone()
        result.update(total=n,purchases=(p or 0) if p or (end<=through and not issuer["pending"]) else None,
                      observed_nonderivative_purchases=equity or 0,observed_derivative_purchases=derivative or 0,
                      through=through,last_filing=issuer["last_filing"],unresolved_amendments=issuer["pending"],
                      status="정정 확인 필요" if issuer["pending"] else ("검토 완료" if end<=through else "후속 공시 대조 중"))
        result.update(registry_checked=checked,missing_forms=missing)
        covered_issuer=bool(issuer["has_ownership_forms"]) if "has_ownership_forms" in issuer.keys() else bool(n)
        result["source_scope"]="SEC Form 4·5 및 정정 공시"
        if not covered_issuer and not extra:
            result.update(purchases=None,status="SEC 소유권 신고 대상 여부 미확인")
        if not issuer["pending"] and (covered_issuer or extra):
            upto=min(end,through)
            result["purchases_through"]=db.execute("SELECT count(*)"+clause+" AND t.code='P' AND t.review_state='확인'",(str(cik),start,upto,end)).fetchone()[0]
        cols="t.date,t.code,t.kind,t.security,t.shares,t.price,t.amount,t.direct_indirect,t.review_state,f.filed,f.owner,f.role,f.form,f.plan,t.accession,f.source,t.acquired_disposed,t.ownership_nature,t.underlying"
        for r in db.execute("SELECT "+cols+clause+" ORDER BY t.date DESC,f.filed DESC,t.accession,t.rowid LIMIT ? OFFSET ?",(*args,-1 if extra else limit,0 if extra else offset)):
            row=dict(r)
            row["label"]=TRANSACTION_LABELS.get(row["code"],row["code"])
            result["rows"].append(row)
        if extra:
            # Existing snapshot lots retain their source and unresolved status across a later filing.
            existing={}
            for r in result["rows"]:
                identity=r["owner"] or ""
                item=existing.setdefault(r["accession"],dict(accession=r["accession"],form="4",filed=r["filed"],owner_ids=[identity],original="",rows=[]))
                item["rows"].append(r)
            for report in extra:
                owner=next((r["owner"] for r in report["rows"] if r["owner"]),"")
                if owner:report["owner_ids"]=[owner]
            combined,pending=reconcile([*existing.values(),*extra],start)
            for r in combined:
                r["label"]=TRANSACTION_LABELS.get(r["code"],r["code"])
            combined=sorted((r for r in combined if start<=r["filed"]<=end and r["date"]<=end),key=lambda r:(r["date"],r["filed"],r["accession"]),reverse=True)
            p=sum(r["code"]=="P" and r["review_state"]=="확인" for r in combined)
            result["observed_nonderivative_purchases"]=sum(r["code"]=="P" and r["kind"]=="nonderiv" and r["review_state"]=="확인" for r in combined)
            result["observed_derivative_purchases"]=sum(r["code"]=="P" and r["kind"]=="deriv" and r["review_state"]=="확인" for r in combined)
            result.update(total=len(combined),purchases=p if p or (end<=through and not issuer["pending"] and not pending) else None,rows=combined[offset:offset+limit],
                          last_filing=max(result["last_filing"],max(r["filed"] for r in extra)),unresolved_amendments=result["unresolved_amendments"]+pending)
            if pending:result["status"]="정정 확인 필요"
            if result.get("purchases_through") is not None:
                upto=min(end,through)
                result["purchases_through"]=None if pending else sum(r["filed"]<=upto and r["code"]=="P" and r["review_state"]=="확인" for r in combined)
    return result


@lru_cache(maxsize=2)
def _manifest(path, version):
    with zipfile.ZipFile(path) as archive:
        return json.loads(archive.read("manifest.json"))


def _open_manifest(data_dir):
    path = Path(data_dir) / "insiders_5y.zip"
    return path, _manifest(path,path.stat().st_mtime_ns) if path.is_file() else {}


def coverage_end(data_dir,cik):
    _, manifest = _open_manifest(data_dir)
    if str(cik or "").lstrip("0") in manifest.get("issuers",{}):
        return manifest["complete_quarter_end"]
    return None


def _accession(row):
    match = re.search(r"\d{10}-\d{2}-\d{6}|(?<=/)\d{18}(?=/)",row.get("source",""))
    return match[0].replace("-","") if match else row.get("source")


def supplement(cik, rows, meta, data_dir):
    key = str(cik or "").lstrip("0")
    path, manifest = _open_manifest(data_dir)
    issuer = manifest.get("issuers",{}).get(key)
    if issuer is None:
        return rows
    if meta.get("insiders_status") == "확인 완료" and not meta.get("insiders_incremental_from"):
        return rows
    today=date.today()
    try:
        start=today.replace(year=today.year-5).isoformat()
    except ValueError:
        start=today.replace(year=today.year-5,day=28).isoformat()
    live_ids = {_accession(r) for r in rows}
    with zipfile.ZipFile(path) as archive:
        with archive.open(key+".csv") as f:
            cached=[]
            for row in csv.DictReader(io.TextIOWrapper(f,encoding="utf-8")):
                if row["date"] < start or _accession(row) in live_ids:
                    continue
                for tag in ("shares","price","amount"):
                    row[tag]=float(row[tag]) if row[tag] else None
                cached.append(row)
    meta["insiders_through"]=manifest["complete_quarter_end"]
    meta["insiders_first_filing"]=issuer.get("first_filing","")
    meta["insiders_snapshot_asof"]=manifest["last_filing"]
    meta["insiders_snapshot_source"]=manifest["source"]
    label=f"분기 자료 {manifest['complete_quarter_end']}까지 · 후속 공시 {manifest['last_filing']}까지"
    if meta.get("insiders_incremental_from") and meta.get("insiders_status")=="확인 완료":
        label="확인 완료"
    if issuer["amendments_pending"]:
        label+=" · 정정 공시 일부 검토 대기"
    meta["insiders_status"]=label
    return sorted(cached+rows,key=lambda r:r["date"],reverse=True)
