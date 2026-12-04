"""Refresh issuer filing inventories and primary texts, resumably, at SEC fair-access speed."""
import argparse
import csv
import gzip
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from email.utils import parsedate_to_datetime
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path

import requests
from lxml import etree, html

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from filing_research import PROCESS_VERSION, open_store, register_filings, inspect_filing, priority_table

PILOTS="MU AXTI LRCX EWBC EQIX SBLK FSLR ANDE NVDA AMAT KLAC ASML INTC TSM AMD AAPL NFLX AMZN".split()
HEADERS={"User-Agent":os.environ.get("SEC_USER_AGENT","DRAKOS/1.0 (personal equity research; Python requests)"),
         "Accept-Encoding":"gzip, deflate","Accept":"application/json,text/html,*/*"}
_pace=threading.Lock()
_next=0
_hold={}


def retry_seconds(value):
    try:
        return max(0,int(value or 0))
    except (TypeError,ValueError):
        try:
            return max(0,int(parsedate_to_datetime(value).timestamp()-time.time()))
        except (TypeError,ValueError,OverflowError):
            return 0


def get(url):
    global _next
    domain=url.split("/")[2]
    with _pace:
        if _hold.get(domain,0)>time.monotonic():
            raise RuntimeError("source rate limited")
        time.sleep(max(0,_next-time.monotonic()))
        _next=time.monotonic()+.28
    response=requests.get(url,headers=HEADERS,timeout=(7,40))
    if response.status_code==429:
        with _pace:
            _hold[domain]=time.monotonic()+max(60,retry_seconds(response.headers.get("Retry-After")))
    response.raise_for_status()
    return response.content


def write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as stream:
        tmp=Path(stream.name)
        stream.write(data)
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def inventory(data, cache, issuer):
    ticker,cik=issuer["ticker"],issuer["cik"]
    if not cik:
        return
    path=cache/(cik+".json.gz")
    if path.exists() and time.time()-path.stat().st_mtime<22*3600:
        raw=json.loads(gzip.decompress(path.read_bytes()))
    else:
        raw=json.loads(get("https://data.sec.gov/submissions/CIK"+cik.zfill(10)+".json"))
        if int(raw["cik"])!=int(cik):
            raise ValueError("issuer mismatch")
        write(path,gzip.compress(json.dumps(raw,separators=(",",":")).encode(),compresslevel=4))
    register_filings(data,issuer,raw)


def _blocks(content):
    root=html.fromstring(content,parser=html.HTMLParser(recover=True,huge_tree=True))
    for node in root.xpath("//*[local-name()='script' or local-name()='style' or local-name()='header' or contains(name(),'hidden') or contains(translate(@style,' ',''),'display:none')]"):
        node.drop_tree()
    values=[]
    # itertext preserves words inside inline XBRL facts. Use a line for each
    # heading/paragraph or data row, including presentations with div-only slides.
    accepted={"tr","p","div","h1","h2","h3","h4","li","font","span"}
    containers=accepted-{"font","span"}
    inline_ancestors={"p","div","li","font","span"}
    table_depth=inline_depth=0
    for event,node in etree.iterwalk(root,events=("start","end")):
        if not isinstance(node.tag,str):
            continue
        tag=node.tag.lower()
        if event=="end":
            table_depth-=tag=="tr"
            inline_depth-=tag in inline_ancestors
            continue
        in_table=table_depth
        in_inline=inline_depth
        table_depth+=tag=="tr"
        inline_depth+=tag in inline_ancestors
        if tag not in accepted or (tag in {"font","span"} and in_inline):
            continue
        if tag!="tr" and (in_table or any(isinstance(x.tag,str) and x.tag.lower() in containers for x in node)):
            continue
        text=" ".join(node.text_content().split())
        if 2<=len(text)<=32000 and (not values or values[-1]!=text):
            values.append(text)
    if sum(map(len,values))<500:
        text=" ".join(root.text_content().split())
        values=re.split(r"(?<=[.!?])\s+(?=[A-Z])",text)
    return values


def fetch_doc(data,cache,record):
    rec=dict(record)
    path=cache/(rec["accession"]+".json.gz")
    raw=None
    if path.exists():
        blocks=json.loads(gzip.decompress(path.read_bytes()))
    else:
        raw=get(rec["url"])
        blocks=_blocks(raw)
        if len(" ".join(blocks))<350:
            raise ValueError("no readable filing text")
        write(path,gzip.compress(json.dumps(blocks,ensure_ascii=False,separators=(",",":")).encode(),compresslevel=3))
    inspect_filing(data,rec,blocks)
    if rec["form"].removesuffix("/A") in {"10-K","10-Q","20-F","40-F"}:
        from shareholder import record_policy
        record_policy(rec["cik"],data,blocks,rec["filed"],rec["url"])
    from tools.filing_exhibits import collect as collect_exhibits
    collect_exhibits(data,cache,rec,blocks,raw,get,_blocks,write)


def batch(fn,values,workers,label):
    def attempt(value):
        try:
            fn(value)
            return True
        except (ValueError,RuntimeError,OSError,requests.RequestException,sqlite3.Error) as exc:
            if not isinstance(exc,RuntimeError):
                print(label,value.get("ticker") or value.get("accession"),str(exc)[:150],flush=True)
            return False
    done=0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i,ok in enumerate(pool.map(attempt,values),1):
            done+=ok
            if i%100==0 or i==len(values):
                print(label,i,"/",len(values),"processed",done,flush=True)
    return done


def collect(data,cache,workers,only,limit):
    cache.mkdir(parents=True,exist_ok=True)
    for name in ("submissions","texts"):
        (cache/name).mkdir(exist_ok=True)
    roster=list(csv.DictReader((data/"universe.csv").open(encoding="utf-8-sig")))
    roster=sorted(roster,key=lambda r:PILOTS.index(r["ticker"]) if r["ticker"] in PILOTS else 999)
    if only:
        roster=[r for r in roster if r["ticker"] in only]
    if limit:
        roster=roster[:limit]
    issuers={r["cik"] or r["ticker"]:r for r in reversed(roster)}
    unique=sorted(issuers.values(),key=lambda r:PILOTS.index(r["ticker"]) if r["ticker"] in PILOTS else 999)
    with open_store(data) as db:
        current={r[0] for r in db.execute("SELECT cik FROM issuers WHERE checked=?",(date.today().isoformat(),))}
    def due(issuer):
        cik=issuer["cik"]
        path=cache/"submissions"/(cik+".json.gz")
        return bool(cik and (cik not in current or not path.is_file() or time.time()-path.stat().st_mtime>=22*3600))
    last_index=0
    def refresh_peers():
        nonlocal last_index
        step=subprocess.run([sys.executable,"-X","utf8",str(ROOT/"tools"/"build_peer_screen.py"),
                   "--data",str(data)],capture_output=True,text=True,encoding="utf-8",errors="replace")
        print("paired filing screen",step.stdout.strip() if step.returncode==0 else
              "retry at next checkpoint: "+step.stderr[-500:],flush=True)
        last_index=time.monotonic()
    def requested():
        if only or limit:
            return
        with open_store(data) as db:
            priority_table(db)
            todo=list(db.execute("SELECT cik,requested FROM filing_priority WHERE requested>processed ORDER BY requested LIMIT 2"))
        found=False
        for cik,stamp in todo:
            issuer=issuers.get(cik)
            if issuer:
                if due(issuer):
                    batch(lambda item:inventory(data,cache/"submissions",item),[issuer],1,"focus inventory")
                with open_store(data) as db:
                    records=[dict(r) for r in db.execute("""SELECT * FROM filings WHERE active=1 AND cik=?
                        AND (status!='reviewed' OR version<?) ORDER BY priority,filed DESC LIMIT 6""",(cik,PROCESS_VERSION))]
                if records:
                    batch(lambda rec:fetch_doc(data,cache/"texts",rec),records,workers,"focus "+issuer["ticker"])
                    found=True
            with open_store(data) as db:
                db.execute("UPDATE filing_priority SET processed=? WHERE cik=? AND requested=?",(time.time(),cik,stamp))
        if found and time.monotonic()-last_index>=120:
            refresh_peers()
    def documents(group, band):
        with open_store(data) as db:
            db.execute("CREATE TEMP TABLE batch_cik(cik TEXT PRIMARY KEY)")
            db.executemany("INSERT OR IGNORE INTO batch_cik VALUES (?)",[(r["cik"],) for r in group if r["cik"]])
            records=[dict(r) for r in db.execute("""SELECT f.* FROM filings f JOIN batch_cik b ON b.cik=f.cik
                WHERE active=1 AND priority BETWEEN ? AND ? AND (status!='reviewed' OR version<? OR EXISTS(
                  SELECT 1 FROM reviewed_exhibits x WHERE x.accession=f.accession AND x.status!='reviewed')
                  OR ((f.form IN ('6-K','6-K/A','40-F','40-F/A') OR (f.form LIKE '8-K%' AND f.items LIKE '%2.02%'))
                      AND NOT EXISTS(SELECT 1 FROM exhibit_scan s WHERE s.accession=f.accession)))
                ORDER BY priority,filed DESC""",(*band,PROCESS_VERSION))]
        for i in range(0,len(records),250):
            sample=records[i:i+250]
            for offset in range(0,len(sample),25):
                requested()
                batch(lambda rec:fetch_doc(data,cache/"texts",rec),sample[offset:offset+25],workers,"documents")
            if band==(0,0):
                # A failed comparison refresh must not discard progress or halt
                # the independent, durable SEC filing inventory.
                refresh_peers()
    pilots=[r for r in unique if r["ticker"] in PILOTS]
    others=[r for r in unique if r["ticker"] not in PILOTS]
    # Issue discovery and reviews in bounded groups. Restarting after interruption
    # resumes at the missing filing rows. Already registered, fresh inventories
    # do not re-enter thousands of write transactions on each restart.
    pilot_due=[item for item in pilots if due(item)]
    if pilot_due:
        batch(lambda item:inventory(data,cache/"submissions",item),pilot_due,workers,"inventory")
    requested()
    documents(pilots,(0,0))
    documents(pilots,(1,3))
    ready=[item for item in others if not due(item)]
    documents(ready,(0,0))
    needs=[item for item in others if due(item)]
    for offset in range(0,len(needs),150):
        group=needs[offset:offset+150]
        batch(lambda item:inventory(data,cache/"submissions",item),group,workers,"inventory")
        documents(group,(0,0))
    documents(others,(1,3))
    if not only and not limit and (data/"financials_10y.zip").is_file():
        from tools.build_industry_metrics import build as index_metrics
        from peer_screen import build as index_peers
        print("industry observations",index_metrics(data),"peer coverage",index_peers(data),flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data",type=Path,default=ROOT/"data")
    p.add_argument("--cache",type=Path,default=ROOT/".cache"/"filing-research")
    p.add_argument("--workers",type=int,default=4)
    p.add_argument("--tickers",nargs="*")
    p.add_argument("--limit",type=int)
    p.add_argument("--repeat-hours",type=float,default=0)
    args=p.parse_args()
    while True:
        collect(args.data,args.cache,max(1,min(args.workers,6)),set(args.tickers or []),args.limit)
        if args.repeat_hours<=0:
            break
        time.sleep(max(3600,args.repeat_hours*3600))
