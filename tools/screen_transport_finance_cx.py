"""Screen active issuer filings for operating evidence behind the transport, lending, and CX roles."""
import argparse
from collections import defaultdict
import gzip
import json
from pathlib import Path
import re
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from market_data import _csv, _write_csv
from tools.collect_product_passages import payload, sources, SENTENCE
from tools.review_listed_businesses import paths_for

RULES={
    "passenger":r"scheduled (?:passenger|air|domestic|flight)|passenger (?:air |flight |and cargo )?(?:transport|service|revenues?)|air transportation|transport(?:ing)? passengers|low[- ](?:cost|fare) (?:passenger |scheduled )?(?:airline|carrier)|operates? (?:a |the )?(?:passenger |commercial |scheduled )?airline|passenger airline|passenger operations|charter (?:flight|air|passenger)",
    "regional":r"capacity purchase (?:agreements?|contracts?)|capacity purchase arrangements?|fixed[- ]fee flying|regional air(?:line| carrier| service)s?|regional flying|regional aircraft under",
    "cargo":r"cargo (?:revenues?|transportation|services?|carriers?|flights?|operations?|capacity on|charter|aircraft)|air cargo|transport(?:ation)? (?:of )?(?:freight|cargo)|(?:overnight|contract|express) air cargo|freighter aircraft",
    "recreation":r"(?:recreation(?:al)?|marine|boat|powersports|RV|recreational vehicle) (?:vehicle )?(?:retail |installment |consumer )?(?:financ(?:e|ing)|loans?|lending|credit)|loans? (?:secured by|on|for the purchase of|to financ[e]) .{0,55}(?:boats|recreational vehicles)|(?:boat|recreational vehicle) dealers?|(?:loans?|financing) (?:for|to) [^.;]{0,50}(?:boats|recreational vehicles)",
    "home":r"home[- ]improvement (?:installment |consumer )?(?:loans?|lending|financing)|(?:financing|loans) for home improvements",
    "cxops":r"contact cent(?:er|re) (?:outsourcing|services|operations|delivery)|call cent(?:er|re) (?:outsourcing|services|operations)|(?:CX|customer experience) (?:operations?|outsourcing|business process outsourcing|operational and managed services|management services|delivery)|outsourced (?:contact cent(?:er|re)|customer (?:care|service|support))|(?:provid(?:e[sd]?|ing)|outsourc(?:e[sd]?|ing)) (?:digital |omnichannel |outsourced )?customer (?:care|service|support)|customer experience (?:technology and services outsourcing|outsourcing)|customer (?:care|service) business process",
    "cxbuild":r"contact cent(?:er|re) as a service|CCaaS|(?:contact cent(?:er|re)|customer experience|CX) (?:technology|consult(?:ing|ancy)|transformation|systems integration|implementations?)|(?:design|implement|integrat|deploy).{0,65}(?:customer engagement platforms?|contact cent(?:er|re)s?|customer experience technologies)",
}
FAST={
    "passenger":(b"passenger",b"scheduled air",b"low-cost carrier",b"low-fare airline"),
    "regional":(b"capacity purchase",b"regional airline",b"regional carrier",b"fixed-fee flying"),
    "cargo":(b"air cargo",b"cargo revenue",b"cargo flight",b"cargo capacity",b"cargo operations",b"cargo aircraft",b"freighter aircraft"),
    "recreation":(b"recreation",b"boat loan",b"boat financing",b"marine lending",b"marine loan",b"powersports loan",b"rv loan"),
    "home":(b"home improvement loan",b"home improvement lending",b"home improvement financ",b"home-improvement loan",b"financing for home improvements"),
    "cxops":(b"contact center",b"contact centre",b"call center",b"call centre",b"customer experience",b"cx operations",b"outsourced customer",b"customer care"),
    "cxbuild":(b"ccaas",b"contact center",b"contact centre",b"customer experience",b"customer engagement platform",b"cx consulting"),
}
MATCH={k:re.compile(v,re.I) for k,v in RULES.items()}
OWN=re.compile(r"\b(?:we|our|the company|our bank|our subsidiary)\b",re.I)
ACTION=re.compile(r"\b(?:operat\w*|provid\w*|originat\w*|specializ\w*|earn\w*|deriv\w*|generat\w*|lend\w*|offer\w*|servic\w*|implement\w*|deliver\w*|revenue\w*|sales|business|segment|portfolio|transport\w*|customers?)\b",re.I)
BAD=re.compile(r"\b(?:we may|could|our competitor|agreements? to acquire|potential acquisition|plan to|would|intend to|might|if we|might|used to|sold our|we sold|we terminated|financial statements|forward.looking|methodolog|income tax|credit losses|allowance for|charge.offs?|non-performing|custodian|risk factor|materially adversely)\b",re.I)
FIELDS="ticker cik family source date form quote".split()


def scan(data,destination):
    issuers,docs,_=sources(data)
    roster={r["cik"]:r for r in reversed(_csv(data/"universe.csv")) if r["cik"]}
    cache=data.parent/".cache"/"filing-research"/"texts"
    results=[];examined=set();companies=set()
    for cik,item in roster.items():
        if issuers.get(cik,{}).get("sic")=="6770":continue
        ticker=item["ticker"]
        for d in docs.get(cik,()):
            for url,path in paths_for(cache,d):
                if url in examined or not path.is_file():continue
                examined.add(url);companies.add(cik)
                body=gzip.decompress(path.read_bytes())
                lower=body.lower()
                families=[k for k,terms in FAST.items() if any(w in lower for w in terms)]
                if not families:continue
                blocks=json.loads(body)
                if isinstance(blocks,dict):
                    if blocks.get("url")!=url:continue
                    blocks=blocks.get("blocks",[])
                selected=defaultdict(list)
                for block in blocks:
                    if not isinstance(block,str) or not 45<len(block)<25000:continue
                    raw=block.lower().encode()
                    subset=[k for k in families if any(w in raw for w in FAST[k])]
                    if not subset:continue
                    for sentence in SENTENCE.split(block):
                        s=sentence.strip()
                        if not 40<=len(s)<=900 or BAD.search(s) or not ACTION.search(s):continue
                        for k in subset:
                            if not MATCH[k].search(s):continue
                            score=4*bool(OWN.search(s))+3*bool(re.search(r"\b(?:we (?:operate|originate|provide|offer|earn)|our business|our .{0,16} (?:revenue|business)|consists of|originates? .*(?:loans|financing)|provide[s]? .*(?:outsourcing|CCaaS)|generated from)\b",s,re.I))+bool(len(s)<420)
                            selected[k].append((score,s))
                for k,opts in selected.items():
                    kept=sorted(dict((s,v) for v,s in opts).items(),key=lambda a:-a[1])[:5]
                    for s,_ in kept:results.append(dict(ticker=ticker,cik=cik,family=k,source=url,date=d["filed"],form=d["form"],quote=s))
    _write_csv(destination,FIELDS,results)
    return dict(issuers_screened=len(companies),documents_screened=len(examined),candidates=len(results),candidate_issuers=len({r["cik"] for r in results}))


def verify(data):
    from tools.review_listed_businesses import FIELDS as role_fields

    rows = _csv(data / "transport_finance_cx_roles.csv")
    if not rows or list(rows[0]) != role_fields:
        raise ValueError("Missing published roles or unexpected CSV schema")
    _, documents, _ = sources(data)
    cache = data.parent / ".cache" / "filing-research" / "texts"
    roster = {(r["cik"], r["ticker"]) for r in _csv(data / "universe.csv")}
    terms = {r["code"] for r in _csv(data / "transport_finance_cx_taxonomy.csv")}
    ciks = {r["cik"] for r in rows}
    active = {}
    for cik in ciks:
        for doc in documents.get(cik, []):
            for url, path in paths_for(cache, doc):
                active[cik, url, doc["filed"]] = path

    checked = {}
    seen = set()
    for row in rows:
        role = row["cik"], row["code"]
        source = row["cik"], row["source"], row["date"]
        label = f'{row["ticker"]} {row["code"]}'
        if (row["cik"], row["ticker"]) not in roster or row["code"] not in terms:
            raise ValueError(f"Unrecognized issuer or taxonomy code for {label}")
        if role in seen or row["scope"] not in {"company", "segment"}:
            raise ValueError(f"Duplicate or incorrectly scoped role for {label}")
        if source not in active:
            raise ValueError(f"Source is no longer active for {label}: {row['source']}")
        seen.add(role)
        if source not in checked:
            checked[source] = payload(active[source], row["source"])
        quote = row["quote"]
        if not quote.strip() or not any(quote in block for block in checked[source]):
            raise ValueError(f"Quote does not match the active filing for {label}")
    return dict(roles=len(rows), issuers=len(ciks), documents=len(checked), codes=len(terms))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    parser.add_argument("--candidates",type=Path)
    parser.add_argument("--verify",action="store_true")
    args=parser.parse_args()
    if args.candidates:print(scan(args.data,args.candidates))
    if args.verify or not args.candidates:print(verify(args.data))
