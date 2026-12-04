"""Separate reported annual accounts from rolling twelve-month figures in interim filings."""
import csv
import gzip
import re
from collections import Counter,defaultdict
from datetime import date
from functools import lru_cache
from pathlib import Path

FIELDS="cik accession end filed fy precision".split()
ANNUAL_FORMS={"10-K","10-KT","20-F","40-F"}


def submissions(cik,table):
    """EDGAR reportDate is the exact report period even for 52/53-week issuers."""
    rows=[]
    for a,form,end,filed in zip(*(table.get(k,[]) for k in ("accessionNumber","form","reportDate","filingDate"))):
        if form.removesuffix("/A") in ANNUAL_FORMS and end and end<=filed:
            rows.append(dict(cik=str(cik),accession=a,end=end,filed=filed,fy="",precision="day"))
    return rows


@lru_cache(maxsize=1)
def _all(path,mtime):
    records=defaultdict(list)
    with gzip.open(path,"rt",encoding="utf-8-sig",newline="") as f:
        for r in csv.DictReader(f):records[r["cik"]].append(r)
    return records


def headers(cik,base):
    from market_data import _csv
    base=Path(base);key=str(cik or "").lstrip("0");path=base/"fiscal_filings.csv.gz"
    rows=list(_all(str(path),path.stat().st_mtime_ns).get(key,[])) if path.is_file() else []
    return rows+_csv(base/key/"annual_filings.csv")


def accepted(records,labels,filings):
    """Check primary annual end dates, or explicit full-year comparatives in an annual accession."""
    exact={r["end"] for r in filings if r["precision"]=="day"}
    rounded={date.fromisoformat(r["end"]).toordinal() for r in filings if r["precision"]=="month"}
    by_acc={r["accession"].replace("-",""):date.fromisoformat(r["end"]) for r in filings}
    dates={}
    for (metric,start,end),r in records.items():
        if not 350<=(date.fromisoformat(end)-date.fromisoformat(start)).days+1<=380:continue
        dt=date.fromisoformat(end)
        direct=end in exact or any(dt.toordinal()+d in rounded for d in range(-15,16))
        accession=re.search(r"/(\d{18})/",r.get("source",""));report=by_acc.get(accession[1]) if accession else None
        # Comparative annual tables can precede an IPO or reverse acquisition.
        years=round((report-dt).days/365.2425) if report else 0
        comparison=report and 1<=years<=3 and abs((report-dt).days-years*365.2425)<=15
        if direct or comparison or r.get("annual_release") or (not filings and end in labels):
            dates[end]=True
    return dates


def select(rows,labels,cik):
    groups=defaultdict(list)
    year_counts=Counter(labels[e] for e in {r["date"] for r in rows} if e in labels)
    for r in rows:
        end=r["date"];year=labels.get(end);r["year_basis"]="SEC fiscal year"
        if str(cik)=="880807" and end.endswith("-03-31"):
            # AMSC explicitly designates each April–March fiscal year by its starting year.
            year=int(r["start"][:4]);r["year_basis"]="issuer fiscal year"
            r["year_source"]="https://www.sec.gov/Archives/edgar/data/880807/000143774926018542/amsc20260331_10k.htm"
        elif year is None or year_counts[year]>1:
            year=None;r["year_basis"]="fiscal period end"
        r.update(fiscal_year=year,year=year if year is not None else int(end[:4]),
                 period_label=f"FY {year}" if year is not None else end+" 결산")
        groups[r["year"]].append(r)
    selected=[]
    for y in sorted(groups,reverse=True):
        previous=date.fromisoformat(selected[-1]["start"]).toordinal() if selected else None
        candidates=[r for r in groups[y] if previous is None or date.fromisoformat(r["date"]).toordinal()<previous]
        if not candidates:continue
        def rank(r):
            end=date.fromisoformat(r["date"]).toordinal()
            return (abs(previous-end-1) if previous else -end,
                    -sum(r.get(k) is not None for k in ("revenue","operating_income","net_income")))
        selected.append(min(candidates,key=rank))
    return list(reversed(selected[:11]))


def identify(row,annual,quarters):
    """Yahoo's month-end placeholders denote a month; provider year numbers need not be issuer FYs."""
    annual_row=row["frequency"] in ("annual","year")
    precision="month" if not annual_row and ("결산월" in (row.get("period_basis") or "")) else "day" if row.get("period_end") else "year"
    end=row.get("period_end");year=None;quarter=None
    if end:
        period=date.fromisoformat(end)
        anchors=annual if annual_row else quarters
        for a in reversed(anchors):
            ay=a.get("fiscal_year")
            if not ay:continue
            base=date.fromisoformat(a["date"]);delta=(period-base).days;years=round(delta/365.2425)
            if 0<years<=8 and abs(delta-years*365.2425)<=10:
                year=ay+years;quarter=a.get("fiscal_quarter");break
    if annual_row and year is None and row.get("period_basis")=="provider_fiscal_year":year=row["year"]
    row.update(fiscal_year=year,fiscal_quarter=quarter,period_precision=precision)
    if annual_row:
        row["period_label"]=f"FY {year}" if year is not None else f"제공처 {row['year']}년 연간"
    elif year and quarter:
        row["period_label"]=f"FY {year} Q{quarter}"
    else:
        row["period_label"]=(end[:7] if precision=="month" else end)+" 종료 분기"
