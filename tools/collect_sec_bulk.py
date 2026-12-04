"""Refresh SEC facts for every listed issuer from the official nightly bulk ZIP."""
import argparse
import gzip
import sys
import time
import zipfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path
from datetime import date,timedelta

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from market_data import FACT_FIELDS,_Facts,_atomic,_csv,_csv_bytes,_reporting_currency,_write_csv,extract_facts
from sec_bulk import IssuerIdentityError,archive_member,decode,snapshot_path
from statement_revenue import live_observations


@lru_cache(maxsize=1)
def open_archive(path):
    return zipfile.ZipFile(path)


def write_facts(path,content):
    # Windows may still have readers on the previous version during a live refresh.
    if path.is_file() and path.stat().st_size==len(content) and path.read_bytes()==content:
        return
    for attempt in range(9):
        try:
            _atomic(path,content)
            return
        except PermissionError:
            if attempt==8:
                raise
            time.sleep(min(2,.05*2**attempt))


def collect(job):
    data,archive_path,cik=job
    def submission():
        path=data.parent/".cache"/"filing-research"/"submissions"/(cik+".json.gz")
        return decode(gzip.decompress(path.read_bytes())) if path.is_file() else None
    payload=archive_member(open_archive(archive_path),cik,submission)
    row=dict(cik=cik,status="absent_from_sec_bulk",observations=0,latest_standard_flow="",
             latest_quarter="",latest_filing="",metrics="",source_crc="")
    if payload is None:
        return row
    row["source_crc"]=str(open_archive(archive_path).getinfo(f"CIK{int(cik):010d}.json").CRC)
    rows=extract_facts(payload,cik)+live_observations(payload,cik,data)
    if rows:
        write_facts(snapshot_path(data,cik),gzip.compress(_csv_bytes(FACT_FIELDS,rows),compresslevel=1,mtime=0))
    row["observations"]=len(rows)
    row["metrics"]=" ".join(sorted({r["metric"] for r in rows}))
    row["latest_filing"]=max((r["filed"] for r in rows),default="")
    row["latest_standard_flow"]=max((r["end"] for r in rows if r["metric"] in ("income","revenue","operating_income")
                                     and r["start"]),default="")
    if row["latest_standard_flow"]:
        today=date.today()
        flows=[r for r in rows if r["metric"] in {"revenue","operating_income","income","cash_income","cash_income_parent"}]
        currency=_reporting_currency(flows,today.isoformat())
        if currency:
            series=_Facts(flows,today.isoformat(),currency).flow
            dates=set(series["revenue"])|set(series["operating_income"])|set(series["income"])
            row["latest_quarter"]=max((d for d in dates if d>=(today-timedelta(days=3652)).isoformat()),default="")
    row["status"]="standard_flow" if row["latest_standard_flow"] else "other_standard_facts" if rows else "no_supported_facts"
    return row


def review(job):
    try:
        return collect(job)
    except IssuerIdentityError as exc:
        print(exc,flush=True)
        return dict(cik=job[2],status="issuer_id_unverified",observations=0,latest_standard_flow="",
                    latest_quarter="",latest_filing="",metrics="",source_crc="")


def build(data,archive,workers):
    from financial_snapshot import _manifest
    baseline=data/"financials_10y.zip"
    present=_manifest(baseline,baseline.stat().st_mtime_ns).get("issuers",{}) if baseline.is_file() else {}
    ids={r["cik"] for r in _csv(data/"universe.csv") if r.get("cik")}
    ordered=sorted(ids,key=lambda c:(c in present,present.get(c,{}).get("last_filed",""),int(c)))
    output=data/"sec_companyfacts"/"coverage.csv"
    checkpoint=output.with_suffix(".partial.csv")
    saved={r["cik"]:r for r in [*_csv(output),*_csv(checkpoint)]}
    records=[]
    pending=[]
    with zipfile.ZipFile(archive) as source:
        for cik in ordered:
            member=source.NameToInfo.get(f"CIK{int(cik):010d}.json")
            prior=saved.get(cik,{})
            if member and prior.get("source_crc")==str(member.CRC) and snapshot_path(data,cik).is_file():
                records.append(prior)
            else:
                pending.append((data,archive,cik))
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for row in pool.map(review,pending,chunksize=4):
            records.append(row)
            if len(records)%250==0:
                _write_csv(checkpoint,list(records[0]),records)
                print(len(records),"/",len(ids),Counter(r["status"] for r in records),flush=True)
    if records:
        _write_csv(output,list(records[0]),records)
        checkpoint.unlink(missing_ok=True)
    return Counter(r["status"] for r in records)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    parser.add_argument("--archive",type=Path,default=ROOT/".cache"/"us-equities"/"companyfacts.zip")
    parser.add_argument("--workers",type=int,default=2)
    args=parser.parse_args()
    print(build(args.data,args.archive,args.workers),flush=True)
