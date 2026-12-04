"""Review active SEC filings for precisely attributed operating roles; resume by accession."""
import argparse
import csv
import gzip
import hashlib
import json
import re
import sqlite3
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import operating_markets as markets
from market_data import _csv, _write_csv

FIELDS="ticker cik code stage detail date source quote scope".split()
REVIEW_FIELDS="ticker cik state reason date source documents followups_indexed followups_checked review_excerpt excerpt_source excerpt_date".split()
SENTENCE=re.compile(r"(?<=[.!?])\s+(?=[A-Z(])")
EXIT_WORDS=re.compile(r"\b(?:divested|sold|ceased operating|completed the (?:divestiture|sale)|discontinued)\b",re.I)
OWN_WORDS=("we ","our ","the company ","the bank ")


def inspect(blocks,followup):
    candidates={};exited={}
    for block in blocks:
        if not 24<len(block)<32000:continue
        # Risk factors and footnote tables frequently name products of other companies.
        lower=block.lower()
        if not any(word in lower for word in OWN_WORDS):continue
        if followup and not any(term in lower for term in ("divest","sold","discontinued","ceased operating","sale of","we operate","we provide","we manufacture","we originate","we offer")):continue
        for s in SENTENCE.split(block):
            s=" ".join(s.split())
            if not 24<len(s)<=1150 or not any(word in s[:132].lower() for word in OWN_WORDS):continue
            if EXIT_WORDS.search(s):
                for code in markets.exits(s):exited[code]=s
            for code,action in markets.match(s).items():
                rank=(not bool(re.search(r"history|in 20\d\d|prior|historically",s,re.I)),len(s)<=480,-len(s))
                if code not in candidates or rank>candidates[code][0]:candidates[code]=(rank,action,s)
    return ({k:(v[1],v[2]) for k,v in candidates.items()},exited)


def paths_for(cache,doc):
    yield doc["url"],cache/(doc["accession"]+".json.gz")
    for item in doc["exhibits"]:
        suffix=hashlib.sha256(item.encode()).hexdigest()[:14]
        yield item,cache/(doc["accession"]+".exhibit."+suffix+".json.gz")


def build(data,cache):
    roster={r["cik"] or r["ticker"]:r for r in reversed(_csv(data/"universe.csv"))}
    definitions={r["code"]:r for name in ("taxonomy.csv","product_taxonomy.csv","disclosed_segments.csv") for r in _csv(data/name)}
    taxonomy=markets.taxonomy(definitions)
    parents=set(definitions)|{r["code"] for r in taxonomy}
    assert all(r["parent"] in parents for r in taxonomy)
    rules={r["code"]:r for r in markets.rules()}
    assert len(rules)==len(markets.rules())
    if taxonomy:_write_csv(data/"operating_taxonomy.csv",list(taxonomy[0]),taxonomy)
    db=sqlite3.connect((data/"filing_research.sqlite3").resolve().as_uri()+"?mode=ro",uri=True)
    db.row_factory=sqlite3.Row
    all_docs=defaultdict(list)
    exhibits=defaultdict(list)
    for r in db.execute("SELECT accession,url FROM reviewed_exhibits WHERE status='reviewed'"):
        exhibits[r["accession"]].append(r["url"])
    for r in db.execute("SELECT cik,accession,url,filed,form,priority FROM filings WHERE active=1 AND filed<=? ORDER BY filed,accession",(date.today().isoformat(),)):
        if r["cik"] in roster:all_docs[r["cik"]].append(dict(r,exhibits=exhibits[r["accession"]]))
    excerpts={}
    for cik,quote,url,day in db.execute("""SELECT e.cik,e.quote,e.source_url,f.filed FROM filing_evidence e JOIN filings f USING(accession)
            WHERE active=1 AND category='business_description' ORDER BY f.filed DESC,
            CASE WHEN e.section LIKE 'Item 1 %' OR e.section LIKE 'Item 4 %' THEN 0 ELSE 1 END"""):
        if cik not in excerpts and 40<=len(quote)<=700 and not re.search(r"employee|mission statement|executive officer|human capital|we believe|our ability|company culture",quote,re.I):
            excerpts[cik]=dict(review_excerpt=quote,excerpt_source=url,excerpt_date=day)
    db.close()
    digest=hashlib.sha256(markets.RULES.read_bytes()+Path(markets.__file__).read_bytes()+Path(__file__).read_bytes()).hexdigest()
    audit=sqlite3.connect(data/"operating_review.sqlite3",timeout=50)
    audit.execute("PRAGMA journal_mode=WAL")
    audit.execute("CREATE TABLE IF NOT EXISTS reviews(url TEXT PRIMARY KEY, stamp INTEGER, version TEXT, result TEXT)")
    previous={u:(s,v,json.loads(r)) for u,s,v,r in audit.execute("SELECT * FROM reviews")}
    checked_sources=[];out=[];withdrawals=[];updates=[];total=0
    for i,(cik,company) in enumerate(roster.items(),1):
        docs=all_docs[cik];roles={};removed={};read=[];followups=set()
        for doc in docs:
            for url,path in paths_for(cache,doc):
                try:stamp=path.stat().st_mtime_ns
                except FileNotFoundError:continue
                saved=previous.get(url)
                if saved and saved[:2]==(stamp,digest):
                    found,ended=saved[2]
                else:
                    try:
                        raw=json.loads(gzip.decompress(path.read_bytes()))
                        if isinstance(raw,dict) and raw.get("url")!=url:continue
                        blocks=raw["blocks"] if isinstance(raw,dict) else raw
                        if not isinstance(blocks,list) or not blocks:continue
                        found,ended=inspect(blocks,bool(doc["priority"]) and doc["form"] not in {"S-1","F-1","424B4","20FR12B"})
                        if doc["form"] in {"S-4","F-4","424B3","8-K12B"}:found={}
                    except (OSError,ValueError,KeyError,EOFError):continue
                    updates.append((url,stamp,digest,json.dumps([found,ended],ensure_ascii=False)))
                read.append((doc["priority"],doc["filed"],url))
                if doc["priority"]:followups.add(doc["accession"])
                for code,quote in ended.items():removed[code]=(doc["filed"],url,quote)
                for code,(action,quote) in found.items():
                    roles[code]=dict(ticker=company["ticker"],cik=cik,code=code,stage=markets.ACTIONS[action][0],detail=rules[code]["name_ko"],
                                    date=doc["filed"],source=url,quote=quote,scope="segment")
        present=[r for k,r in roles.items() if k not in removed or r["date"]>removed[k][0]]
        for code,(day,url,quote) in removed.items():
            if code in roles and roles[code]["date"]>day:continue
            withdrawals.append(dict(ticker=company["ticker"],cik=cik,code=code,date=day,source=url,quote=quote,detail=rules[code]["name_ko"]))
        out.extend(present)
        # Prefer an actual annual business report as the review locator, then the newest follow-up.
        primary=min((r[0] for r in read),default=None)
        best=max((r for r in read if r[0]==primary),default=(None,"",""))
        reason="공시 본문에서 제품과 발행사의 제공 역할을 대조함" if read else "활성 발행사의 사업 원문 확보 대기"
        if primary==0 and not present:reason="연차공시에서 외부 공급 제품과 공정을 대조했으나 이 분류 규칙으로 특정할 근거가 부족함"
        if primary is not None and primary>0 and not present:reason="후속 공시 검토. 세부 사업 확인에 필요한 연차 사업 설명 또는 제품 근거가 부족함"
        if removed:reason+=" · 공시된 사업 매각·종료 문장 대조"
        source=best[2] or (docs[-1]["url"] if docs else "https://data.sec.gov/submissions/CIK"+cik.zfill(10)+".json" if cik.isdigit() else "")
        checked_sources.append(dict(ticker=company["ticker"],cik=company["cik"],state="verified" if present else "reviewed_unresolved" if read else "source_unavailable",
                             reason=reason,date=best[1],source=source,documents=len(read),followups_indexed=sum(bool(d["priority"]) for d in docs),followups_checked=len(followups),**excerpts.get(cik,{})))
        total+=len(read)
        if i%50==0 or i==len(roster):
            with audit:audit.executemany("INSERT OR REPLACE INTO reviews VALUES(?,?,?,?)",updates)
            updates.clear()
        if i%250==0:print(i,"issuers;",total,"source texts;",len(out),"operating roles",flush=True)
    audit.close()
    _write_csv(data/"operating_exits.csv","ticker cik code date source quote detail".split(),withdrawals)
    _write_csv(data/"operating_roles.csv",FIELDS,out)
    _write_csv(data/"operating_review.csv",REVIEW_FIELDS,checked_sources)
    print(len(checked_sources),"issuers;",total,"documents;",len(out),"roles;",len({r["cik"] for r in out}),"issuers with operating roles",flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    args=parser.parse_args()
    build(args.data,args.data.parent/".cache"/"filing-research"/"texts")
