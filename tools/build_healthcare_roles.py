"""Identify issuer-owned healthcare products in the cached EDGAR documents, including subsequent exits."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from collections import Counter, defaultdict
import csv
from datetime import date
import gzip
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import clinical_markets as clinical
from market_data import _write_csv
from tools.healthcare_rules import INDICATIONS, MODALITIES, PRODUCTS, MORE_INDICATIONS, MORE_PRODUCTS

ROLE_FIELDS="ticker cik code stage detail date source quote scope".split()
REVIEW_FIELDS="ticker cik state reason date source".split()
TAX_FIELDS="code parent name_ko name_en definition inclusion exclusion examples basis".split()
SICS=set("2833 2834 2835 2836 3841 3842 3843 3844 3845 3851 3826 3821 5047 5048 5122 5912 6324 8000 8011 8021 8049 8050 8051 8060 8062 8063 8069 8071 8082 8090 8093 8731".split())
NAMES=re.compile(r"\b(?:biopharma\w*|biotech\w*|therapeutics|pharma(?:ceuticals?)?|diagnostics|medtech|medical devices|oncology|biosciences)\b",re.I)
HEALTH_FILING={"10-K","20-F","40-F","10-Q","8-K","6-K"}
PRIMARY={"10-K","20-F","40-F","10-Q"}
DATECUT=550
SENT=re.compile(r"(?<!U\.S\.)(?<!e\.g\.)(?<!i\.e\.)(?<=[.?!])\s+(?=[A-Z“‘])|[;•]")
# Verb matching is case-insensitive; branded names after 'our' retain the name's case.
OWN=re.compile(r"\b(?:(?i:we (?:are|have|develop\w*|design\w*|manufacture\w*|offer\w*|provide\w*|commercialize\w*|market\w*|sell|launch\w*|conduct\w*|distribute\w*|operate\w*|initiat\w*|evaluat\w*|report\w*|received|completed|produce\w*|announc\w*|focus\w*)|our (?:lead|clinical|commercial|current|key|main|proprietary|principal|approved|marketed|only|first|second|third|most advanced|investigational|product|therap\w*|medicin\w*|program|pipeline|candidate|portfolio|platform|device|system|service|focus|technolog\w*|drug|Phase ))|[Oo]ur [A-Z][A-Za-z0-9-]{2,})")
PRODUCT_OWNER=re.compile(r"\b(?:we (?:also |currently |primarily )?(?:offer|provide|develop|design|manufacture|market|sell|distribute|operate|commercialize|launched|produce)|we (?:are|have) (?:a|developed|launched|marketed)|our (?:products?|systems?|portfolio|commercial|principal|proprietary|services?|first|lead|platform)|our [^ ,]{2,40} (?:system|product|platform|device|test|service))",re.I)
DRUG_OWNER=re.compile(r"\b(?:our .{0,55}?(?:candidate|program|pipeline|product|medicine|therap|trial|portfolio|drug|platform)|we (?:also |currently |are |have |primarily |successfully )*(?:develop|conduct|advanc|initiated|complet|market|commercializ|sell|launch|announc|report|receiv)|we are (?:an? |a clinical.stage |a commercial.stage ).{0,65}?(?:pharma|biotech|therapeutic))",re.I)
TREAT=re.compile(r"\b(?:treat(?:ing|ment)?(?: of)?|prevention of|prevent(?:ing)?|indicat(?:ed|ion) for|patients? (?:with|who have)|individuals? (?:with|suffering from)|therap(?:y|ies) for|in (?:adults|children|patients) with)\b",re.I)
OUTSIDE=re.compile(r"\b(?:competitors?|competing|third[- ]part(?:y|ies)|our clients?|our customers?|our licensees?|former(?:ly)?|previously(?: known as)?|market size|market opportunity|other companies|standard of care|rival|we (?:are|were) (?:not|unable)|we (?:do|did|have) not|we may|we might|we could|we will|we (?:plan|intend|expect|hope) to|if (?:we|approved)|on behalf of|sold the rights|rights (?:were|have been) transferred|have no approved|adverse events?|risk factors?|risks? associated|insurance coverage|nonclinical toxicology)\b",re.I)
MED_SALE=re.compile(r"\b(?:we (?:also |currently |directly )?(?:sell|market|offer|distribute|operate|commercialize|provide)|we (?:have )?launched|sales of our|(?:our|commercially) marketed|commercial(?:ly available|ized| products?)|we manufacture and (?:sell|distribute)|our sales of|revenue (?:was |is )?(?:generated|derived) from)\b",re.I)
APPROVAL=re.compile(r"\b(?:received (?:FDA |regulatory |marketing )?approval|(?:FDA|EMA)[- ]approved|approved (?:by|for)|FDA clearance|marketing authorization)\b",re.I)
PRECLIN=re.compile(r"\b(?:preclinical|pre-clinical|nonclinical) (?:stage|development|studies|candidate|program)\b",re.I)
UNSURE=re.compile(r"\b(?:expect|plan|prepar|intend|potential|designing|potentially|anticipated|proposed|will|can|could|may|aim)\w*\b",re.I)
CHALLENGE=re.compile(r"\b(?:unsuccessful|did not meet|failed to meet|termination|terminated|discontinued|ceased|suspended|halted|divested|divestiture|sold|out[- ]licensed|licensed out|wind[- ]down|no longer|withdrawn|rel[iy]+ on|subject to|licens(?:ed|ing) to|to compete)\b",re.I)
EXIT=re.compile(r"\b(?:we (?:have |recently |subsequently |also )*(?:discontinued|terminated|ceased|halted|divested|suspended|sold|out[- ]licensed)|discontinu(?:ed|ation of) (?:our |further )?(?:development|commercialization|the (?:clinical|phase)|the program)|we (?:are )?no longer (?:develop|pursu|market|sell)|we (?:decided|elected) (?:to discontinue|not to pursue)|(?:development|clinical trial) of .{1,45} (?:was|has been) (?:terminated|discontinued|suspended)|(?:was|has been) (?:placed on (?:a )?clinical hold|discontinued)|decision to discontinue|withdrew (?:the |our )?(?:marketing|product)|terminated the (?:collaboration|license) agreement)\b",re.I)
ALL_EXIT=re.compile(r"\b(?:ceased (?:all|substantially all) (?:business|operations|research and development)|discontinued (?:development of |our )?all (?:drug|product|pipeline|research|clinical) (?:development |activities|programs)|sold substantially all (?:of )?our (?:operating )?assets)\b",re.I)
ASSET=re.compile(r"\b(?:[A-Z]{1,8}[-–]\d{1,6}[A-Za-z]{0,3}|[A-Za-z]{4,}(?:mab|nib|ersen|siran|tide|cept|gene|cel|stat|parib)|[A-Za-z][A-Za-z0-9-]{2,}(?=[®™]))\b",re.I)
ANCHOR=re.compile(r"\b(?:our|we)\b",re.I)
REGISTRANT=re.compile(r"\b[Tt]he Company(?:(?:'s|’s)| (?:is|has|develops|provides|commercializes|markets|offers|sells|operates|manufactures|designs|distributes))\b")
GROUPS={"MOD":"치료 방식","RESP":"호흡기 질환","CV":"심혈관 질환","EYE":"안과 질환","INF":"감염성 질환","RENAL":"신장 질환","DIAB":"당뇨병 기기","DENT":"치과 기기","NEURO":"신경계 기기","VET":"동물 의료"}
DISCLAIM=re.compile(r"\b(?:adversely|classification of|classified as|we compete|commercialized by|developed by (?:our|a) (?:partner|collaborator)|(?:our|their) ability to|our competitors?|approved (?:products|medicines) (?:from|include those of)|regulatory authorities|will be regulated|may (?:increase|decrease|require|result)|statutory|infringe|stock options|reimbursement (?:rates|policy)|clinical hold|would no longer|right to terminate)\b",re.I)
POSSESSION=re.compile(r"\bour (?:(?:own|proprietary|clinical|commercial|existing|approved|investigational|advanced|novel|next[- ]generation|first|new|lead|current|high[- ]throughput) ){0,3}$",re.I)
MEDICINE_LIST=re.compile(r"\bwe (?:have|market|commercialize|sell) (?:approved |marketed )?(?:medicines|drugs|therapies|products) for\b",re.I)
COMMON_ASSETS={"covid-19","phase-1","phase-2","phase-3","phase-4","type-1","type-2","form-10"}
VETERINARY=re.compile(r"\b(?:canine|feline|veterinary|animal models?|in mice|in rodents|pet owners?|veterinarians?)\b",re.I)
SECONDARY=re.compile(r"\b(?:other pharmaceutical|other biotechnology|other biopharmaceutical|we are aware of other|acquired assets|clinical trial inventory|regulatory landscape|could believe|regulatory agencies|may be applied|adverse effects of|compar(?:ed|ison) (?:with|to) other|more (?:complex|costly|expensive) than|more than (?:bringing|traditional)|unlike (?:most|other)|for most small molecule|as gene therapies|as a gene therapy|would adversely|remain uncertain|remains uncertain|positioned to unlock|we strive to become|depend heavily on|purchases of our products by|sold .*? to our|employee (?:retirement|wellness|stock purchase)|benefits (?:for|to) our employees|paid parental leave|paid time off|our ability to|to our employees)\b",re.I)
SUPPORT=re.compile(r"\b(?:synthesis (?:of|manufacturing)|manufacturing platform for|manufacturing .*? on behalf|contract (?:development|manufacturing)|raw materials for|supply agreements? for|used by (?:pharma|other companies)|components for|suitability of|licensed to|royalties (?:on|from)|were in clinical|competitive landscape)\b",re.I)
NON_TARGET=re.compile(r"\b(?:for (?:the )?(?:treatment|prevention) of (?:[^.;]{4,95}?) in (?:patients|adults|children|individuals) with|(?:dysfunction|toxicity|reaction|complication|a history|at risk) (?:resulting |arising )?(?:from|of))\b",re.I)
MEDICAL_CUSTOMER=re.compile(r"\b(?:to|by|at|through|contract(?:s|ed)? with|from|suppliers? to|for use by) (?:the |other |independent |outpatient )?(?:dialysis|hospice|clinical laborator|primary care|outpatient|home health|contract research|medical clinic)",re.I)
NAMED=re.compile(r"(?i:\b(?:our (?:lead|approved|investigational|product|clinical) (?:product |drug )?candidate|trial (?:of|evaluating)|we are developing|we (?:sell|offer|market)|our (?:product|medicine))\s*[,:(]?\s*)([A-Z]{1,8}[-–]?\d{2,6}[a-zA-Z]?|[A-Za-z][A-Za-z0-9-]*(?=[®™])|[a-z]{4,}(?:mab|nib|ersen|siran|tide|cept|parib|stat))\b")


def publishable(code,s,vocab):
    if SECONDARY.search(s):return False
    if re.search(r"\b(?:also the targets of|competition (?:from|with)|our (?:current |existing |largest |potential )?(?:customers?|clients?) (?:are|develop|manufactur|produce)|we (?:sell|market|distribute) our products to (?:healthcare|health care|medical) providers)\b",s,re.I):return False
    group=vocab.meta[code][2]
    if group!="product" and SUPPORT.search(s):return False
    if code.startswith(("HEALTH.CARE.","HEALTH.CRO.")) and MEDICAL_CUSTOMER.search(s):return False
    if code.startswith(("HEALTH.CARE.","HEALTH.CRO.")) or code=="HEALTH.DIAG.LAB":
        view=REGISTRANT.sub(registrant_pronoun,s) if "Company" in s else s
        matched=False
        for hit in vocab.pattern.finditer(view):
            if vocab.entries[hit.lastgroup][0]!=code:continue
            before=view[max(0,hit.start()-120):hit.start()]
            after=view[hit.end():hit.end()+75]
            # A trial sponsor calls its vendor "our CRO"; this is insufficient to identify a supplier.
            if re.search(r"\b(?:agreements?|expenses?|costs?|customers?|vendor|partners?|outsourc\w*|engag\w* with|conducted (?:through|by)|providers? of)\b",before,re.I):continue
            supplied=re.search(r"\bwe (?:also |directly |currently )?(?:own(?: and operate)?|operate|deliver|provide|offer|sell|market)\b(?:\s+(?:a|an|the|our|integrated|comprehensive|range|suite|of|specialized|home|health|and|hospice|both|outpatient|related|various|medical|clinical|other|skilled|advanced|global|broad|managed|cost.effective|throughout|primarily)){0,10}\s*$",before,re.I)
            by_issuer=re.match(r"\s+(?:that |which )?(?:we (?:provide|operate|offer|deliver)|provided by us)",after,re.I)
            supplier_identity=re.search(r"\bwe are (?:a|an) (?:leading |global |full[- ]service |integrated |specialized |multinational |independent )*$",before,re.I)
            supplied_unit=re.search(r"\b(?:sales of our|revenue from our|we derive revenue from|our (?:principal|primary) business is|our services include)\s*$",before,re.I)
            owned_unit=bool(re.search(r"\bour\s*$",before,re.I) and re.match(r"\s+(?:business|subsidiary|division|segment)\b",after,re.I))
            if code=="HEALTH.CRO.CDMO" and re.search(r"medical devices?|surgical instruments?",view,re.I):continue
            if supplied or by_issuer or supplier_identity or supplied_unit or owned_unit:matched=True;break
        if not matched:return False
    if code=="HEALTH.DEV.RADPLAN" and not re.search(r"radiation|radioactiv|radiotherapy|brachytherapy",s,re.I):return False
    if group=="condition":
        hits=[m for m in vocab.pattern.finditer(s) if vocab.entries[m.lastgroup][0]==code]
        if hits and all(NON_TARGET.search(s[max(0,m.start()-155):m.start()]) for m in hits):return False
    return True


def registrant_pronoun(m):
    verb=m[0].split()[-1]
    if verb.endswith(("'s","’s")):return "Our"
    return "We "+{"is":"are","has":"have"}.get(verb,verb.removesuffix("s"))


def read(path):
    with path.open(encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))


class Vocabulary:
    def __init__(self,data):
        self.entries={}
        signal=set()
        indications=[]
        for r in read(data/"therapeutic_indications.csv"):
            aliases=["(?"+(":" if a.isupper() else "i:")+re.escape(a)+")" for a in r["aliases"].split("|")]
            indications.append(("HEALTH.DRUG."+r["code"],r["name_ko"]+" 치료제",r["name_en"]+" therapeutics","|".join(aliases)))
        indications.extend(("HEALTH.DRUG."+c,ko+" 치료제",en+" therapeutics","(?i:"+pattern+")") for c,ko,en,pattern in INDICATIONS+MORE_INDICATIONS)
        patterns=[]
        for group,values in (("condition",indications),("modality",MODALITIES),("product",PRODUCTS+MORE_PRODUCTS)):
            for code,ko,en,pattern in values:
                key="h"+str(len(self.entries))
                self.entries[key]=(code,ko,en,group)
                patterns.append(f"(?P<{key}>"+(pattern if group=="condition" else "(?i:"+pattern+")")+")")
                signal.update(w[:3].lower() for w in re.findall(r"[A-Za-z]{2,}",pattern))
        self.pattern=re.compile(r"(?<!\w)(?:"+"|".join(patterns)+r")(?!\w)")
        # This union has no capture groups and skips administrative and financial prose before
        # running the more expensive expression that identifies individual roles.
        self.signal=re.compile(r"\b(?:"+"|".join(sorted(signal))+")",re.I)
        self.meta={x[0]:x[1:] for x in self.entries.values()}

    def taxonomy(self,data):
        original={r["code"] for p in ("taxonomy.csv","product_taxonomy.csv","therapeutic_indications.csv") for r in read(data/p) if p!="therapeutic_indications.csv"}
        original.update("HEALTH.DRUG."+r["code"] for r in read(data/"therapeutic_indications.csv"))
        meta=dict(self.meta)
        for code in list(meta):
            parent=code.rpartition(".")[0]
            while parent and parent not in original and parent not in meta:
                leaf=parent.rpartition(".")[2]
                ko=GROUPS.get(leaf,{"IMM":"면역질환","IMAGING":"진단 영상","GI":"위장관 질환","DRUGDEL":"약물 전달 기기"}.get(leaf,leaf))
                if leaf=="RENAL" and parent.startswith("HEALTH.DEV"):ko="신장 치료 기기"
                meta[parent]=(ko,{"MOD":"Therapeutic modalities","RESP":"Respiratory diseases","CV":"Cardiovascular diseases","EYE":"Ophthalmology","INF":"Infectious disease","RENAL":"Renal health","DIAB":"Diabetes devices","DENT":"Dental devices","NEURO":"Neuromodulation","IMAGING":"Diagnostic imaging","VET":"Animal health","GI":"Gastrointestinal diseases","DRUGDEL":"Drug delivery devices"}.get(leaf,ko),"parent")
                parent=parent.rpartition(".")[0]
        for code,(ko,en,group) in sorted(meta.items()):
            if code in original:continue
            domain={"condition":"치료 적응증","modality":"의약품 치료 방식","product":"의료 제품·서비스","parent":"상위 제품군"}[group]
            yield dict(code=code,parent=code.rpartition(".")[0],name_ko=ko,name_en=en,definition=f"{ko}에 해당하는 {domain}",inclusion="발행사가 개발·허가·판매 또는 제공하는 제품의 명시적 공시",
                       exclusion="위험요인, 경쟁사·고객 제품, 종료된 사업, 미확인 개발 계획",examples=en,basis="SEC 공시 발행사·제품·단계·기준일")


def stage(s,kind):
    if MED_SALE.search(s):return "판매·공급 공시",4
    other_drug=re.search(r"\b(?:in combination with|compared with|compared to|control group|approved alternatives?|unapproved|seeking (?:FDA )?approval|pending approval|not (?:yet )?approved)\b",s,re.I)
    if (APPROVAL.search(s) or MEDICINE_LIST.search(s) and "approved" in s.lower()) and not (UNSURE.search(s) or other_drug):return "허가·승인 공시",3
    phases={clinical._phase(m) for m in clinical.PHASE.finditer(s)}
    if len(phases)==1 and not UNSURE.search(s):return next(iter(phases))+" 공시",3
    if PRECLIN.search(s) and not phases and not UNSURE.search(s):return "전임상 공시",2
    if re.search(r"\b(?:clinical[- ]stage programs?|in (?:late[- ]stage )?clinical development)\b",s,re.I):return "임상 개발 공시 · 세부 단계 미확인",2
    if kind=="product" and re.search(r"\b(?:customers (?:use|are using)|in use|installed base|commercial shipments?|shipments of our|currently (?:used|available)|we operate)\b",s,re.I):return "공급·운영 공시",3
    if kind=="product" and re.search(r"\b(?:we (?:are )?develop|under development|prototype|investigational|feasibility study|clinical trial)\w*",s,re.I):return "기기·서비스 개발 공시",2
    return ("제품·서비스 공시" if kind=="product" else "후보·프로그램 공시"),1


def classify(blocks,vocab,year):
    selected={};negative=set();ended_assets=set();stop_all=False
    for block in blocks:
        if not isinstance(block,str) or len(block)>20000 or len(block)<35:continue
        if not (ANCHOR.search(block) or REGISTRANT.search(block) or EXIT.search(block) or ALL_EXIT.search(block)):continue
        has_exit=bool(EXIT.search(block) or ALL_EXIT.search(block))
        if not has_exit and not vocab.signal.search(block):continue
        for sentence in SENT.split(block):
            original=sentence.strip()
            s=REGISTRANT.sub(registrant_pronoun,original) if "Company" in original else original
            if not 32<=len(s)<=900:continue
            if has_exit and ALL_EXIT.search(s) and not UNSURE.search(s):stop_all=True
            exited=has_exit and bool(EXIT.search(s)) and not re.search(r"\b(?:if|may|might|could|risk of|would|can be)\b",s,re.I)
            if exited:ended_assets.update({x.casefold() for x in ASSET.findall(s)}-COMMON_ASSETS)
            if not exited and (not vocab.signal.search(s) or not (OWN.search(s) or clinical.OWNER.search(s)) or OUTSIDE.search(s) or CHALLENGE.search(s) or DISCLAIM.search(s)):continue
            years=[int(y) for y in re.findall(r"\b((?:19|20)\d{2})\b",s)]
            if not exited and years and max(years)<year-1:continue
            hits=list(vocab.pattern.finditer(s))
            if not hits:continue
            if exited:
                negative.update(vocab.entries[h.lastgroup][0] for h in hits)
                continue
            for hit in hits:
                code,ko,en,kind=vocab.entries[hit.lastgroup]
                if VETERINARY.search(s) and not code.startswith("HEALTH.VET."):continue
                if not publishable(code,s,vocab):continue
                direct=POSSESSION.search(s[max(0,hit.start()-75):hit.start()])
                listed=MEDICINE_LIST.search(s[:hit.start()])
                marketed=re.search(r"\b[Ww]e (?:offer|market|sell) [A-Z][A-Za-z0-9®™-]+ for the treatment of",s)
                if kind=="product":
                    if not (PRODUCT_OWNER.search(s) or direct):continue
                elif not (DRUG_OWNER.search(s) or direct or listed or marketed or clinical.OWNER.search(s)):continue
                elif kind=="condition" and not (listed or TREAT.search(s[max(0,hit.start()-105):hit.start()])):continue
                phase,rank=stage(s,kind)
                if kind!="product" and rank==1 and not re.search(r"\b(?:candidate|development|developing|program|trial|product|therapeutic|medicine|investigational)\b",s,re.I):continue
                if sum(vocab.entries[h.lastgroup][3]=="condition" for h in hits)>1 and phase.startswith("Phase"):
                    phase,rank="후보·프로그램 공시",1
                if code in selected:
                    prior=selected[code]
                    if prior[0]>rank or prior[0]==rank and (prior[2].endswith("."),-len(prior[2]))>=(s.endswith("."),-len(s)):continue
                selected[code]=(rank,phase,original,{x.casefold() for x in ASSET.findall(s)}-COMMON_ASSETS)
    return selected,negative,ended_assets,stop_all


def documents(db,data,roster):
    cache=data.parent/".cache"/"filing-research"/"texts"
    evidence={r[0] for r in db.execute("SELECT DISTINCT cik FROM evidence WHERE code LIKE 'HEALTH.%'")}
    issuers={r["cik"]:dict(r) for r in db.execute("SELECT * FROM issuers") if r["sic"] in SICS or r["cik"] in evidence or (r["sic"]!="6770" and NAMES.search(r["name"] or ""))}
    filings=defaultdict(list)
    for raw in db.execute("SELECT cik,accession,form,filed,url FROM filings WHERE active=1 ORDER BY filed DESC,accession DESC"):
        r=dict(raw)
        if r["cik"] not in issuers or r["form"] not in HEALTH_FILING:continue
        filings[r["cik"]].append(r)
    for company in roster:
        cik=company["cik"]
        if cik in issuers:yield company,filings[cik],cache


def scan_issuer(task):
    cik,docs,cache,data=task
    vocab=cached_vocabulary(data)
    today=date.today()
    verified={};negative=set();ended=set();reviewed=[];stopped=False
    for f in docs:
        if (today-date.fromisoformat(f["filed"])).days>DATECUT:continue
        primary=cache/(f["accession"]+".json.gz")
        paths=[(primary,f["url"])]
        manifest=cache/(f["accession"]+".exhibits.json.gz")
        if manifest.is_file():
            for ex in json.loads(gzip.decompress(manifest.read_bytes())):
                url=ex.get("url","")
                if url.startswith(f"https://www.sec.gov/Archives/edgar/data/{cik}/"):
                    paths.append((cache/(f["accession"]+".exhibit."+hashlib.sha256(url.encode()).hexdigest()[:14]+".json.gz"),url))
        batch={};local_neg=set();local_ended=set();local_stop=False
        for path,url in paths:
            if not path.is_file():continue
            reviewed.append((f["filed"],url))
            blocks=json.loads(gzip.decompress(path.read_bytes()))
            found,neg,assets,st=classify(blocks,vocab,int(f["filed"][:4]))
            local_neg|=neg;local_ended|=assets;local_stop|=st
            for code,(rank,phase,quote,tokens) in found.items():
                if code not in batch or rank>batch[code][0]:batch[code]=(rank,phase,quote,tokens,url)
        negative|=local_neg;ended|=local_ended
        if local_stop:
            stopped=True
            break
        for code,(rank,phase,quote,tokens,url) in batch.items():
            if code in negative or code in verified or tokens&ended:continue
            ko,en,kind=vocab.meta[code]
            scope="segment" if phase in {"판매·공급 공시","공급·운영 공시"} else "project"
            named=set(NAMED.findall(quote))
            detail=ko+" · "+next(iter(named)) if len(named)==1 else ko
            verified[code]=dict(cik=cik,code=code,stage=phase,detail=detail,date=f["filed"],source=url,quote=quote,scope=scope)
    return cik,(list(verified.values()),reviewed,stopped)


@lru_cache(maxsize=1)
def cached_vocabulary(data):
    return Vocabulary(data)


def build(data,workers=3,tickers=None):
    data=Path(data)
    vocab=cached_vocabulary(data)
    roster=read(data/"universe.csv")
    roles=[];reviews=[];counts=Counter()
    if tickers:
        requested=set(tickers)
        active={(r["ticker"],r["cik"]) for r in roster}
        roster=[r for r in roster if r["ticker"] in requested]
        roles=[r for r in read(data/"healthcare_roles.csv") if r["ticker"] not in requested and (r["ticker"],r["cik"]) in active]
        reviews=[r for r in read(data/"healthcare_review.csv") if r["ticker"] not in requested and (r["ticker"],r["cik"]) in active]
    with sqlite3.connect((data/"filing_research.sqlite3").resolve().as_uri()+"?mode=ro",uri=True) as db:
        db.row_factory=sqlite3.Row
        eligible=list(documents(db,data,roster))
    tasks={r["cik"]:(r["cik"],docs,cache,data) for r,docs,cache in eligible}
    if workers>1:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            cache_results=dict(pool.map(scan_issuer,tasks.values(),chunksize=3))
    else:
        cache_results=dict(map(scan_issuer,tasks.values()))
    counts["documents"]=sum(len(result[1]) for result in cache_results.values())
    for item,docs,cache in eligible:
        cik=item["cik"];ticker=item["ticker"]
        confirmed,reviewed,stopped=cache_results[cik]
        roles.extend(dict(ticker=ticker,**r) for r in confirmed)
        if confirmed:
            state="verified";reason=f"자사 적응증·치료 방식·의료 제품 또는 서비스 {len(confirmed)}개를 공시에서 확인"
        elif reviewed:
            state="reviewed_unresolved";reason="사업 중단·매각 공시로 기존 역할 보류" if stopped else "확보한 공시에서 자사 제품과 세부 적응증·치료 방식·제공 서비스의 관계를 확정하기 어려움"
        else:
            state="source_unavailable";reason="최근 정기·수시공시 본문 미확보"
        observed=reviewed[0] if reviewed else (docs[0]["filed"],docs[0]["url"]) if docs else ("","https://www.sec.gov/edgar/browse/?CIK="+cik)
        reviews.append(dict(ticker=ticker,cik=cik,state=state,reason=reason,date=observed[0],source=observed[1]))
    _write_csv(data/"healthcare_roles.csv",ROLE_FIELDS,sorted(roles,key=lambda x:(x["ticker"],x["code"])))
    _write_csv(data/"healthcare_review.csv",REVIEW_FIELDS,sorted(reviews,key=lambda x:x["ticker"]))
    _write_csv(data/"healthcare_taxonomy.csv",TAX_FIELDS,list(vocab.taxonomy(data)))
    return dict(counts,issuers=len(cache_results),listings=len(reviews),roles=len(roles),codes=len({r["code"] for r in roles}),**Counter(r["state"] for r in reviews))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    parser.add_argument("--workers",type=int,default=3)
    parser.add_argument("--tickers",nargs="+",help="Update selected issuers in an existing complete export.")
    args=parser.parse_args()
    print(build(args.data,args.workers,args.tickers))
