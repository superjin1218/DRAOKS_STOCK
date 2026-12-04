"""Read linked earnings or annual exhibits inside the verified accession directory."""
import gzip
import hashlib
import json
import re
from urllib.parse import parse_qs,urljoin,urlsplit

import requests
from lxml import html

from filing_research import PROCESS_VERSION,inspect_filing,open_store

FINANCIAL=re.compile(r"earnings|financial (?:statements|results|report)|results (?:of operations|for the)|quarterly (?:results|report)|interim report|annual (?:report|information form)|management.s discussion|press release",re.I)


def eligible(record,blocks):
    form=record["form"].removesuffix("/A")
    if form=="40-F":
        return True
    if form=="8-K":
        return "2.02" in record.get("items","")
    if form!="6-K":
        return False
    text=" ".join(blocks[:80])[:18000]
    return bool(FINANCIAL.search(text) and not re.search(r"monthly (?:return|report)|daily (?:share|buyback)|purchase of own shares",text,re.I))


def links(content,primary):
    root=html.fromstring(content,parser=html.HTMLParser(recover=True,huge_tree=True))
    folder=primary.rsplit("/",1)[0]+"/"
    choices={}
    for a in root.xpath("//a[@href]"):
        link=urljoin(primary,a.get("href","")).split("#")[0]
        part=urlsplit(link)
        if part.netloc==urlsplit(primary).netloc and part.path=="/ix":
            target=parse_qs(part.query).get("doc",[])
            if len(target)==1 and target[0].startswith("/Archives/"):
                link=urljoin(primary,target[0])
                part=urlsplit(link)
        if not link.startswith(folder) or part.query or not re.fullmatch(r"[A-Za-z0-9_.%+-]+\.(?:html?|pdf)",link[len(folder):],re.I) or link==primary:
            continue
        row=a.xpath("ancestor::tr[1]")
        passage=" ".join((row[0] if row else a).text_content().split())
        if not passage or re.search(r"\bconsent\b|power of attorney|certification|exhibit\s*10\.|employment agreement",passage,re.I):
            continue
        match=re.search(r"\b(?:EX[- ]?|Exhibit\s*)?99(?:[.\-_]?(\d{1,2}))?\b",passage,re.I)
        if not match and not re.search(r"(?:exhibit|exh?|ex)[-_]?99",link[len(folder):],re.I):
            continue
        suffix=int(match[1]) if match and match[1] else 1
        score=(0 if FINANCIAL.search(passage) else 3,suffix,link)
        choices[link]=(score,dict(url=link,label=passage[:220]))
    return [d for _,d in sorted(choices.values())[:3]]


def collect(data,cache,record,blocks,raw,get,parse,write):
    acc=record["accession"]
    def checked():
        with open_store(data) as db:
            db.execute("INSERT OR REPLACE INTO exhibit_scan VALUES (?,1)",(acc,))
    if not eligible(record,blocks):
        if record["form"].removesuffix("/A") in {"6-K","40-F","8-K"}:
            checked()
        return
    canadian_annual=record["form"].removesuffix("/A")=="40-F"
    manifest=cache/(acc+".exhibits.json.gz")
    checked_index=cache/(acc+".exhibit-index-v2")
    if manifest.exists() and (not canadian_annual or checked_index.exists()):
        docs=json.loads(gzip.decompress(manifest.read_bytes()))
    else:
        docs=links(raw,record["url"]) if raw and not canadian_annual else []
        if not docs:
            try:
                index=record["url"].rsplit("/",1)[0]+"/"+acc+"-index.htm"
                docs=links(get(index),record["url"])
                if not docs and raw:
                    docs=links(raw,record["url"])
            except (requests.RequestException,ValueError,OSError,RuntimeError):
                return
        write(manifest,gzip.compress(json.dumps(docs).encode()))
        if canadian_annual:
            write(checked_index,b"2")
    if not docs:
        checked()
        return
    with open_store(data) as db:
        completed={r[0] for r in db.execute("SELECT url FROM reviewed_exhibits WHERE accession=? AND status='reviewed' AND version>=?",(acc,PROCESS_VERSION))}
        if canadian_annual:
            authoritative={d["url"] for d in docs}
            stale=[(acc,url) for url, in db.execute("SELECT url FROM reviewed_exhibits WHERE accession=? AND status='indexed'",(acc,)) if url not in authoritative]
            db.executemany("DELETE FROM reviewed_exhibits WHERE accession=? AND url=? AND status='indexed'",stale)
        db.executemany("INSERT OR IGNORE INTO reviewed_exhibits VALUES (?,?,?,?,?)",
                       [(acc,d["url"],d["label"],"indexed",0) for d in docs])
        db.execute("INSERT OR REPLACE INTO exhibit_scan VALUES (?,1)",(acc,))
    for d in docs:
        url=d["url"]
        if url in completed:
            continue
        path=cache/(acc+".exhibit."+hashlib.sha256(url.encode()).hexdigest()[:14]+".json.gz")
        try:
            if path.exists():
                passages=json.loads(gzip.decompress(path.read_bytes()))
            else:
                if url.lower().endswith(".pdf"):
                    try:
                        import fitz
                    except ImportError:
                        continue
                    with fitz.open(stream=get(url),filetype="pdf") as book:
                        passages=[" ".join(block[4].split()) for page in book for block in page.get_text("blocks")
                                  if isinstance(block[4],str) and block[4].strip()]
                else:
                    passages=parse(get(url))
                if sum(map(len,passages))<350:
                    continue
                write(path,gzip.compress(json.dumps(passages,ensure_ascii=False).encode(),compresslevel=3))
            inspect_filing(data,{**record,"exhibit_url":url,"exhibit_label":d["label"]},passages)
        except (requests.RequestException,ValueError,OSError,RuntimeError):
            continue
