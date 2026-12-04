"""Classify an issuer's own product from dated SEC filing text; preserve the quoted evidence."""
import argparse
import csv
import gzip
import hashlib
import json
import re
import sqlite3
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from re import _parser as regex_parser

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from market_data import _csv,_write_csv

ROLE_FIELDS="ticker cik code stage detail date source quote scope".split()
TERM_FIELDS="code parent name_ko name_en definition inclusion exclusion examples basis".split()
REVIEW_FIELDS="ticker cik state reason date source".split()
PARENTS={
    "SOFT.DATA":("데이터 분석·지능형 처리","Data analytics and intelligent processing"),
    "SOFT.SERV":("IT 시스템 구축·운영 서비스","IT implementation and managed services"),
}
ANNUAL={"10-K","20-F","40-F"}
OWN=re.compile(r"\b(?:we (?:also |primarily |currently |mainly |design,? develop and |develop and |design and |build and )?(?:offer|provid[e]|sell|deliver|market|license|operate|publish|manufacture|commercialize|supply|distribute|specialize in|are (?:a |an |the )?(?:(?:leading|global|independent|specialist|enterprise|cloud|software|technology|premier|specialized) ){0,4}(?:provider|developer|supplier|software company|manufacturer))\b|our (?:[\w&-]+ ){0,4}(?:platform|software|solution|service|offering|portfolio|product|application|business|system)s? (?:is|are|provides?|offers?|includes?|enables?|allows?|helps?|consists? of|supports?|encompasses?)\b|(?:is|are) our (?:[\w-]+ ){0,5}(?:platform|software|app|product|solution|service|system)\b|our (?:revenue|revenues|sales) (?:are |is )?(?:generated|derived|primarily from)\b|we (?:generate|derive) (?:substantially all |the majority of |our )?(?:revenue|sales)\b)",re.I)
DEVELOP=re.compile(r"\b(?:we are (?:currently |actively )?(?:developing|building|testing)|our (?:[\w-]+ ){0,4}(?:platform|software|product) is (?:currently )?in development|we (?:design and develop|develop)\b)",re.I)
BLOCK=re.compile(r"\b(?:we (?:do not|did not|no longer|may|might|could|intend to|expect to|plan to|rely on)|our (?:competitors|suppliers|vendors|customers|clients) (?:offer|supply|sell|provide|produce|own|operate)|(?:compet(?:e|es|ition)|compatible|integrat(?:es?|ion|ions)|interoperab(?:le|ility)) (?:primarily )?with|supplied by|provided by third|we (?:use|purchase|rely on|install|subscribe to|license from)|internal[- ]use|risk factors|lawsuit|infring(?:ed|ement)|(?:potential|prospective) acquisition|agreement to acquire|pending acquisition|not yet completed|in the event|our ability to|unable to|we cannot|no assurance|we believe that (?:the|our customers)|third[- ]party (?:providers?|vendors?)|we (?:resell|distribute) third[- ]party)\b",re.I)
EXIT=re.compile(r"\b(?:completed (?:the |our )?(?:sale|divestiture) of|divested (?:of )?(?:our|the|its)|discontinu(?:ed|ation of) (?:the |our |its )?|ceased (?:offering|operations|providing)|no longer (?:offer|sell|operate)|wound down|sold (?:our|its|the) [^.;]{0,70}?(?:division|business|product line)|was divested|business was sold|segment was sold)\b",re.I)
BRANDS={
    "ADBE":r"(?:adobe |acrobat|firefly|photoshop|lightroom|after effects|premiere pro|marketo|journey optimizer|creative cloud|substance 3d|experience manager)",
    "ADSK":r"(?:autocad|autodesk|3ds max)", "INTU":r"(?:turbotax|quickbooks)",
    "MSFT":r"(?:azure|microsoft 365|windows (?:operating system|oem)|github|sql server|exchange online)", "ZM":r"zoom meetings", "CSCO":r"webex",
    "AAPL":r"(?:iphone|ipad|mac[®™]?\b|apple watch)", "DUOL":r"duolingo app",
    "GOOG":r"google (?:cloud platform|workspace)", "GOOGL":r"google (?:cloud platform|workspace)",
    "AMZN":r"aws, which offers", "OKTA":r"(?:okta platform|auth0 platform)",
    "PANW":r"(?:prisma|cortex xsiam)", "META":r"selling advertising placements on our family of apps",
    "APP":r"axon ads manager", "NTNX":r"nutanix cloud infrastructure", "NTAP":r"ontap",
    "WDAY":r"workday (?:workforce|human capital)", "QLYS":r"qualys vmdr",
    "NICE":r"actimize", "PAYX":r"paychex",
    "FTNT":r"fortigate", "ZS":r"(?:zscaler|zero trust exchange)", "CRWD":r"falcon (?:platform|prevent|insight)",
    "SNOW":r"snowflake (?:platform|ai data cloud)", "MDB":r"mongodb atlas", "FROG":r"jfrog",
    "GTLB":r"gitlab", "DOCU":r"docusign","TEAM":r"jira","CFLT":r"confluent",
}
BRANDS={k:re.compile(r"\b"+v,re.I) for k,v in BRANDS.items()}
SPLIT=re.compile(r"(?<!U\.S\.)(?<!Inc\.)(?<!Ltd\.)(?<!Co\.)(?<=[.!?])\s+(?=[A-Z“])|[•▪]")
SELLER=re.compile(r"\b(?:we|the company) (?:[\w ,&-]{0,45}?(?: and |, ))?(?:offers?|provides?|suppl(?:y|ies)|sells?|manufactures?|develops? and markets?|empowers? (?:our )?(?:customers|advertisers|ad buyers)|serves? developers)\b|\bwe (?:generate|derive) (?:substantially all of our|most of our|the majority of our) revenue\b|\bthe company['’]s line of\b",re.I)
POSSESSIVE=re.compile(r"\bour (?:[\w®™-]+ ){0,4}$",re.I)
FUNCTION=re.compile(r"\b(?:is|are|includes?|provides?|helps?|enables?|allows?|offers?|governs?|secures?|supports?|compris(?:es|ing)|consists?|licenses? (?:sold|purchased)|sold (?:to|through))\b",re.I)
DESCRIBES_SELLER=re.compile(r"\bwe are (?:an? |the )?(?:(?:leading|global|independent|cloud-based|enterprise|specialist|industry|technology) ){0,5}(?:(?:leader in|provider of|supplier of) (?:an? )?(?:(?:ai-powered|cloud-based|specialized|enterprise) ){0,3})?$",re.I)
PRICING=[(re.compile(r, re.I),label) for r,label in (
    (r"\b(?:usage[- ]based|consumption[- ]based|pay[- ]as[- ]you[- ]go)\b","사용량 기반 과금"),
    (r"\bper[- ](?:user|seat)\b","좌석·사용자별 과금"),
    (r"\bperpetual licen[cs]es?\b","영구 라이선스"),(r"\bsubscriptions?\b","구독 과금"),
    (r"\btransaction[- ]based fees?\b","거래별 수수료"))]
EXIT_HINT=re.compile(r"divest|divested|sale of|sold|discontinu|ceased|no longer|wound down",re.I)
BUYER=re.compile(r"\b(?:compet(?:e|ing) (?:primarily )?with|competition from|such as our competitors|our (?:competitors|suppliers|vendors|customers|clients) (?:also |can |may )?(?:offer|supply|sell|provide|produce|own|operate)|(?:our customers|our clients) (?:to |can |may )?(?:build|develop|offer|sell) their (?:own )?)",re.I)
DEPENDENT_USE=re.compile(r"\b(?:(?:used|included|installed|incorporated|integrated|embedded) (?:in|into|with)|(?:components?|heads|substrates?|chips?|parts?|accessories) (?:for|of)|(?:internal|our global) (?:[\w-]+ ){0,3})\s*$",re.I)
SPECULATIVE=re.compile(r"\b(?:expected to be available|will be available|(?:the company|the group) (?:may|might|could|intends? to)|upsell opportunities|we hope to|potential use cases|potential benefits of implementing|in our internal|our employees (?:can |may )?(?:use|access)|employment benefits|career development opportunities|in-house development opportunities|our employees at all levels|help employees map their career|for use in|go-to-market strategy|our (?:primary|major|principal) competitors|we (?:continuously )?monitor and enhance our|through our website|we provide a variety of educational resources)\b",re.I)
END_MARKET=re.compile(r"\b(?:accessories? for|components? for|incorporate into|integrate into a customer|options to build their|ssds? for|use in|customer devices?|compared to)\b",re.I)
QUALIFIERS={
    "SOFT.APP.VERT.LEARN":re.compile(r"\b(?:schools?|universit(?:y|ies)|teachers?|students?|learners?|education customers|our clients|customer training platform|corporate clients)\b",re.I),
    "SOFT.APP.VERT.COMMERCE":re.compile(r"\b(?:merchants?|selling partners|retailers?|brands?|businesses|Adobe Commerce)\b",re.I),
}
EXCLUSIONS={
    "SOFT.APP.CRM.CDP":r"financial close|invoice.to.cash|account reconciliation|inform our",
    "SOFT.APP.ERP.CAD":r"\bTCAD\b|technology computer.aided design",
    "SOFT.APP.VERT.LEARN":r"training courses and an online learning management|through .{0,45} university|in[- ]house|our employees|career development|leadership development",
    "MEDIA.GAME.PUBLISH":r"mobile games (?:advertising|marketing)|advertising for (?:mobile|video) games",
    "SOFT.APP.HCM.PAY":r"payment slips|payment method|pay payroll|payroll debit card programs",
    "SOFT.SEC.ID.MFA":r"identity and access management (?:practitioners|professionals|specialists)",
}
EXCLUSIONS={code:re.compile(pattern,re.I) for code,pattern in EXCLUSIONS.items()}


@dataclass(frozen=True)
class Offering:
    code:str
    ko:str
    en:str
    use:str
    aliases:str
    pattern:str


def load_rules():
    with Path(__file__).with_name("software_offerings.psv").open(encoding="utf8") as f:
        next(f)
        return [Offering(*line.rstrip("\n").split("|",5)) for line in f if line.strip()]


RULES=load_rules()
BY_CODE={r.code:r for r in RULES}
FILING_PHRASES=defaultdict(list)
with Path(__file__).with_name("software_filing_phrases.psv").open(encoding="utf8") as f:
    next(f)
    for entry in f:
        if entry.strip():
            symbol,code,fragment,*pricing=entry.rstrip("\n").split("|")
            FILING_PHRASES[symbol].append((BY_CODE[code],fragment.casefold(),pricing[0] if pricing else ""))


def first_literals(tokens):
    """Index the literal beginnings of each alternative; always verify its full regex."""
    prefix=""
    for i,(op,arg) in enumerate(tokens):
        if op is regex_parser.LITERAL:
            ch=chr(arg)
            if not ch.isalnum():break
            prefix+=ch.lower()
        elif prefix:
            break
        elif op is regex_parser.BRANCH:
            return set().union(*(first_literals([*branch,*tokens[i+1:]]) for branch in arg[1]))
        elif op is regex_parser.SUBPATTERN:
            return first_literals([*arg[-1],*tokens[i+1:]])
        elif op is regex_parser.MAX_REPEAT:
            with_prefix=first_literals([*arg[2],*tokens[i+1:]])
            return with_prefix|first_literals(tokens[i+1:]) if not arg[0] else with_prefix
        else:
            break
    return {prefix}


starts=defaultdict(list)
for rule in RULES:
    check=re.compile(r"(?:"+rule.pattern+r")\b",re.I)
    for word in first_literals(list(regex_parser.parse(rule.pattern,0))):
        if not word:raise ValueError(f"{rule.code} requires an explicit product-word prefix")
        starts[word].append((rule,check))
TRIGGERS=re.compile(r"\b(?:"+"|".join(sorted(starts,key=len,reverse=True))+")",re.I|re.ASCII)
CANDIDATE_PATTERNS={w:[p for k,choices in starts.items() if w.startswith(k) for p in choices] for w in starts}


def matches(text):
    for anchor in TRIGGERS.finditer(text):
        for rule,pattern in CANDIDATE_PATTERNS[anchor[0].lower()]:
            hit=pattern.match(text,anchor.start())
            if hit:yield rule,hit


def seller_name(ticker,name):
    marks=[re.escape(ticker)] if len(ticker)>=3 else []
    clean=re.split(r",|\b(?:incorporated|inc\.?|corp\.?|corporation|holdings?|group|plc|limited|ltd\.?|technologies|co\.)\b",name,flags=re.I)[0].strip(" .")
    if len(clean)>2:marks.append(re.escape(clean))
    return re.compile(r"\b(?:"+"|".join(marks or ["(?!)"])+r")\s+(?:also\s+)?(?:offers|provides|markets|licenses|sells|publishes|manufactures|operates|delivers|is a (?:leading |global )?(?:provider|developer))\b",re.I)


def screen(sentence,ticker,company):
    if not TRIGGERS.search(sentence):return []
    own=OWN.search(sentence) or company.search(sentence) or SELLER.search(sentence)
    dev=DEVELOP.search(sentence)
    branded=BRANDS.get(ticker)
    if not own and not dev and not (branded and branded.search(sentence)) and not re.search(r"\b(?:our|we are)\b",sentence,re.I):return []
    if BLOCK.search(sentence) or BUYER.search(sentence) or SPECULATIVE.search(sentence) or (EXIT_HINT.search(sentence) and EXIT.search(sentence)):return []
    rows=[]
    for item,hit in matches(sentence):
        if any(symbol!=ticker and not {symbol,ticker}<={"GOOG","GOOGL"} and mark.match(hit[0]) for symbol,mark in BRANDS.items()):continue
        branded_product=branded and branded.match(hit[0]) and FUNCTION.search(sentence)
        own_product=(POSSESSIVE.search(sentence[:hit.start()]) and FUNCTION.search(sentence[hit.start():])) or DESCRIBES_SELLER.search(sentence[:hit.start()])
        if not own and not dev and not branded_product and not own_product:continue
        if own and own.start()>hit.end() and not branded_product and not re.search(r"\bour\s+[^.;]{0,45}$",sentence[:hit.start()],re.I):continue
        if re.search(r"\b(?:customer|clients?|third[- ]party|merchant|buyers?)['’]s?\s+(?:own\s+)?[^,.]{0,30}$",sentence[:hit.start()],re.I):continue
        if (DEPENDENT_USE.search(sentence[:hit.start()]) or re.match(r"\s+(?:customers?|partners?|resellers?|subscribers?)\b",sentence[hit.end():],re.I)
            or re.search(r"\b(?:other than|except for|exclud(?:es|ing))\s*$",sentence[:hit.start()],re.I)):continue
        if item.code.startswith("TECH.") and END_MARKET.search(sentence):continue
        if item.code in QUALIFIERS and not QUALIFIERS[item.code].search(sentence):continue
        if item.code in EXCLUSIONS and EXCLUSIONS[item.code].search(sentence):continue
        stage="제품 개발" if dev and not (own or branded_product) else "제품·서비스 제공"
        pricing=""
        for expression,label in PRICING:
            if expression.search(sentence) and not re.search(r"\b(?:except|excepting|excluding|other than)\b",sentence,re.I):
                pricing=label
                break
        detail=item.use+(" · "+pricing if pricing else "")
        rows.append((item.code,stage,detail,pricing))
    return rows


def business_blocks(text,form):
    start=re.compile(r"^(?:item\s+1\s*[.:-]?\s*business|item\s+4\s*[.:-]?\s*information on the company|b[.]\s*business overview)\s*[.:-]?$",re.I)
    end=re.compile(r"^(?:item\s+1a\s*[.:-]?\s*risk factors|item\s+2\s*[.:-]?\s*properties|item\s+4a\s*[.:-]?|item\s+5\s*[.:-]?\s*operating)",re.I)
    for i,s in enumerate(text):
        if len(s)>110 or not start.match(s.strip()):continue
        j=next((k for k in range(i+1,len(text)) if len(text[k])<125 and end.match(text[k].strip())),len(text))
        if j-i>=12:return text[i+1:j]
    # Foreign annual report exhibits and amendments may omit Item 4's heading.
    return text if form!="10-K" else text[:650]


def sentences(blocks):
    for block in blocks:
        if not 32<=len(block)<=20000:continue
        for s in SPLIT.split(block):
            s=s.strip(" \n\t*-")
            if 32<=len(s)<=760:yield s


def candidates(data,db):
    by_id={}
    for s in _csv(data/"universe.csv"):
        if s["cik"]:by_id.setdefault(s["cik"],s)
    sectors={r["cik"]:r for r in _csv(data/"nasdaq_industries.csv")}
    sic={r["cik"]:r["sic"] for r in db.execute("select cik,sic from issuers")}
    additional={"META","GOOG","GOOGL","AMZN","TTD","APP","ROKU","DOCU","CLBT","GEN","NFLX","EA","TTWO","ZBRA","PINS","DUOL","PYPL","SOFI"}
    picked={}
    for cik,s in by_id.items():
        nq=sectors.get(cik,{})
        if (sic.get(cik)=="3674" or nq.get("industry")=="Semiconductors"):continue
        if (nq.get("sector")=="Technology" or sic.get(cik,"").startswith(("737","357","366"))
            or s["ticker"] in additional or s["ticker"] in FILING_PHRASES or "Computer" in nq.get("industry","")):picked[cik]=s
    # Annual-report offer passages also identify software units classified outside Technology.
    for r in db.execute("""select f.cik,p.offers from peer_passages p join filings f using(accession)
                          where f.active=1 and f.priority=0 and length(p.offers)>3"""):
        cik=r["cik"]
        if cik in picked or cik not in by_id or sic.get(cik)=="3674" or sectors.get(cik,{}).get("industry")=="Semiconductors":continue
        s=by_id[cik]
        seller=seller_name(s["ticker"],s["name"])
        if any(screen(t,s["ticker"],seller) for t in json.loads(r["offers"])):picked[cik]=s
    return picked


def documents(db,cik,cache):
    entries=[dict(r) for r in db.execute("""select accession,filed,url,form from filings where cik=? and active=1
                and form in ('10-K','20-F','40-F','10-Q','8-K','6-K') order by filed desc, accession desc""",(cik,))]
    annual=next((d for d in entries if d["form"] in ANNUAL),None)
    if not annual:return None,[],[]
    docs=[]
    for doc in entries:
        if doc["filed"]<annual["filed"]:break
        path=cache/(doc["accession"]+".json.gz")
        if path.exists():docs.append((doc,path))
        for exhibit in db.execute("select url from reviewed_exhibits where accession=? and status='reviewed'",(doc["accession"],)):
            suffix=hashlib.sha256(exhibit["url"].encode()).hexdigest()[:14]
            xp=cache/(doc["accession"]+".exhibit."+suffix+".json.gz")
            if xp.exists():docs.append(({**doc,"url":exhibit["url"]},xp))
    return annual,[x for x in docs if x[0]["form"] in ANNUAL],[x for x in docs if x[0]["form"] not in ANNUAL]


def review(security,annual,primary,later):
    ticker=security["ticker"]
    if not primary:
        return [],("source_unavailable","최신 연차 공시의 본문을 확인할 수 없음",annual or {})
    company=seller_name(ticker,security["name"])
    offers,exits={},{}
    phrases=FILING_PHRASES.get(ticker,())
    for doc,path in [*primary,*later]:
        text=json.loads(gzip.decompress(path.read_bytes()))
        for s in sentences(block for block in text if EXIT_HINT.search(block)):
            exit_phrase=EXIT.search(s)
            if exit_phrase and not BUYER.search(s):
                for item,hit in matches(s):
                    if abs(hit.start()-exit_phrase.start())<145:exits[item.code]=max(doc["filed"],exits.get(item.code,""))
        source=business_blocks(text,doc["form"]) if doc["form"] in ANNUAL else text
        for s in sentences(source):
            folded=s.casefold()
            explicit={item.code:(item,price) for item,fragment,price in phrases if fragment in folded}
            if explicit and (EXIT.search(s) or SPECULATIVE.search(s)):
                explicit={}
            classifications=[(code,stage,detail,pricing,False) for code,stage,detail,pricing in screen(s,ticker,company) if code not in explicit]
            classifications.extend((item.code,"제품·서비스 제공",item.use+(" · "+price if price else ""),price,True)
                                   for item,price in explicit.values())
            for code,stage,detail,pricing,checked in classifications:
                # Prefer a direct, dated issuer offer and a readable sentence, retaining a demonstrated pricing basis.
                score=(stage!="제품 개발",checked,bool(pricing),doc["filed"],-len(s))
                if code not in offers or score>offers[code][0]:
                    offers[code]=(score,dict(ticker=ticker,cik=security["cik"],code=code,stage=stage,detail=detail,
                                            date=doc["filed"],source=doc["url"],quote=s,scope="project" if stage=="제품 개발" else "segment"))
    rows=[r for _,r in offers.values() if r["date"]>exits.get(r["code"],"")]
    status="verified" if rows else "reviewed_unresolved"
    reason=f"공시로 확인한 세부 제품·서비스 {len(rows)}개" if rows else "최신 공시에서 발행사 자체 제품·용도·제공 단계를 함께 확인하지 못함"
    return rows,(status,reason,annual)


def build(data):
    db=sqlite3.connect(f"file:{(data/'filing_research.sqlite3').as_posix()}?mode=ro",uri=True)
    db.row_factory=sqlite3.Row
    chosen=candidates(data,db)
    roles,reviews=[],[]
    cache=data.parent/".cache"/"filing-research"/"texts"
    for cik,s in sorted(chosen.items(),key=lambda i:i[1]["ticker"]):
        annual,primary,later=documents(db,cik,cache)
        rows,(state,reason,doc)=review(s,annual,primary,later)
        roles.extend(rows)
        reviews.append(dict(ticker=s["ticker"],cik=cik,state=state,reason=reason,date=doc.get("filed",""),source=doc.get("url","")))
    db.close()
    term_count=write_taxonomy(data)
    _write_csv(data/"software_roles.csv",ROLE_FIELDS,sorted(roles,key=lambda r:(r["ticker"],r["code"])))
    _write_csv(data/"software_review.csv",REVIEW_FIELDS,reviews)
    print(f"Reviewed {len(reviews)} issuers; sourced roles {len(roles)} across {len({r['cik'] for r in roles})} issuers; new definitions {term_count}")


def write_taxonomy(data):
    existing={r["code"] for f in data.glob("*taxonomy.csv") if f.name!="software_taxonomy.csv" for r in _csv(f)}
    terms=[]
    for code,(ko,en) in PARENTS.items():
        if code not in existing:terms.append(term(code,ko,en,ko+"의 사업·제품 세부 분류",ko))
    for r in RULES:
        if r.code not in existing:terms.append(term(r.code,r.ko,r.en,r.use,r.aliases))
    _write_csv(data/"software_taxonomy.csv",TERM_FIELDS,terms)
    return len(terms)


def term(code,ko,en,definition,aliases):
    return dict(code=code,parent=code.rpartition(".")[0],name_ko=ko,name_en=en,definition=definition,
                inclusion="발행사가 이 제품·기능을 고객에게 제공하거나 직접 개발 중이라고 공시에 명시",
                exclusion="고객·협력사 제품, 사내용 도입, 중단·매각 사업, 계획 또는 경쟁사 언급",
                examples=aliases,basis="SEC 연차·분기 공시와 후속 공시의 제품·서비스 설명 및 원문 인용")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    build(parser.parse_args().data.resolve())
