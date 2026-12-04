"""Publish independently reported basic EPS numerators from the local EDGAR review archive."""
import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
import csv
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from market_data import _csv, _csv_bytes
from shareholder_eps import dates_for, extract, tables, FIELDS
from tools.collect_product_passages import sources, payload
from tools.review_listed_businesses import paths_for


def build(base, dest, symbols=(), recheck=None):
    roster={r["cik"]:r["ticker"] for r in reversed(_csv(base/"universe.csv")) if r["cik"]}
    _,docs,_=sources(base)
    cache=base.parent/".cache/filing-research/texts"
    tally=Counter()
    comparisons=Counter()
    with ExitStack() as opened:
        packed=opened.enter_context(zipfile.ZipFile(base/"financials_10y.zip"))
        old=opened.enter_context(zipfile.ZipFile(base/"shareholder_10y.zip"))
        candidates=[opened.enter_context(zipfile.ZipFile(p)) for p in (recheck or [])]
        fd,name=tempfile.mkstemp(suffix=".building",dir=dest.parent)
        os.close(fd)
        try:
            with zipfile.ZipFile(name,"w",compression=zipfile.ZIP_DEFLATED) as out:
                for cik,ticker in roster.items():
                    if symbols and ticker not in symbols:continue
                    allowed=None
                    if candidates:
                        allowed=set()
                        for item in candidates:
                            if f"{cik}/facts.csv" in item.NameToInfo:
                                with item.open(f"{cik}/facts.csv") as f:
                                    allowed.update(r["source"] for r in csv.DictReader(io.TextIOWrapper(f,encoding="utf-8-sig")))
                        if not allowed:continue
                    contexts=None;cells=[];reviewed=set()
                    for f in docs.get(cik,()):
                        form=f["form"].removesuffix("/A")
                        if form not in {"10-K","10-Q","20-F","40-F","6-K","8-K"}:continue
                        for url,path in paths_for(cache,f):
                            if allowed is not None and url not in allowed:continue
                            if url in reviewed or not path.is_file(): continue
                            reviewed.add(url)
                            blocks=payload(path,url)
                            if not any(tables(blocks,form)):continue
                            if contexts is None:contexts=dates_for(base,cik,packed)
                            cells.extend(extract(blocks,form,f["filed"],url,contexts))
                    tally["documents"]+=len(reviewed)
                    if reviewed:tally["issuers"]+=1
                    if not cells:continue
                    prior=_csv(base/cik/"shareholder_facts.csv")+_csv(base/cik/"shareholder_supplement.csv")
                    if f"{cik}/facts.csv" in old.NameToInfo:
                        with old.open(f"{cik}/facts.csv") as f:
                            prior.extend(x for x in csv.DictReader(io.TextIOWrapper(f,encoding="utf-8-sig")) if x["metric"]=="cash_income")
                    known=defaultdict(set)
                    for r in prior:
                        if r["metric"]=="cash_income":known[r["start"],r["end"],r["currency"]].add(float(r["value"]))
                    for r in cells:
                        seen=known[r["start"],r["end"],r["currency"]]
                        comparisons["matches" if r["value"] in seen else "new_period" if not seen else "disagrees"]+=1
                    tally["issuers_with_eps_notes"]+=1
                    tally["reported_numerators"]+=len(cells)
                    out.writestr(f"{cik}/facts.csv",_csv_bytes(FIELDS,cells))
                manifest={"screen":dict(tally),"comparison":dict(comparisons)}
                if candidates:manifest["full_screen"]=json.loads(candidates[0].read("manifest.json"))["screen"]
                out.writestr("manifest.json",json.dumps(manifest))
            os.replace(name,dest)
        finally:
            if os.path.exists(name):os.unlink(name)
    print(manifest,flush=True)


if __name__=="__main__":
    cmd=argparse.ArgumentParser(description=__doc__)
    cmd.add_argument("--data",type=Path,default=ROOT/"data")
    cmd.add_argument("--dest",type=Path)
    cmd.add_argument("--symbols",nargs="+")
    cmd.add_argument("--recheck",type=Path,nargs="+",help="Restrict validation to sources in earlier screens.")
    args=cmd.parse_args()
    if args.symbols and not args.dest:cmd.error("A subset export needs a separate --dest.")
    build(args.data,args.dest or args.data/"shareholder_eps.zip",args.symbols,args.recheck)
