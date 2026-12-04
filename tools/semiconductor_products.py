"""Rebuild dated product roles from the issuer's own cached SEC report."""
import csv
import gzip
import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

from market_data import _csv,_write_csv

FIELDS="ticker cik code stage detail date source quote scope".split()
COVERAGE="ticker cik initial_broad nasdaq_semiconductors sec_sic3674 documents verified_roles refreshed_roles unmatched status source".split()
BASELINE=set("ADI AIP ALAB ALMU AMBA AOSL ASTI ATOM BZAI CBRS CRUS DIOD GSIT GUER ICG INTC IPWR KOPN LAES LEDS LPTH LSCC MOBX MPWR MRAM MTSI MXL NA NLST NVEC NVTS NXT ON PENG PRSO SEDG SHLS SIMO SKHY SLAB SMTC SMTK SPCB SWKS SYNA TSEM TXN VIAV".split())
OWN=re.compile(r"\b(?:we|our|the company|the group|its products?|our products)\b",re.I)
OFFER=re.compile(r"design|develop|produc|manufactur|market|sell|sold|license|offer|suppl|introduc|launch|provide|our portfolio|processing platform|solutions? include",re.I)
REJECT=re.compile(r"we (?:compete with|purchase|rely on) |our (?:customers|competitors|suppliers) (?:use|produce|manufacture|include)|investors should|if we fail|inability to|could adversely|forward.looking|may not be able|could have a material|may result in|supply shortages|may not succeed|armed forces|conflict in|risk factors|accounted for under|subject to sanctions|discontinued operations|received a subpoena|annual growth rate|third.party (?:vendor|supplier)|infringement proceedings",re.I)
SENT=re.compile(r"(?<!U\.S\.)(?<!Inc\.)(?<!Ltd\.)(?<=[.!?])\s+(?=[A-Z])")
PRIMARY_CLAIM=re.compile(r"\b(?:we|the company|the group|our company) (?:also |primarily |currently )?(?:design|manufacture|develop|produce|provide|supply|offer|market|sell|license|began volume production|are a(?:n)? (?:leading |global |independent |fabless )*(?:designer|developer|provider|manufacturer))|\bour (?:[^.;]{0,35} )?(?:products?|portfolio|product families|product lines?|platform|solutions?|business|segment) (?:include|consist|comprise|offers?|provide|encompass|delivers?)|\b(?:we|our) (?:supply|sell)\b",re.I)
WEAK=re.compile(r"risk factor|our competitors|market is expected|are expected to grow|our expectations|our product mix|competitive pressures|may allow those|if demand|we believe that, although|the performance of third parties|environmental product declaration|footprint certifications|liability|standard warranty|materially adversely|our success in|new opportunities|gross margin percentage|consolidated gross margin|risk that|the risks associated|audit committee|section 404|historical sales have|our ability to|our failure to|as a result of the|may decide to|equity.method|manufacturing partner may|competition, including",re.I)


def _texts(data,cache,cik):
    with sqlite3.connect((data/"filing_research.sqlite3").resolve().as_uri()+"?mode=ro",uri=True) as db:
        db.row_factory=sqlite3.Row
        fs=[dict(x) for x in db.execute("""SELECT accession,filed,form,url FROM filings WHERE cik=? AND active=1
                AND form IN ('10-K','10-Q','20-F','40-F','6-K','10-K/A','20-F/A','40-F/A','F-1','S-1','424B4')
                ORDER BY filed DESC""",(cik,))]
    for doc in fs:
        ac=doc["accession"]
        paths=[(cache/(ac+".json.gz"),doc["url"])]
        manifest=cache/(ac+".exhibits.json.gz")
        if manifest.is_file():
            for x in json.loads(gzip.decompress(manifest.read_bytes())):
                u=x["url"];key=hashlib.sha256(u.encode()).hexdigest()[:14]
                paths.append((cache/(ac+".exhibit."+key+".json.gz"),u))
        for p,u in paths:
            if p.is_file():
                obj=json.loads(gzip.decompress(p.read_bytes()))
                yield {**doc,"url":u},obj if isinstance(obj,list) else obj.get("blocks",[])


def excerpts(text):
    for block in text:
        if not 20<=len(block)<=12000:continue
        normalized=" ".join(block.replace("\u00ad","").replace("\u200b","").split())
        for s in SENT.split(normalized):
            if 20<=len(s)<=1250:
                yield s


def choose(documents,rule,checked=None):
    anchor=re.compile(rule["pattern"],re.I)
    best=None
    verified=None
    for doc,sentences in documents:
        if checked and doc["url"]==checked["source"] and doc["filed"]==checked["date"] and any(checked["quote"] in s for s in sentences):
            verified=doc,checked["quote"]
        for s in sentences:
            if REJECT.search(s) or WEAK.search(s) or not anchor.search(s):continue
            if rule.get("required") and not re.search(rule["required"],s,re.I):continue
            self_claim=bool(OWN.search(s))
            offering=bool(OFFER.search(s))
            if not (self_claim or offering or rule.get("branded")=="yes"):continue
            primary=bool(PRIMARY_CLAIM.search(s))
            subject=bool(re.search(r"(?:our|the company's|the company’s) (?:[A-Za-z0-9®™-]+ ){0,2}"+r"(?:"+rule["pattern"]+r")",s,re.I))
            if not primary and not self_claim and not re.search(r"designs?|manufactur(?:e|es)|develops?|supplies|produces?|sales|revenue",s,re.I) and rule.get("branded")!="yes":continue
            if len(s)>680:
                match=anchor.search(s);left=max(0,match.start()-125);right=min(len(s),match.end()+150)
                a=s.find(" ",left) if left else 0
                b=s.rfind(" ",0,right) if right<len(s) else right
                s=s[a:b].strip()
            score=(primary,subject,self_claim and offering,offering,doc["form"] in {"10-K","20-F","40-F","424B4"},
                   doc["filed"],len(s)<420,len(s)<690)
            if not best or score>best[0]:
                best=score,doc,s
    if verified and (not best or verified[0]["filed"]>=best[1]["filed"] or not PRIMARY_CLAIM.search(best[2])):
        return verified
    return best[1:] if best else None


def publish(data,cache):
    catalog={r["ticker"]:r for r in _csv(data/"universe.csv")}
    group=defaultdict(list)
    checked={(r["ticker"],r["code"]):r for r in _csv(data/"semiconductor_checked_passages.csv")}
    for r in _csv(data/"semiconductor_product_rules.csv"):
        for sym in r["tickers"].split():group[sym].append(r)
    nasdaq={r["ticker"] for r in _csv(data/"nasdaq_industries.csv") if r["industry"]=="Semiconductors"}
    with sqlite3.connect(data/"filing_research.sqlite3") as db:
        sic={r[0] for r in db.execute("SELECT ticker FROM issuers WHERE sic='3674'")}
    old={(r["ticker"],r["code"]):r for r in _csv(data/"semiconductor_roles.csv")
         if catalog.get(r["ticker"],{}).get("cik")==r["cik"]}
    # Earlier screens grouped POET's component with customer-assembled transceivers.
    old.pop(("POET","TECH.NET.OPT"),None)
    audit=[]
    names=sorted(nasdaq|sic|set(group)|{x[0] for x in old})
    for sym in names:
        if sym not in catalog:continue
        c=catalog[sym]["cik"]
        docs=[(doc,list(excerpts(bs))) for doc,bs in _texts(data,cache,c)]
        n=0;unmatched=[]
        for rule in group.get(sym,[]):
            best=choose(docs,rule,checked.get((sym,rule["code"])))
            if not best:
                unmatched.append(rule["code"])
                if docs:old.pop((sym,rule["code"]),None)
                continue
            doc,quote=best
            role=dict(ticker=sym,cik=c,code=rule["code"],stage=rule["stage"],detail=rule["detail"],
                     scope=rule["scope"],date=doc["filed"],source=doc["url"],quote=quote)
            old[sym,role["code"]]=role;n+=1
        prior=[r for (t,_),r in old.items() if t==sym]
        audit.append(dict(ticker=sym,cik=c,initial_broad=int(sym in BASELINE),nasdaq_semiconductors=int(sym in nasdaq),
                          sec_sic3674=int(sym in sic),documents=len(docs),verified_roles=len(prior),refreshed_roles=n,
                          unmatched="|".join(unmatched),status="verified" if prior else "awaiting_source" if not docs else "needs_review",
                          source=max(prior,key=lambda r:r["date"])["source"] if prior else docs[0][0]["url"] if docs else ""))
    _write_csv(data/"semiconductor_roles.csv",FIELDS,sorted(old.values(),key=lambda r:(r["ticker"],r["code"])))
    _write_csv(data/"semiconductor_coverage.csv",COVERAGE,audit)
    return dict(candidates=len(audit),baseline=len(BASELINE),baseline_verified=sum(int(r["initial_broad"]) for r in audit if r["verified_roles"]),
                issuers=sum(1 for r in audit if r["verified_roles"]),roles=len(old),unmatched_rules=sum(len(r["unmatched"].split("|")) for r in audit if r["unmatched"]))
