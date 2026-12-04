"""Keep the annual report passages used to identify products and named competitors."""
import gzip
import json
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from filing_research import open_store


VERSION=3
NAMED=re.compile(r"""\b(?:
    our\s+(?:(?:main|primary|principal|major|direct|key|largest|significant|current)\s+)?(?:competitors?|competition)\s+
       (?:in\s+[^.;:]{1,65}?\s+|focused\s+on\s+[^.;:]{1,85}?,?\s+)?(?:is|are|includes?|consists?\s+of|comes?\s+from)
    |our\s+(?:(?:key|main|principal|major)\s+)?competitors,\s+[^.;:]{1,85}?,\s+include
    |we\s+(?:also\s+)?compete\s+(?:(?:directly|primarily|principally|mainly|internationally|globally)\s+)?(?:against|with)
    |we\s+(?:also\s+)?(?:face|experience|encounter)\s+(?:(?:direct|significant|substantial|intense|increasing|strong)\s+)?competition\s+from
    |(?:(?:additional\s+)?sources\s+of\s+competition|competing\s+(?:products|companies)|competitors)\s+(?:also\s+)?includes?
    |our\s+[^.;:]{1,52}?\s+(?:business|products?|services?)\s+competes?\s+(?:directly\s+)?(?:with|against)
    |(?:principal|main|direct|key|major)\s+competitors\s+(?:in\s+[^.;:]{1,45}?\s+)?(?:are|include)
    )\b""",re.I|re.X)
OWN=re.compile(r"\b(?:our (?:principal |primary |key )?(?:products?|services?|platform|portfolio|fleet|focus|technolog(?:y|ies)) (?:is|are|includes?|consists?|provides?|offers?|supports?)|we (?:are (?:a|an|one of)|also offer|manufacture|specialize|develop|produce|supply|sell|distribute|operate|offer|provide)|is (?:a|an) (?:leading |global |clinical.stage |commercial.stage |regional |independent |specialty )?(?:provider|manufacturer|developer|bank|operator|supplier|biopharmaceutical|biotechnology|pharmaceutical))\b",re.I)
AVOID=re.compile(r"risk|may |might |we believe|we expect|we intend|we could|litigation|consolidated financial statement|regulation|shall |tax return|compensation|underwriting agreement|ability to|management.s discuss|revolving credit|bankrupt|stockholders|shareholders|potential acquisit|initial business combination",re.I)
GENERIC_NAMES={"target","amazon river","western","preferred bank","eagle","stronghold","bloom","core","forward","progress","enterprise","international","future","independent","united","american","signature","standard","the company","first bank","farmers","partners","innovative","skyline","energy","mercury","smart","life","air","water","capital","focus","trust","select","vital","model","protect","apple","nine","unity","intuit","meta","bank first"}
ALIAS={"AAPL":["Apple Inc."],"GOOGL":["Google","Alphabet Inc."],"META":["Meta Platforms","Facebook"],"NVDA":["NVIDIA"],"MSFT":["Microsoft"],"ADBE":["Adobe"],"AMZN":["Amazon Web Services","Amazon.com"],"AMD":["Advanced Micro Devices"],"INTC":["Intel"],"ASML":["ASML"],"MU":["Micron Technology"],"LRCX":["Lam Research"],"AMAT":["Applied Materials"],"NFLX":["Netflix"],"EA":["Electronic Arts"]}

# Unqualified, single-word labels often collide with a product or an industry.
# These canonical marks may stand on their own when the issuer actually capitalizes them.
SHORT_MARKS=frozenset("""microsoft medtronic abbvie pfizer oracle amgen astrazeneca broadcom nvidia
sanofi garmin qualcomm coreweave intel natera alibaba viasat equinix accenture ericsson pepsico illumina
tesla adobe salesforce zscaler crowdstrike walmart revvity alcon cloudflare echostar fortinet stryker
zillow trimble neogenomics wipro cleanspark synaptics airbnb biogen facebook semtech incyte textron
billiontoone terawulf alphatec unitedhealth playtika kroger starbucks nextpower celestica glaukos paypal
inseego netgear servicenow atlassian jabil quanterix baidu iqvia ringcentral five9 twilio netskope
chubb personalis leidos comcast teleflex labcorp mesoblast genpact alkermes boeing bioventus steris
autodesk sysco netease autozone propetro klarna lumentum wolfspeed markel insulet plexus manpowergroup
paychex bilibili iqiyi autohome vodafone globalfoundries prothena transunion allstate lendingtree
viatris humana samsara cummins roblox adagene bruker rapid7 radware dexcom nkarta kopin exlservice
genedx zoetis dynatrace synopsys aecom blackrock mastec amazon.com jd.com netflix asml google""".split())
LEGAL=re.compile(r"(?:[, ]+(?:public limited company|corporation|incorporated|holdings?|group|limited|inc|corp|plc|ltd|co|company)\.?)+\s*$",re.I)
ALIAS.update({"MRK":["Merck & Co.","Merck & Co"],"IBM":["IBM"],"HPE":["Hewlett Packard Enterprise","HPE"],"SAP":["SAP SE"]})
ALIAS.update({"LSPD":["Lightspeed"],"NVS":["Novartis"],"TAK":["Takeda"],"TOST":["Toast, Inc."],"XYZ":["Square","Block Inc."]})
STOP_ALIASES=GENERIC_NAMES|{"outdoor","financial institutions","healthcare services","health care services",
    "public service","technology services","other companies","outdoor advertising","financial services",
    "energy services","natural resources","consumer products","supply chain","capital markets","real estate"}
CLASS_WORDS=set("""financial institutions healthcare health care services service energy outdoor products
consumer industrial investment banking bank capital risk management technology technologies solar retail
global markets industries resources international systems solutions partners network networks insurance
research development acquisitions advanced national regional digital equipment supply chain manufacturing
group holding holdings enterprise enterprises electric utilities securities""".split())
COLLISION_CONTEXT=re.compile(r"(?:customers?|suppliers?|vendors?|partners?|clients?|end markets?|stock exchanges?)\s+(?:such as|including|like|named)\s+[^;:.]{0,100}$",re.I)


def identity_spelling(text,tail,start,end):
    words=re.findall(r"[A-Za-z0-9]+",text)
    if not words or not all(any(c.isupper() for c in w) or w.isdigit() or w in {"and","of","the","de","for","in","com","plc"} for w in words):
        return False
    if COLLISION_CONTEXT.search(tail[:start]):return False
    if re.match(r"\s*:\s*[A-Z]{1,6}\b",tail[end:]):return False  # exchange in a stock symbol
    return True


def word_aliases(row):
    full=row["name"].strip()
    clean=LEGAL.sub("",full).strip(" ,&")
    permitted=set(ALIAS.get(row["ticker"],()))
    tokens=set(clean.casefold().split())
    if clean.casefold() not in STOP_ALIASES and (clean.casefold() in SHORT_MARKS or (len(tokens)>=2 and not tokens<=CLASS_WORDS)):
        permitted.add(clean)
    # Keep full legal names even for ordinary words, e.g. Outdoor Holding Company.
    if full!=clean and LEGAL.search(full):permitted.add(full)
    return {name.strip(" ,").casefold() for name in permitted if len(name.strip(" ,"))>=3 and not re.search(r"acquisition (?:corp|co)| series | class ",name,re.I)}


# Public and private issuers may be named by a registered mark or a local legal spelling.
NAMED_MARKS={"screen holdings":("Screen Holding Co., Ltd.",),"eli lilly and company":("Lilly",),
    "biontech se":("BioNTech",),"sanofi s.a.":("Sanofi",),"semes":("Semes",),
    **{n:(n,) for n in ("altera","hitachi","huawei","canon","nikon","minimed","munters","stulz",
                         "booking.com","accor","hilton","marriott","klook","viator","getyourguide",
                         "novartis","roche","epilepsygtx","neurimmune","takeda","chiesi","idorsia","canbridge")}}
for _ticker,_canonical in (("GOOGL","Alphabet"),("META","Meta Platforms"),("IBM","International Business Machines"),
                           ("HPE","Hewlett Packard Enterprise"),("AMD","Advanced Micro Devices")):
    NAMED_MARKS[_canonical.casefold()]=tuple(ALIAS[_ticker])+((_ticker,) if _ticker=="AMD" else ())
COMPETITION=re.compile(r"\b(?:compet(?:e(?:s|d)?|ition|itors?|ing)|competitive (?:landscape|environment|products?))\b",re.I)
NON_RIVAL=re.compile(r"\b(?:our|as (?:a|our))\s+(?:(?:primary|largest|principal|major|key|potential)\s+)?(?:customers?|vendors?|suppliers?|clients?|partners?|distributors?|licensees?)\b|\b(?:customers?|vendors?|partners?|clients?)\s+(?:include|such as|including)\b",re.I)
NEGATED=re.compile(r"\b(?:do(?:es)? not|no longer|never|not currently)\s+(?:directly\s+)?(?:include|compete)|\b(?:excluding|except for|unlike our competitors)\b",re.I)


def _competition_heading(source,position):
    prior=source[max(0,position-12000):position].split("\n")[:-1]
    for paragraph in reversed(prior[-12:]):
        if paragraph.endswith(":") and NAMED.search(paragraph):
            return True
        if len(paragraph)>90 or len(paragraph)<4 or paragraph=="Table of Contents":
            continue
        if re.fullmatch(r"(?:Our |Market |Industry )?Competition(?: in [\w &-]+)?[:.]?",paragraph,re.I):
            return True
        # Stop at a new section or list caption before looking further back.
        if re.fullmatch(r"[A-Z][\w &,/()’-]{2,89}",paragraph):
            return False
    return False


def source_named_mention(name, quote, source, *, competition_section=False):
    """Return the actual source excerpt only for a distinct name in a competition context."""
    names=word_aliases({"name":name,"ticker":""}) | set(NAMED_MARKS.get(name.casefold(),()))
    names.update(NAMED_MARKS.get(LEGAL.sub("",name).strip(" ,").casefold(),()))
    if not names or not quote or not source:
        return ""
    # Re-read the source spelling: a model can title-case a generic term in its quotation.
    quoted=re.compile(re.escape(" ".join(quote.split())),re.I)
    identity=re.compile(r"(?<!\w)(?:"+"|".join(re.escape(s) for s in sorted(names,key=len,reverse=True))+r")(?!\w)",re.I)
    for excerpt in quoted.finditer(source):
        for match in identity.finditer(excerpt[0]):
            if not identity_spelling(match[0],excerpt[0],match.start(),match.end()):
                continue
            position=excerpt.start()+match.start()
            prefix=source[max(0,min(excerpt.start(),position-500)):position]
            # Abbreviated legacy quotes may consist only of a name in a longer competitor list.
            # Use the same source paragraph; don't join a risk factor to an unrelated supplier list.
            prefix=prefix.rsplit("\n",1)[-1]
            sentence=re.split(r"(?<!Inc\.)(?<!Ltd\.)(?<!Co\.)(?<=[.!?])\s+(?=[A-Z])",prefix)[-1]
            if NON_RIVAL.search(sentence) or COLLISION_CONTEXT.search(sentence) or NEGATED.search(sentence):
                continue
            if competition_section or COMPETITION.search(sentence) or _competition_heading(source,excerpt.start()) or re.match(r"\W{0,4}(?:is|are) (?:our |a |one of our )?(?:main |primary |principal |largest )?competitor\b",source[excerpt.start()+match.end():],re.I):
                return excerpt[0]
    return ""


def _extract(blocks,product):
    offers=[]
    named=[]
    seen=set()
    for index,block in enumerate(blocks):
        if len(block)>15000 or not (OWN.search(block) or NAMED.search(block)):
            continue
        # Avoid splitting the names of corporations at abbreviations such as Inc.
        for text in re.split(r"(?<!Inc\.)(?<!Ltd\.)(?<!Co\.)(?<=[.!?])\s+(?=[A-Z])",block):
            if text in seen or not 12<=len(text)<1200:
                continue
            seen.add(text)
            if (m:=NAMED.search(text)) and len(named)<25:
                tail=text[m.end():].split(" including our customers")[0]
                if text.rstrip().endswith(":") and len(tail.strip(" :."))<50:
                    entries=[]
                    for nxt in blocks[index+1:index+8]:
                        value=nxt.strip(" \t\xa0•●▪\x95-")
                        if not 3<=len(value)<=160 or re.search(r"\b(?:we|our|the following|is|are|were|features?|risk|customers?)\b",value,re.I):
                            break
                        if not re.search(r"\b[A-Z][A-Za-z&-]+",value):
                            break
                        entries.append(value)
                    if entries:
                        extra=" ".join(entries)
                        text=text+" "+extra
                        tail=tail+" "+extra
                if not re.search(r"customers?.{0,50}(?:competitor|providers?)|could|might|hypothetical",tail,re.I):
                    named.append((text[:1100],tail[:600]))
            if product.search(text) and not AVOID.search(text) and (m:=OWN.search(text)):
                offers.append((m.start()>80,len(offers),text[:800]))
    return [v[2] for v in sorted(offers)[:35]],named


def aliases(catalog):
    names=defaultdict(set)
    for cik,r in catalog.items():
        for name in word_aliases(r):names[name].add(cik)
    mapping={name:next(iter(ids)) for name,ids in names.items() if len(ids)==1}
    pattern=re.compile(r"(?<!\w)(?:"+"|".join(re.escape(n) for n in sorted(mapping,key=len,reverse=True))+r")(?!\w)",re.I) if mapping else None
    return mapping,pattern


def matched_issuers(tail,mapping,pattern):
    if not pattern:return
    for hit in pattern.finditer(tail):
        if identity_spelling(hit[0],tail,hit.start(),hit.end()):
            yield mapping[hit[0].casefold()]


@lru_cache(maxsize=6)
def cached_aliases(files):
    from industry_analysis import csv_rows
    catalog={}
    for path,_ in files:
        catalog.update({r["cik"]:r for r in reversed(csv_rows(path)) if r.get("cik")})
    return aliases(catalog)


def live_aliases(data):
    paths=[Path(data)/f for f in ("exchange_peer_metrics.csv","universe.csv")]
    return cached_aliases(tuple((p,p.stat().st_mtime_ns) for p in paths if p.exists()))


def valid_stored_mention(quote,other_cik,index):
    match=NAMED.search(quote)
    if not match:return False
    tail=quote[match.end():].split(" including our customers")[0][:600]
    return other_cik in matched_issuers(tail,*index)


def collect(data,product,catalog):
    """Update only the immutable accessions absent from this version of the extraction cache."""
    with open_store(data) as db:
        db.execute("CREATE TABLE IF NOT EXISTS peer_passages(accession TEXT PRIMARY KEY,version INTEGER,offers TEXT,named TEXT)")
        pending=list(db.execute("""SELECT f.accession FROM filings f LEFT JOIN peer_passages p USING(accession)
            WHERE active=1 AND priority=0 AND status='reviewed' AND COALESCE(p.version,0)<?""",(VERSION,)))
    records=[]
    def persist():
        if records:
            with open_store(data) as db:
                db.executemany("INSERT OR REPLACE INTO peer_passages VALUES (?,?,?,?)",records)
            records.clear()
    for acc, in pending:
        path=data.parent/".cache"/"filing-research"/"texts"/(acc+".json.gz")
        if not path.is_file():
            continue
        offers,named=_extract(json.loads(gzip.decompress(path.read_bytes())),product)
        records.append((acc,VERSION,json.dumps(offers),json.dumps(named)))
        if len(records)>=32:
            persist()
    persist()
    with open_store(data) as db:
        stored=list(db.execute("""SELECT f.cik,f.url,p.offers,p.named FROM peer_passages p JOIN filings f USING(accession)
              WHERE f.active=1 AND p.version=? ORDER BY f.filed DESC""",(VERSION,)))
    mapping,pattern=aliases(catalog)
    offers=[]
    named={}
    for cik,url,offer_list,mentions in stored:
        offers.extend((cik,s,url) for s in json.loads(offer_list))
        for passage,tail in json.loads(mentions):
            if not pattern:
                continue
            for peer in matched_issuers(tail,mapping,pattern):
                if peer!=cik:
                    named.setdefault((cik,peer),(passage,url))
    return offers,named
