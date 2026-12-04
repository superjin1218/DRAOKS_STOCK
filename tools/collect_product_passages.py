"""Select issuer-owned product and revenue descriptions from the local EDGAR text archive."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
import gzip
import json
from pathlib import Path
import re
import sqlite3
import sys
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from industry_analysis import issuer_reviews
from filing_window import bounds
from market_data import _csv, _write_csv
from tools.review_listed_businesses import paths_for

FIELDS="ticker cik source date quote".split()
LIMIT=7
ANNUAL={"10-K","20-F","40-F"}
REG={"424B4","S-1","F-1","20FR12B","10-12B","10-12G","424B3"}
FINANCIAL=re.compile(r"annual (?:report|information form)|business (?:overview|description)|management.{1,4}s discussion|financial (?:results|statements)|results (?:for|of operations)|interim (?:report|financial)|earnings|quarterly report",re.I)
WRONG_EXHIBIT=re.compile(r"consent|certification|charter|ethics|governance|agreement|proxy|power of attorney|appraisal|presenta(?:tion|tions) of|acquisition of|benefit plan",re.I)
BAD=re.compile(r"\b(?:going concern|auditors?|audited|unaudited|auditing|internal controls?|forward[- ]looking|inherent limitations?|financial statements|financial reporting|material weakness|fairly present|material respects|critical accounting|estimates and assumptions|accounting polic(?:y|ies)|pursuant to|stock exchange|stockholders|shareholders|our securities|public offering|convertible notes?|outstanding shares|preferred (?:stock|shares)|underwriters?|offering price|custodian|trustee|transfer agent|sponsor|blank[- ]check|special purpose acquisition|business combination|pro forma|predecessor|target company|acqui(?:re[ds]?|sition|ring)|merger|divest(?:ed|iture)|formerly|discontinued|historically|liquidat(?:e|ion)|going public|wind[- ]down|we sold our|ceased|no longer|subject to|our ability to|uncertaint(?:y|ies)|risks?|if we|we (?:may|will|might|could|intend|plan|expect)|we believe|would|could|may |lawsuits?|litigation|cybersecurity incidents?|employee benefits|401\\(k\\)|insurance policies that we|our competitor|headcount|payroll|credit facility|off[- ]balance sheet|net cash|diluted|income tax|foreign currency translation)\b",re.I)
HEADING=re.compile(r"^(?:item\s*(?:1[ .:\-]+business|4[ .:\-]+information on the company)|(?:description of (?:the )?business|business overview|our business|business activities|principal (?:activities|products)|products and services|operating segments?|reportable segments?|business segments?|revenue (?:recognition|by product)|business and operations|organizational overview|nature of (?:the )?(?:business|operations))\s*[.:\-]?$)",re.I)
BLOCKED_HEADING=re.compile(r"^(?:item\s*(?:1a[ .:]+risk|1b[ .:]+unresolved|3[ .:]+legal|9[ .:]+changes|15[ .:]+exhibits)|risk factors|report of (?:independent|the auditor)|independent auditor|controls and procedures|business combinations?|acquisitions?(?: and divestitures)?|subsequent events|related party transactions|share[- ]based compensation|employee benefits)",re.I)
SENTENCE=re.compile(r"(?<!U\.S\.)(?<!U\.K\.)(?<!Inc\.)(?<!Ltd\.)(?<!e\.g\.)(?<=[.!?])\s+(?=[A-Z“\"(])|[•]")
VERB=re.compile(r"\b(?:provid(?:e[sd]?|ing)|offer(?:s|ed|ing)?|sell(?:s|ing)?|market(?:s|ed|ing)?|manufactur(?:e[sd]?|ing)|distribut(?:e[sd]?|ing)|develop(?:s|ed|ing)?|design(?:s|ed|ing)?|deliver(?:s|ed|ing)?|operat(?:e[sd]?|ing)|produc(?:e[sd]?|ing)|suppl(?:y|ies|ied|ying)|specializ(?:e[sd]?|ing)|licens(?:e[sd]?|ing)|originat(?:e[sd]?|ing)|underwrit(?:e[sd]?|ing)|lend(?:s|ing)?|manag(?:e[sd]?|ing)|own(?:s|ed)?|transport(?:s|ed|ation)?|serv(?:e[sd]?|ing)|leas(?:e[sd]?|ing)|invest(?:s|ing)?|primarily (?:include|consist)|commercializ(?:e[sd]?|ing)|provider|manufacturer|supplier|distributor|retailer|operator|franchisor|airline|contractor|developer)\b",re.I)
ACTIVE=re.compile(r"\b(?:we (?:also |primarily |currently |directly |principally )?(?:provide|offer|manufacture|deliver|sell|market|operate|develop|design|produce|distribute|originate|underwrite|serve|own|lease|manage|supply|specialize)|(?:we are|the company is) (?:a|an|one of)|our (?:principal|primary|core|main|lead|flagship) (?:business|products?|services?|candidates?)|our (?:products?|services?|portfolio|business) (?:include|consist|comprise)|our business (?:is|operates))\b",re.I)
REV=re.compile(r"\b(?:sales of|revenues? (?:comes? |(?:are |is |was )?(?:primarily |mainly |principally )?(?:derived|generated|earned) |from |(?:consists?|includes?) of)|generat(?:e[sd]?|ing) .{0,22}revenues? (?:from|through|by)|derive .{0,22}revenues? from|net interest income from|origina(?:te|tes|ting) .{0,55}loans?)",re.I)
SEG=re.compile(r"\b(?:(?:operating|reportable|business) segments? (?:include|are|consist|comprise|provide|serve)|(?:segment|division|business unit) (?:provides|offers|manufactures|operates|focuses|consists|includes)|organized into (?:two|three|four|five|six|\d+) (?:operating|business|reportable) segments?)\b",re.I)
CONTEXT=re.compile(r"\b(?:customers?|clients?|patients?|passengers?|borrowers?|consumers?|subscribers?|merchants?|airlines?|manufacturers?|retailers?|professionals?|businesses|platforms?|products?|solutions?|systems?|services?|loans?|portfolio|devices?|software|aircraft|commercialization|equipment|components?|subscriptions?|technolog(?:y|ies)|ingredients?|implants?|biopharmaceutical|life sciences|medicines?|stores?|brands?|properties|facilities|equipment|network|clinical|vessels?|pharmaceutical|material|contractors?|minerals?|pipeline|therap(?:y|ies)|energy|metals?|stations?|assets|trials?|insur(?:ance|ers?)|deposits|operations)\b",re.I)
BOILER=re.compile(r"\b(?:including but not limited to|comply with|regulatory requirements|our board|as of the date of this|estimates? of fair value|fair value|compensation|earnings per share|who have not|committees?|inventory is valued|reconcile|in all material|no assurance|transaction costs|incremental costs|transaction price|performance obligations?|performance metrics|stock-based|we face|we rely on|we cannot|reporting standards|cash equivalents|allowance for|depreciation|restructuring|substantially all of the assets|law firms advise|third parties (?:provide|offer)|external service providers?|our financial performance|table below|following table|factors include|strong demand for|strategic objectives|improve (?:our )?operating efficiency|return on|economic conditions)\b",re.I)
NAME_STOP=set("the and international technologies technology incorporated company group corp corporation holdings holding limited ltd inc class ordinary common shares stock plc sa bank financial acquisition aerospace services american united of industries co inc".split())
WORDS=re.compile(r"[A-Za-z][A-Za-z0-9-]+")
STOPWORDS=set("the that and for from our their with are these this have were services products company such which each customers through they including provides segment business may primarily other its provide also this these about markets offers common financial operates include states our those of".split())
OFFERING=re.compile(r"\b(?:providers?|suppliers?|outsourcing partner|outsourcing services|consumer lending|originators?|scheduled passenger flights|air transportation|air cargo revenues|transport passengers|electric utilities|retail (?:business|operations)|consulting services|service providers?|contract manufacturing|systems integrat(?:or|ion)|end[- ]to[- ]end customer interactions|clinical[- ]stage|generates? .{0,30}revenues?)\b",re.I)
DIRECT_ACT=re.compile(r"\b(?:designs?|provides?|supplies|offers?|manufactures?|produces?|originates?|operates?|sells?|delivers?|distributes?|licenses?|exports?|generates?)\s+(?:its |our |both |a |an |global |primarily )?",re.I)
FILLER=re.compile(r"\b(?:deliver (?:value|results) to|progress (?:on|with)|opportunities to|differentiate .{1,35}offerings|growth strategy|present richer content|strengthen customer|protecting the safety|benefits such as permission|compete with|our success in part depends|served over \d+ clients|the following discussion|advertising campaigns|better position|taking into consideration)\b",re.I)
SPECIFIC=re.compile(r"\b(?:avionics|auxiliary power units?|propulsion engines?|cockpit safety|flight controls?|navigation and terrain|home improvement loans?|recreat(?:ion|ional) loans?|mezzanine financing|scheduled passenger|cargo capacity|managed services|contact center as a service|point[- ]of[- ]sale terminals?|clinical laboratory testing|extended[- ]release tablets?|semiconductor fabrication|payment processing|consumer lending)\b",re.I)
STRATEGY=re.compile(r"\b(?:decarbonization|sustainability goals|collaborate with partners|supports? the company's strategy|social responsibility|employee engagement|business strategy is to|pursuant to the separation|former parent|the other party|references in this prospectus|benefits to our employees)\b",re.I)
NON_OFFER=re.compile(r"\b(?:purchases? from (?:our|its|their|suppliers)|costs? of supply|our vendors|we procure|we purchase from|supply chain disruptions?|certif(?:y|ication) pursuant|is recognized when|are recognized when|transfers? control of the (?:manufactured )?goods|third parties, such as|rely on third parties|will need to raise|negative cash flow|inability to|adversely|is dependent (?:on|upon)|are dependent (?:on|upon)|the success of our|company will|plan to continue to rely|it is imperative|it is expected|agreed to assign its rights|previously sold|previously disposed|as a result of the disposition)\b",re.I)
ISSUER_ACTION=re.compile(r"\b(?:the company|the bank|the group|we) (?:also |currently |primarily )?(?:designs?|develops?|manufactures?|sells?|operates?|originates?|distributes?|licenses?|specializes?|produces?|provides?|underwrites?)\b",re.I)


@lru_cache(maxsize=4000)
def identity(name,ticker):
    words=[w for w in WORDS.findall(name) if w.lower() not in NAME_STOP and len(w)>=3]
    aliases=[w for w in words[:2] if w.lower() not in {"global","first","life","systems","digital","health","realty","energy","capital","airlines","resources"}]
    first=name.split(",")[0].strip()
    if len(first)>5:aliases.append(first)
    if len(ticker)>=3:aliases.append(ticker)
    return re.compile(r"(?<!\w)(?:"+"|".join(re.escape(w) for w in aliases)+r")(?!\w)",re.I) if aliases else None


def score(s,named,section):
    if not 42<=len(s)<=690:return 0
    if re.search(r"\b(?:our|we|us to|the company|the group|the bank)\b",s,re.I):owner=2
    elif named and named.search(s):owner=2
    else:owner=0
    if not owner and not section:return 0
    offering=bool(OFFERING.search(s))
    if not VERB.search(s) and not offering:return 0
    seg=bool(SEG.search(s));rev=bool(REV.search(s))
    if not owner and not (section and (seg or rev)):return 0
    if BAD.search(s) or BOILER.search(s) or FILLER.search(s) or STRATEGY.search(s) or NON_OFFER.search(s):return 0
    active=bool(ACTIVE.search(s))
    words=[w for w in WORDS.findall(s) if w.lower() not in STOPWORDS]
    if len(words)<5 or not (CONTEXT.search(s) or offering) or s.endswith(":") or s.count("$")>=3:return 0
    if not active and not seg and not rev and not section and not offering and not (named and named.search(s[:85])):return 0
    points=owner+5*active+5*rev+5*seg+2*section+bool(named and named.search(s[:120]))
    if offering:points+=5
    if SPECIFIC.search(s):points+=4
    if ISSUER_ACTION.search(s[:95]):points+=4
    if re.search(r"\b(?:powersports vehicles|retail cannabis stores|liquor stores|marine propulsion systems|recreational vehicles|vehicle manufacturers|use of cargo capacity|cannabis operations revenue)\b",s,re.I):points+=4
    if named and named.search(s[:55]) and (DIRECT_ACT.search(s[:140]) or offering):points+=4
    if re.search(r"\b(?:revenues? (?:from|through)|revenue by|we originate|company generates|we (?:sell|manufacture)|subsidiary (?:provides|operates))\b",s,re.I):points+=3
    if re.search(r"\b(?:focused on|primarily|mainly|principally|specializ|consists? of|including|such as|designed (?:to|for)|supplied to|for the treatment of|to (?:customers|individuals)|lending|service revenue)\b",s,re.I):points+=2
    points+=int(95<=len(s)<=400)+int(s.endswith((".",";")))+int(len(set(CONTEXT.findall(s)))>=2)
    if re.search(r"\b(?:increase|decrease|growth|expenses?|quarter ended|impairment|fluctuation|could|impact|advertising spend)\b",s,re.I):points-=3
    return points if points>=7 else 0


def collect_doc(blocks,doc,url,name,ticker):
    named=identity(name,ticker);rated={}
    section=0;blocked=0
    for block in blocks:
        if not isinstance(block,str):continue
        bare=block.strip()
        if len(bare)<=105:
            if HEADING.search(bare) and not re.search(r"\.{3}|\s\d+\s*$",bare):
                section=90;blocked=0
            elif BLOCKED_HEADING.search(bare):blocked=50;section=0
        section=max(0,section-1);blocked=max(0,blocked-1)
        if blocked or not 42<=len(bare)<=25000:continue
        for sentence in SENTENCE.split(bare):
            s=sentence.strip(" \n\t\r•●")
            if len(s)>690:
                # Preserve exact substrings; long contract and table blocks are not useful evidence.
                continue
            if doc["form"].removesuffix("/A")=="424B3" and not re.search(r"\b(?:we|our)\b",s,re.I):continue
            rank=score(s,named,bool(section))
            if rank:
                rated[s]=max(rated.get(s,0),rank)
    return [(v,{"ticker":ticker,"cik":doc["cik"],"source":url,"date":doc["filed"],"quote":s}) for s,v in sorted(rated.items(),key=lambda z:(-z[1],z[0]))[:20]]


def payload(path,url):
    try:
        raw=json.loads(gzip.decompress(path.read_bytes()))
        if isinstance(raw,dict):
            if raw.get("url")!=url:return []
            raw=raw.get("blocks",[])
        return raw if isinstance(raw,list) else []
    except (FileNotFoundError,EOFError,OSError,ValueError):return []


def acceptable(url,cik,acc):
    parsed=urlsplit(url)
    return parsed.scheme=="https" and parsed.hostname=="www.sec.gov" and parsed.path.startswith(f"/Archives/edgar/data/{cik}/{acc.replace('-','')}/")


def sources(data):
    db=sqlite3.connect((data/"filing_research.sqlite3").resolve().as_uri()+"?mode=ro",uri=True)
    db.row_factory=sqlite3.Row
    try:
        issuers={r["cik"]:dict(r) for r in db.execute("SELECT cik,ticker,name,sic FROM issuers")}
        exhibits=defaultdict(list)
        for a,url,label in db.execute("SELECT accession,url,description FROM reviewed_exhibits WHERE status='reviewed'"):
            if FINANCIAL.search(label or "") and not WRONG_EXHIBIT.search(label or ""):exhibits[a].append(url)
        documents=defaultdict(list);live={}
        for r in db.execute("SELECT cik,accession,form,filed,url,items FROM filings WHERE active=1 AND filed BETWEEN ? AND ? ORDER BY filed DESC,accession DESC",bounds()):
            d=dict(r);base=d["form"].removesuffix("/A");acc=d["accession"]
            live[d["cik"],acc.replace("-","")]=d["filed"]
            if base not in ANNUAL|REG|{"10-Q","6-K","8-K"}:continue
            if base=="8-K" and "2.02" not in (d["items"] or ""):continue
            if not acceptable(d["url"],d["cik"],acc):continue
            d["exhibits"]=[u for u in exhibits.get(acc,()) if acceptable(u,d["cik"],acc)]
            documents[d["cik"]].append(d)
        return issuers,documents,live
    finally:db.close()


def candidates(item,docs,cache):
    ranked=[];seen_forms=Counter()
    for d in docs:
        base=d["form"].removesuffix("/A")
        if seen_forms[base]>=({"6-K":3,"8-K":2,"10-Q":3}.get(base,2)):continue
        for url,path in paths_for(cache,d):
            if url==d["url"] and base in {"40-F","6-K","8-K"}:continue
            blocks=payload(path,url)
            if not blocks:continue
            head=" ".join(blocks[:100])[:26000]
            if re.search(r"(?:blank[- ]check company|special purpose acquisition company) (?:formed|organized|incorporated) (?:for|to)|(?:we are|company is) a blank[- ]check company",head,re.I):continue
            if base=="424B3" and (not re.search(r"\b(?:spin[- ]off|separation|distribution of .{1,60}shares)\b",head,re.I) or re.search(r"\b(?:business combination agreement|merger agreement)\b",head,re.I)):continue
            if url!=d["url"]:
                n=identity(item["name"],item["ticker"])
                if not n or not n.search(head):continue
            seen_forms[base]+=1
            ranked.extend(collect_doc(blocks,d,url,item["name"],item["ticker"]))
    return ranked


def best(ranked):
    words=lambda q:{x.lower() for x in WORDS.findall(q) if x.lower() not in STOPWORDS}
    selected=[];tokens=[]
    for _,r in sorted(ranked,key=lambda x:(x[0],x[1]["date"]),reverse=True):
        group=words(r["quote"])
        if any(len(group&other)/max(1,min(len(group),len(other)))>.77 for other in tokens):continue
        selected.append(r);tokens.append(group)
        if len(selected)==LIMIT:break
    return selected


def work(task):
    item,docs,cache,previous=task
    ranked=candidates(item,docs,cache)
    return item["cik"],best(ranked) if ranked else previous


def active_saved(row,live):
    parts=urlsplit(row.get("source","")).path.split("/")
    if len(parts)!=7 or not re.fullmatch(r"\d{18}",parts[5]):return False
    return (acceptable(row["source"],row.get("cik",""),parts[5]) and
            live.get((row["cik"],parts[5]))==row.get("date"))


def build(data,graph,workers=3):
    data=Path(data);cache=data.parent/".cache"/"filing-research"/"texts"
    out=data/"issuer_product_passages.csv";reviews=issuer_reviews(graph,data)
    catalog={r["cik"]:r for r in reversed(_csv(data/"universe.csv")) if r["cik"]}
    issuers,docs,live=sources(data)
    shell={r["cik"] for r in _csv(data/"shell_review.csv") if r.get("status")!="combination_completed"}|{c for c,r in issuers.items() if r["sic"]=="6770"}
    saved=defaultdict(list)
    for row in _csv(out):
        cik=row.get("cik")
        text=row.get("quote","")
        if (cik in catalog and cik not in shell and active_saved(row,live) and
                not any(p.search(text) for p in (BAD,BOILER,FILLER,STRATEGY,NON_OFFER))):
            saved[cik].append({**row,"ticker":catalog[cik]["ticker"]})
    initial=not out.is_file()
    records={};tasks=[]
    for cik,item in sorted(catalog.items(),key=lambda x:x[1]["ticker"]):
        if cik in shell:continue
        previous=saved.get(cik,[])
        if reviews.get(cik,{}).get("state")=="verified":
            records[cik]=previous;continue
        tasks.append((item,docs[cik],cache,previous))
        records[cik]=previous
    priority=("UAL","MFIN","TTEC","HONA")
    tasks.sort(key=lambda t:priority.index(t[0]["ticker"]) if t[0]["ticker"] in priority else 4 if any(d["form"]=="40-F" for d in t[1]) else 5)
    def write_current():
        rows=sorted((r for group in records.values() for r in group),key=lambda r:r["ticker"])
        if rows!=_csv(out):_write_csv(out,FIELDS,rows)
        return rows
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for i,(cik,rows) in enumerate(pool.map(work,tasks,chunksize=1),1):
            records[cik]=rows
            if initial and (i==4 or i%200==0):write_current()
    rows=write_current()
    return dict(rows=len(rows),issuers=len({r["cik"] for r in rows}),shells_excluded=len(shell),
                unresolved=sum(r["state"]!="verified" for r in reviews.values()))


def verify(data):
    from hashlib import sha256
    rows=_csv(data/"issuer_product_passages.csv")
    issuers,_,live=sources(data)
    counts=Counter();groups=defaultdict(list);unique=set()
    cache=data.parent/".cache"/"filing-research"/"texts"
    with sqlite3.connect((data/"filing_research.sqlite3").resolve().as_uri()+"?mode=ro",uri=True) as db:
        primary={a:url for a,url in db.execute("SELECT accession,url FROM filings WHERE active=1")}
    for r in rows:
        cik=r["cik"];quote=r["quote"];url=r["source"]
        assert cik in issuers and active_saved(r,live) and 20<=len(quote)<=700,(r["ticker"],url)
        assert (cik,quote) not in unique and issuers[cik]["sic"]!="6770",r
        unique.add((cik,quote));counts[cik]+=1
        compact=urlsplit(url).path.split("/")[5];acc=compact[:10]+"-"+compact[10:12]+"-"+compact[12:]
        suffix="" if primary.get(acc)==url else ".exhibit."+sha256(url.encode()).hexdigest()[:14]
        groups[cache/(acc+suffix+".json.gz"),url].append(quote)
    for (path,url),quotes in groups.items():
        blocks=payload(path,url)
        for q in quotes:assert any(q in b for b in blocks),(url,q)
    assert all(n<=LIMIT for n in counts.values())
    return dict(verified_rows=len(rows),verified_issuers=len(counts),verified_documents=len(groups),
                exhibit_documents=sum(".exhibit." in path.name for path,_ in groups))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--data",type=Path,default=ROOT/"data")
    p.add_argument("--graph",type=Path,default=ROOT/".local"/"folio.sqlite3")
    p.add_argument("--workers",type=int,default=3)
    p.add_argument("--verify",action="store_true",help="Verify the published file against the original archived documents.")
    args=p.parse_args()
    print(verify(args.data) if args.verify else build(args.data,args.graph,max(1,min(args.workers,6))))
