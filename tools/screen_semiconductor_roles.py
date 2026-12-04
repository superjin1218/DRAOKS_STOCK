"""Screen cached SEC filings for product evidence and verify the curated semiconductor CSVs."""
import argparse
import csv
import gzip
import hashlib
import json
import re
import sqlite3
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parents[1]
ANNUAL={"10-K","20-F","40-F"}
TERMS=re.compile(r"\b(?:atomic.layer (?:deposition|etch(?:ing)?)|physical vapor deposition|chemical vapor deposition|"
                 r"plasma etch|dielectric etch|conductor etch|EUV lithography|DUV lithography|hybrid bonding|"
                 r"thermo.?compression bond(?:ing|ers?)|probe cards?|wafer.level burn.in|test contactors?|"
                 r"wafer (?:inspection|metrology|probing)|semiconductor (?:automated |automatic )?test (?:equipment|systems)|"
                 r"metal.organic chemical vapor deposition|ion implantation|reticle inspection|probe stations?|"
                 r"memory test systems?|die.bonding equipment|CMP (?:slurr(?:y|ies)|(?:polishing )?pads?|slurry filters?)|"
                 r"post.CMP clean(?:ing|s)?|deposition precursors?|wafer transport and process carriers?|EUV reticle pods?|"
                 r"front.opening unified pods?|semiconductor (?:liquid|gas) filters?|chemical delivery (?:modules?|subsystems?)|"
                 r"remote plasma generators?|photonic integrated circuits?|vertical.cavity surface.emitting lasers?)\b",re.I)


def rows(path):
    with path.open(encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))


def normalize(value):
    return " ".join(value.replace("\u200b","").replace("\xad","").split())


def location(source):
    path=urlsplit(source)
    match=re.fullmatch(r"/Archives/edgar/data/(\d+)/(\d{18})/([^/]+)",path.path)
    if path.scheme!="https" or path.hostname!="www.sec.gov" or not match:return None
    a=match[2];accession=a[:10]+"-"+a[10:12]+"-"+a[12:]
    return match[1],accession,match[3]


def inventory(db):
    return {r["url"]:dict(r) for r in db.execute("SELECT cik,accession,filed,form,url,active FROM filings")}


def screen(data,cache,candidate_file=None):
    catalog=rows(data/"universe.csv");universe={r["cik"] for r in catalog if r["cik"]}
    tickers={}
    for r in catalog:tickers.setdefault(r["cik"],[]).append(r["ticker"])
    db=sqlite3.connect((data/"filing_research.sqlite3").resolve().as_uri()+"?mode=ro",uri=True)
    db.row_factory=sqlite3.Row
    published=inventory(db)
    documents_by_accession={}
    for path in cache.glob("*.json.gz"):
        if ".exhibits." not in path.name:
            documents_by_accession.setdefault(path.name.split(".",1)[0],[]).append(path)
    scanned=set();annual=set();hits=Counter();matched=set();documents=0;exhibits=0;indexed=set();eligible=0
    candidates=[]
    for f in published.values():
        if not f["active"] or f["cik"] not in universe:continue
        indexed.add(f["cik"]);eligible+=1
        accession=f["accession"]
        primary=cache/(accession+".json.gz")
        for path in documents_by_accession.get(accession,[]):
            with gzip.open(path,"rt",encoding="utf8") as stream:text=" ".join(json.load(stream))
            scanned.add(f["cik"])
            if path==primary:
                documents+=1
                if f["form"] in ANNUAL:annual.add(f["cik"])
            else:exhibits+=1
            lower=text.lower()
            if not any(word in lower for word in ("wafer","semiconductor","lithograph","microchip","probe card","cmp slurry","photonic integrated circuit")):continue
            matches={}
            for m in TERMS.finditer(text):matches.setdefault(m[0].lower(),m)
            if matches:
                matched.add(f["cik"]);hits.update(matches.keys())
                if candidate_file:
                    source=f["url"]
                    if path!=primary:
                        manifest=cache/(accession+".exhibits.json.gz")
                        entries=json.loads(gzip.decompress(manifest.read_bytes())) if manifest.exists() else []
                        source=next((r["url"] for r in entries if hashlib.sha256(r["url"].encode()).hexdigest()[:14] in path.name),"")
                    if source:
                        for term,m in matches.items():
                            candidates.append(dict(tickers=",".join(tickers[f["cik"]]),cik=f["cik"],form=f["form"],filed=f["filed"],
                                                   source=source,term=term,context=normalize(text[max(0,m.start()-100):m.end()+125])))
    db.close()
    if candidate_file:
        with candidate_file.open("w",encoding="utf-8-sig",newline="") as out:
            writer=csv.DictWriter(out,fieldnames="tickers cik form filed source term context".split())
            writer.writeheader()
            writer.writerows(candidates)
    return dict(listings=len(catalog),issuer_ciks=len(universe),indexed_issuers=len(indexed),indexed_filings=eligible,
                screened_issuers=len(scanned),screened_filings=documents,screened_exhibits=exhibits,screened_annual_issuers=len(annual),
                term_match_issuers=len(matched),term_match_ciks=sorted(matched),terms=dict(hits))


def validate(data,cache,require_cache=False):
    catalog={r["ticker"]:r["cik"] for r in rows(data/"universe.csv")}
    base={r["code"]:r for name in ("taxonomy.csv","product_taxonomy.csv","compute_taxonomy.csv") if (data/name).exists() for r in rows(data/name)}
    extra=rows(data/"semiconductor_taxonomy.csv")
    taxonomy={**base,**{r["code"]:r for r in extra}}
    assert len(taxonomy)==len(base)+len(extra),"duplicate taxonomy code"
    for r in extra:assert r["parent"] in taxonomy and all(r.values()),r
    roles=rows(data/"semiconductor_roles.csv");seen=set();sources={};filing_dates={}
    for r in roles:
        assert len(r)==9 and all(r.values()) and catalog.get(r["ticker"])==r["cik"],r
        date.fromisoformat(r["date"])
        doc=location(r["source"])
        assert doc and doc[0]==r["cik"] and r["code"] in taxonomy and r["scope"] in {"company","segment","project"},r
        key=r["ticker"],r["code"]
        assert key not in seen,key
        seen.add(key)
        if r["source"] not in sources:
            cik,accession,name=doc
            primary=cache/(accession+".json.gz")
            subfile=cache.parent/"submissions"/(cik+".json.gz")
            if subfile.is_file():
                sub=json.loads(gzip.decompress(subfile.read_bytes()))["filings"]["recent"]
                if accession in sub["accessionNumber"]:
                    i=sub["accessionNumber"].index(accession)
                    filing_dates[r["source"]]=sub["filingDate"][i]
                    if name!=sub["primaryDocument"][i]:primary=None
            exhibit=cache/(accession+".exhibit."+hashlib.sha256(r["source"].encode()).hexdigest()[:14]+".json.gz")
            paths=[p for p in (primary,exhibit) if p and p.is_file()]
            values=[]
            for p in paths:
                payload=json.loads(gzip.decompress(p.read_bytes()))
                if isinstance(payload,dict):
                    if payload.get("url")!=r["source"]:continue
                    payload=payload.get("blocks",[])
                values.append(normalize(" ".join(payload)))
            indiv=cache.parent/"semiconductor"/accession/name
            if indiv.is_file():values.append(normalize(indiv.read_text(encoding="utf8")))
            sources[r["source"]]=values
        docs=sources[r["source"]]
        if r["source"] in filing_dates:assert r["date"]==filing_dates[r["source"]],r
        if docs or require_cache:assert any(normalize(r["quote"]) in text for text in docs),(r["ticker"],r["code"],r["quote"])
    external=rows(data/"semiconductor_external_roles.csv") if (data/"semiconductor_external_roles.csv").is_file() else []
    ids={(r["ticker"],r["cik"]) for r in rows(data/"exchange_peer_metrics.csv")} if external else set()
    for r in external:
        assert r["cik"] not in catalog.values() and (r["ticker"],r["cik"]) in ids and r["code"] in taxonomy and all(r.values()),r
        assert location(r["source"])[0]==r["cik"] and date.fromisoformat(r["date"])<=date.today(),r
    return {"rows":len(seen),"issuers":len({r["cik"] for r in roles}),"leaf_codes":len({r["code"] for r in roles}),
            "sources":len(sources),"cached_sources":sum(bool(x) for x in sources.values()),"new_taxonomy":len(extra),
            "external_issuers":len({r["cik"] for r in external}),"external_roles":len(external)}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    parser.add_argument("--cache",type=Path,default=ROOT/".cache"/"filing-research"/"texts")
    parser.add_argument("--screen",action="store_true")
    parser.add_argument("--candidate-csv",type=Path,help="Export matching source passages for manual review during a screen")
    parser.add_argument("--require-cache",action="store_true")
    parser.add_argument("--publish",action="store_true",help="Refresh reviewed semiconductor product and supplier roles using the current filing cache")
    args=parser.parse_args()
    if args.publish:
        import sys
        sys.path.insert(0,str(ROOT))
        from tools.semiconductor_products import publish
        result=publish(args.data,args.cache)
        result.update(validate(args.data,args.cache,args.require_cache))
    else:
        result=screen(args.data,args.cache,args.candidate_csv) if args.screen else validate(args.data,args.cache,args.require_cache)
    print(json.dumps(result,ensure_ascii=False))
