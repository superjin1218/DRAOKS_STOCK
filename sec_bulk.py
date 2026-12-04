"""Read normalized observations from the SEC's nightly Companyfacts bulk release."""
import csv
import gzip
import re
import zipfile
from functools import lru_cache
from pathlib import Path

try:
    from orjson import loads as decode
except ImportError:
    from json import loads as decode


def snapshot_path(data,cik):
    return Path(data)/"sec_companyfacts"/(str(cik)+".csv.gz")


def live_path(data,cik):
    return Path(data)/"sec_companyfacts"/"live"/(str(cik)+".csv.gz")


def read(data,cik):
    if not str(cik).isdecimal():
        return []
    result=[]
    for path in (live_path(data,cik),snapshot_path(data,cik)):
        if path.is_file():
            with gzip.open(path,"rt",encoding="utf-8-sig",newline="") as source:
                result.extend(csv.DictReader(source))
    return result


class IssuerIdentityError(ValueError):
    pass


def verify_companyfacts(payload,cik,submission=None):
    source_cik=payload.get("cik")
    if str(source_cik).isdecimal() and int(source_cik)==int(cik):
        return
    # Some SEC responses omit the CIK (e.g. ZeroStack). Every observation's filing
    # must independently belong to this filer in EDGAR's submissions inventory.
    if source_cik is None and submission:
        sub=submission() if callable(submission) else submission
        issuer=str(payload.get("entityName") or "").strip().casefold()
        if sub and str(sub.get("cik")).isdecimal() and int(sub["cik"])==int(cik) and issuer and issuer==str(sub.get("name","")).strip().casefold():
            filed=set(sub.get("filings",{}).get("recent",{}).get("accessionNumber",[]))
            linked={obs.get("accn") for ns in payload.get("facts",{}).values() for tag in ns.values()
                    for observations in tag.get("units",{}).values() for obs in observations}
            if linked and None not in linked and linked<=filed:
                return
    raise IssuerIdentityError(f"Companyfacts CIK {source_cik!r} could not be verified for CIK{int(cik):010d}")


def archive_member(archive,cik,submission=None):
    name=f"CIK{int(cik):010d}.json"
    try:
        raw=archive.read(name)
    except KeyError:
        return None
    payload=decode(raw)
    verify_companyfacts(payload,cik,submission)
    return payload


@lru_cache(maxsize=64)
def _consolidated_profit(archive_path,mtime,cik):
    # Total IFRS profit includes noncontrolling interests and cannot serve as common EPS.
    with zipfile.ZipFile(archive_path) as archive:
        try:
            payload=archive_member(archive,cik)
        except IssuerIdentityError:
            return []
    if not payload:
        return []
    out=[]
    for ns in ("ifrs-full","us-gaap"):
        concept=payload.get("facts",{}).get(ns,{}).get("ProfitLoss",{})
        for currency,observations in concept.get("units",{}).items():
            if not re.fullmatch("[A-Z]{3}",currency):
                continue
            for r in observations:
                if not r.get("start") or not r["start"]<=r["end"]<=r["filed"] or r["form"].split("/")[0] not in {"10-K","10-Q","20-F","40-F","6-K","8-K"}:
                    continue
                acc=r["accn"]
                out.append(dict(metric="reported_profit",start=r["start"],end=r["end"],filed=r["filed"],
                           value=r["val"],currency=currency,priority=0,
                           source=f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-','')}/{acc}-index.htm"))
    return out


def consolidated_profit(data,cik):
    archive=Path(data).parent/".cache"/"us-equities"/"companyfacts.zip"
    try:
        return _consolidated_profit(archive,archive.stat().st_mtime_ns,cik)
    except (OSError,zipfile.BadZipFile):
        return []
