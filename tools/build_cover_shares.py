"""Reconcile US common-stock listings to dated share counts on SEC filing covers."""
import argparse
import csv
from datetime import date, datetime, timedelta
import gzip
import io
import json
from pathlib import Path
import re
import sqlite3
import sys


FIELDS="ticker cik as_of filed valid_until shares ordinary_per_quote scope source rights_source".split()
COUNT=re.compile(r"(?<![\d.,])\d{1,3}(?:,\d{3})+(?![\d,])")
DAY=re.compile(r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+\d{1,2},?\s+20\d\d",re.I)
COMMON=re.compile(r"^(?:Common|Ordinary)\s+(?:Stock|Shares?)",re.I)
CLASS=re.compile(r"\b(?:class [A-Z]\b|[A-Z] class shares?|subordinate voting|non.?voting (?:common|ordinary)|restricted voting|founder shares?)",re.I)
ADS=re.compile(r"^(?:American )?depositary shares?.*?(?:each(?: American depositary share)?\s*|one American depositary share\s+)"
               r"(?:representing|represents)\s+(one|two|four|five|eight|ten|twenty|\d+(?:\.\d+)?)\s+"
               r"(?:of (?:our|the) )?(?:shares? of (?:our )?)?(?:(?-i:[A-Z]{2,}(?: [A-Z]{2,}){0,3})\s+)?"
               r"(?:common stock|ordinary shares?|common shares?)",re.I)
WORDS={"one":1,"two":2,"four":4,"five":5,"eight":8,"ten":10,"twenty":20}
# Each cited filing establishes the B-to-A conversion and the common equity rights.
# Use the particular filing only after its publication, and only when the traded A and
# every outstanding common class can be identified independently on a subsequent cover.
CONVERSIONS={
    "AMPL":("2026-02-19","https://www.sec.gov/Archives/edgar/data/1866692/000119312526057847/ampl-20251231.htm"),
    "BBGI":("2026-04-08","https://www.sec.gov/Archives/edgar/data/1099160/000119312526147594/bbgi-20251231.htm"),
    "TASK":("2026-03-05","https://www.sec.gov/Archives/edgar/data/1829864/000182986426000012/task-20251231.htm"),
    "CRWV":("2026-03-02","https://www.sec.gov/Archives/edgar/data/1769628/000176962826000104/crwv-20251231.htm"),
    "AFRM":("2025-06-26","https://www.sec.gov/Archives/edgar/data/1820953/000182095325000064/ex31-articlesofincorporati.htm"),
    "TEAM":("2026-08-14","https://www.sec.gov/Archives/edgar/data/1650372/000165037226000036/team-20260630.htm"),
}
RETIRED_B={
    "BRZE":("2026-03-25","https://www.sec.gov/Archives/edgar/data/1676238/000167623826000013/brze-20260131.htm"),
    "NTNX":("2022-01-04","https://www.sec.gov/Archives/edgar/data/1618732/000095017022000040/ntnx-ex99_1.htm"),
    "CTSH":("2003-12-31","https://www.sec.gov/Archives/edgar/data/1058290/000095012303004766/y85041exv99w1.txt"),
}


def class_cover(cover,ticker,period,filed):
    facts={}
    observed=set()
    for block in cover:
        if len(block)>750 or not re.search(r"outstanding",block,re.I) or "weighted average" in block.lower():
            continue
        if not re.search(r"Class [A-Z] (?:common stock|ordinary shares?)",block,re.I):continue
        if re.search(r"warrant|preferred|founder|profits interest|limited partnership|exchangeable unit",block,re.I):
            return None
        days=dates(block)
        if len(days)!=1:return None
        observed.update(days)
        clean=re.sub(r"\$\s*[\d,.]+"," ",DAY.sub(" ",block))
        # A count may precede "shares of Class A", or follow "Class A common stock outstanding was".
        qty=r"((?<![\d,.])(?:\d{1,3}(?:,\d{3})+|0|no)(?!\d|[,.]\d))"
        cls=r"Class ([A-Z]) (?:common stock|ordinary shares?)"
        found={}
        for z in re.finditer(qty+r"\s+(?:shares?\s+of\s+)?(?:the registrant['’]s\s+)?"+cls,clean,re.I):
            found[z[2].upper()]=z[1]
        for z in re.finditer(cls+r"(?:(?!Class\s+[A-Z]).){0,85}?"+qty,clean,re.I):
            found.setdefault(z[1].upper(),z[2])
        if set(re.findall(cls,clean,re.I))!=set(found):return None
        for k,v in found.items():
            count=0 if v.lower()=="no" else int(v.replace(",",""))
            if k in facts and facts[k]!=count:return None
            facts[k]=count
    if len(observed)!=1 or "A" not in facts or "B" not in facts:return None
    day=observed.pop()
    if not period<=day<=filed or any(n for k,n in facts.items() if k not in {"A","B"}):return None
    if facts["B"]==0:
        return dict(as_of=day,shares=facts["A"],ordinary_per_quote=1,scope="single",rights_source="")
    proof=CONVERSIONS.get(ticker)
    if not proof or proof[0]>filed:return None
    return dict(as_of=day,shares=facts["A"]+facts["B"],ordinary_per_quote=1,scope="converted_ab",rights_source=proof[1])


def dates(text):
    days=set()
    for match in DAY.finditer(text):
        raw=match[0].replace(",","").replace(".","")
        for fmt in ("%B %d %Y","%b %d %Y"):
            try:
                days.add(datetime.strptime(raw,fmt).date().isoformat())
                break
            except ValueError:
                continue
    return days


def cover_observation(blocks, ticker, form, period, filed):
    end=next((i for i,s in enumerate(blocks[:135]) if re.match(r"^(?:PART I\b|Item 1\. Financial Statements)",s,re.I) and i>10),105)
    cover=[s.replace("\u200b"," ").replace("\ufeff"," ") for s in blocks[:end]]
    symbol=re.compile(r"(?<!(?-i:[A-Z0-9]))"+re.escape(ticker)+
                      r"[\s()*]*(?:the\s+)?(?:nasdaq\b|nasdaqgs\b|new\s+york\s+stock\s*exchange\b|nyse\b|nyseamerican\b|american\s+stock\s+exchange\b)",re.I)
    titles=[s for s in cover if len(s)<400 and symbol.search(s)]
    if ticker=="IREN" and filed>="2026-08-27" and any(COMMON.search(s) for s in titles):
        # The 10-K states that B Class shares confer no economic rights, including dividends.
        for block in cover:
            holder=re.fullmatch(r"As of .{5,28}?, the registrant had ([\d,]+) of its Ordinary shares and \d+ B Class shares outstanding\.",block,re.I)
            days=dates(block)
            if holder and len(days)==1 and period<=next(iter(days))<=filed:
                return dict(as_of=days.pop(),shares=int(holder[1].replace(",","")),ordinary_per_quote=1,scope="non_economic_b",
                            rights_source="https://www.sec.gov/Archives/edgar/data/1878848/000187884826000052/iren-20260630.htm")
    if any(re.match(r"^Class A (?:common stock|ordinary shares?)",s,re.I) for s in titles):
        counted=class_cover(cover,ticker,period,filed)
        retired=RETIRED_B.get(ticker)
        if not counted and retired and retired[0]<=filed and not any(
                re.search(r"(?:Class [B-Z]\b|founder shares?)",s,re.I) and "outstanding" in s.lower() for s in cover):
            # Current filing confirms A is still the quoted class. Use the filing's DEI count below;
            # its HTML may abbreviate shares in millions or place the count in an adjacent table cell.
            return dict(as_of=period,shares="",ordinary_per_quote=1,scope="retired_b",rights_source=retired[1])
        return counted or dict(as_of=period,shares="",ordinary_per_quote="",scope="unresolved_classes",rights_source="")
    regular=any(COMMON.search(s) and not CLASS.search(s) for s in titles)
    ratios={str(WORDS.get(m[1].lower(),m[1])) for s in titles if (m:=ADS.search(s))}
    if len(ratios)>1 or (not regular and not ratios):
        return None
    # A 20-F may also print the underlying security title for registration of ADS only.
    if any(re.match(r"^(?:American )?depositary shares?",s,re.I) and not ADS.search(s) and "preferred" not in s.lower() for s in titles):
        return None
    if any(CLASS.search(s) and re.search(r"(?:common|ordinary|voting) (?:shares?|stock)|class shares?",s,re.I)
           for s in cover if len(s)<1200 and ("outstanding" in s.lower() or s in titles)):
        return None
    ratio=next(iter(ratios),"1")
    possible=set()
    for i,block in enumerate(cover):
        lead=re.split(r"(?<=outstanding)\.\s+[A-Z]",block,maxsplit=1,flags=re.I)[0]
        context=" ".join(cover[max(0,i-1):i])
        annual_short=(form in {"20-F","40-F"} and "outstanding shares" in context.lower() and
                      re.fullmatch(COUNT.pattern+r"\s+(?:common|ordinary)\s+shares?\s+as (?:of|at)\s+"+DAY.pattern+r"\.?",lead,re.I))
        table_row=re.fullmatch(r"Class\s*Number of Shares Outstanding\s*Common\s*("+COUNT.pattern+r")",lead,re.I)
        active_table=lead.lower().startswith("shares outstanding") and bool(COMMON.search(
            re.sub(r"^shares outstanding\s*"+DAY.pattern+r"\s*","",lead,flags=re.I)))
        if len(lead)>850 or not ("outstanding" in lead.lower() or annual_short):
            continue
        if re.search(r"weighted.average|repurchas|authorized|warrant|preferred|per share data|reserved|treasury|millions?|billions?|thousands?|in 000",lead,re.I):
            continue
        about=lead
        if table_row and re.search(r"shares of common stock outstanding as of",context,re.I):
            about=context+" Common Stock "+table_row[1]
        if not re.search(r"\b(?:common|ordinary)\s+(?:stock|shares?)|shares? of (?:common|ordinary)",about,re.I):
            if not any(COMMON.search(s) for s in cover[max(0,i-2):i]) or "outstanding shares at" not in about.lower():
                continue
        if not (active_table or re.search(r"\bas (?:of|at)\b|^(?:at|on)\s+|outstanding (?:at|shares at|on)",about,re.I)):
            continue
        observed=dates(about)
        if not observed and form in {"20-F","40-F"} and re.search(r"as of the close of the period covered",about,re.I):
            observed={period}
        if len(observed)!=1:continue
        day=next(iter(observed))
        if not period<=day<=filed:continue
        amounts=COUNT.findall(DAY.sub(" ",about))
        if len(amounts)==1:
            possible.add((day,int(amounts[0].replace(",",""))))
    if len(possible)!=1:return None
    day,count=possible.pop()
    return dict(as_of=day,shares=count,ordinary_per_quote=ratio,scope="ads" if ratios else "single",rights_source="")


def cover_blocks(path):
    """SEC documents can exceed 20 MB; the registration table and cover precede the statements."""
    decoder=json.JSONDecoder()
    result=[]
    with gzip.open(path,"rt",encoding="utf-8") as stream:
        text=stream.read(65536).lstrip()
        if not text.startswith("["):return []
        text=text[1:]
        while len(result)<135:
            text=text.lstrip(" \r\t\n,")
            if text.startswith("]"):break
            try:
                value,offset=decoder.raw_decode(text)
            except ValueError:
                chunk=stream.read(65536)
                if not chunk:break
                text+=chunk
                continue
            result.append(value)
            text=text[offset:]
    return result


def build(data,tickers=None,since=""):
    with (data/"universe.csv").open(encoding="utf-8-sig") as src:
        issuers={}
        for r in csv.DictReader(src):
            if r["cik"] and (tickers is None or r["ticker"] in tickers):
                issuers.setdefault(r["cik"],set()).add(r["ticker"])
    with sqlite3.connect(data/"filing_research.sqlite3") as db:
        filings=db.execute("""SELECT cik,accession,form,period,filed,url FROM filings
            WHERE form IN ('10-K','10-Q','20-F','40-F') AND filed>=? ORDER BY cik,filed DESC""",(since,)).fetchall()
    result=[]
    next_filing={}
    cache=data.parent/".cache"/"filing-research"/"texts"
    for cik,acc,form,period,filed,url in filings:
        until=next_filing.get(cik,"")
        next_filing[cik]=filed
        path=cache/(acc+".json.gz")
        if cik not in issuers or not period or not path.is_file():continue
        blocks=cover_blocks(path)
        for ticker in issuers[cik]:
            row=cover_observation(blocks,ticker,form,period,filed)
            if row:
                result.append(dict(row,ticker=ticker,cik=cik,filed=filed,valid_until=until,source=url))
    return sorted(result,key=lambda r:(r["cik"],-int(r["filed"].replace("-","")),r["ticker"]))


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--data",type=Path,default=Path("data"))
    cli.add_argument("--since-days",type=int)
    args=cli.parse_args()
    path=args.data/"cover_share_counts.csv.gz"
    prior=[]
    if path.is_file():
        with gzip.open(path,"rt",encoding="utf-8-sig",newline="") as source:
            prior=list(csv.DictReader(source))
    unique={(r["ticker"],r["cik"],r["filed"],r["source"]):r for r in prior}
    since=(date.today()-timedelta(days=args.since_days)).isoformat() if args.since_days else ""
    for row in build(args.data,since=since):
        key=row["ticker"],row["cik"],row["filed"],row["source"]
        until=unique.get(key,{}).get("valid_until")
        if until and (not row["valid_until"] or row["valid_until"]>until):
            row["valid_until"]=until
        unique[key]=row
    rows=list(unique.values())
    buf=io.StringIO(newline="")
    writer=csv.DictWriter(buf,FIELDS,lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from market_data import _atomic
    _atomic(path,gzip.compress(buf.getvalue().encode("utf-8"),mtime=0))
    print(len(rows),"observations",len({r["ticker"] for r in rows}),"issuers")
