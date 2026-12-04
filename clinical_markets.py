"""Condition and reported phase from an issuer's own therapeutic-program disclosures."""
import csv
import gzip
import json
import re
from functools import lru_cache

from filing_research import DATA, open_store

VERSION=2
PHASE=re.compile(r"\bphase[ -]+(III|II|IV|I|[1-4])([ab]?)(?:\s*[/–-]\s*(?:phase\s*)?(III|II|IV|I|[1-4])([ab]?))?\b",re.I)
OWNER=re.compile(r"\b(?:our (?:[\w-]+[ ,]+){0,6}(?:candidate|clinical (?:trial|study)|phase [1-4i]|development program|[\w-]+ program)|we (?:are |have |previously |recently |also |successfully |currently )*(?:conduct|complet|enroll|develop|evaluat|initiat|advanc|announc|report|begin|began|dosed|randomiz|launch|sponsor))",re.I)
SETTING=re.compile(r"\b(?:in|for|treat(?:ing)?|target(?:ing)?|therapy for|treatment of|diagnosed with|patients? (?:with|who have)|subjects? with)\b",re.I)
STOP=re.compile(r"\b(?:terminated|terminate|withdrawn|discontinued|suspended|clinical hold|halted|paused|wind[- ]down|winding down|abandon(?:ed)?|no longer (?:develop|pursu)|did not meet|failed to (?:meet|demonstrate))\b",re.I)
PROSPECT=re.compile(r"\b(?:plan(?:s|ned|ning)? to|aim(?:s)? to|design(?:ing)? (?:a|our)|study design|expect(?:s|ed)? to|intend(?:s|ed)? to|hope to|could|would|may|might|if successful|potential future|patent|proposed (?:phase|study|trial)|preparing to|readiness for|ability to|on behalf of|our client|our customer|other companies|our competitors?|was our|sale of our|sold our|agreement (?:with|to)|biopsy rates|imaging agent|radiodiagnostic|diagnostic imaging)\b",re.I)
TREAT=re.compile(r"\b(?:candidate|therapeutic|therapy|clinical (?:trial|study)|phase[ -]+[1-4i]|treatment|treating)\b",re.I)
NUM={"I":"1","II":"2","III":"3","IV":"4"}


@lru_cache(maxsize=1)
def lexicon():
    with (DATA/"therapeutic_indications.csv").open(encoding="utf-8-sig",newline="") as stream:
        rows=list(csv.DictReader(stream))
    terms={}
    patterns=[]
    for row in rows:
        code="HEALTH.DRUG."+row["code"]
        terms[code]=dict(code=code,parent=code.rsplit(".",1)[0],name_ko=row["name_ko"]+" 치료제",name_en=row["name_en"]+" therapeutics",
            definition=row["name_ko"]+" 환자 대상 의약품 개발 또는 판매",
            inclusion="발행사 자신의 후보물질·의약품과 적응증을 같은 공시 문장에서 확인",
            exclusion="외주 임상시험, 진단·기기, 시장 규모·경쟁사만을 설명하는 문장",
            examples=row["name_en"],basis="발행사 SEC 정기보고서의 프로그램 설명과 공시 시점 연구 단계")
        for alias in row["aliases"].split("|"):
            # Uppercase-only acronyms such as ALS cannot match ordinary words.
            literal=re.escape(alias)
            if not alias.isupper():
                literal="(?i:"+literal+")"
            patterns.append((alias,code,literal))
    named={f"n{i}":(code,literal) for i,(_,code,literal) in enumerate(sorted(patterns,key=lambda x:-len(x[0])))}
    regex=re.compile(r"(?<!\w)(?:"+"|".join(f"(?P<{k}>{v[1]})" for k,v in named.items())+r")(?!\w)")
    return terms,named,regex


def _phase(match):
    def number(value,suffix):
        return NUM.get(value.upper(),value)+suffix.lower()
    first=number(match[1],match[2])
    return "Phase "+(first+"/"+number(match[3],match[4]) if match[3] else first)


def extract(blocks,reported_year=None):
    _,names,disease=lexicon()
    found={}
    negatives=set()
    for block in blocks:
        if len(block)>18000 or not (TREAT.search(block) and disease.search(block.replace("’","'"))):
            continue
        # Abbreviations in program names and "U.S. Phase 3" are not sentence ends.
        for original in re.split(r"(?<!U\.S\.)(?<!e\.g\.)(?<!i\.e\.)(?<=[.!?])\s*(?=[A-Z][a-z])|[;•]",block):
            original=original.strip()
            if not 35<=len(original)<=750:
                continue
            s=original.replace("’","'").replace("‑","-").replace("–","-")
            hits=list(disease.finditer(s))
            if not hits or not OWNER.search(s):
                continue
            if STOP.search(s):
                negatives.update(names[m.lastgroup][0] for m in hits)
                continue
            years=[int(y) for y in re.findall(r"(?<![\w-])((?:19|20)\d{2})(?![\w-])",s)]
            if reported_year and years and max(years)<reported_year-1:
                continue
            phases={_phase(m) for m in PHASE.finditer(s)}
            if PROSPECT.search(s) or not TREAT.search(s) or len(phases)>1:
                continue
            for m in hits:
                lead=s[max(0,m.start()-115):m.start()]
                if not SETTING.search(lead) or re.search(r"\b(?:risk of|prevalence of|market for|unlike|similar to|model of|models of|compet(?:e|es|ing) with)\b",lead,re.I):
                    continue
                # A paragraph covering different indications or medicines cannot
                # assign its single phase indiscriminately to each disease.
                code=names[m.lastgroup][0]
                one_condition=len({names[h.lastgroup][0] for h in hits})==1
                same_program=not re.search(r"\band (?:our |the )?other (?:candidates|programs|indications)\b",s,re.I)
                stage=next(iter(phases)) if len(phases)==1 and one_condition and same_program else ""
                if not stage and not re.search(r"\b(?:treat(?:ing|ment)?|candidate)\b",s,re.I):
                    continue
                old=found.get(code)
                if old is None or (not old[0] and stage):
                    found[code]=(stage,original)
    return {code:v for code,v in found.items() if code not in negatives},negatives


def ensure(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS clinical_scan(accession TEXT PRIMARY KEY,version INTEGER);
        CREATE TABLE IF NOT EXISTS clinical_programs(accession TEXT,code TEXT,stage TEXT,quote TEXT,
            PRIMARY KEY(accession,code));
    """)


def update(data):
    with open_store(data) as db:
        ensure(db)
        pending=list(db.execute("""SELECT f.accession,f.filed FROM filings f JOIN issuers i USING(cik)
            LEFT JOIN clinical_scan s USING(accession) WHERE f.active=1 AND f.priority IN (0,1)
            AND f.status='reviewed' AND i.sic IN ('2833','2834','2835','2836','8731')
            AND COALESCE(s.version,0)<?""",(VERSION,)))
    programs=[]
    scanned=[]
    for acc,filed in pending:
        path=data.parent/".cache"/"filing-research"/"texts"/(acc+".json.gz")
        if not path.is_file():
            continue
        block=json.loads(gzip.decompress(path.read_bytes()))
        found,ended=extract(block,int(filed[:4]))
        programs.extend((acc,code,stage,quote) for code,(stage,quote) in found.items())
        programs.extend((acc,code,"ended","") for code in ended)
        scanned.append((acc,VERSION))
    with open_store(data) as db:
        db.executemany("DELETE FROM clinical_programs WHERE accession=?",[(acc,) for acc,_ in scanned])
        db.executemany("INSERT INTO clinical_programs VALUES (?,?,?,?)",programs)
        db.executemany("INSERT OR REPLACE INTO clinical_scan VALUES (?,?)",scanned)


def rows(db,cik=None):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='clinical_programs'").fetchone():
        return []
    query="""SELECT f.cik,p.code,p.stage,p.quote,f.url,f.filed,f.period,f.form FROM clinical_programs p
         JOIN filings f USING(accession) WHERE f.active=1"""
    seen=set()
    values=[]
    for row in db.execute(query+(" AND f.cik=?" if cik else "")+" ORDER BY f.filed DESC, f.accession DESC",(cik,) if cik else ()):
        key=row["cik"],row["code"]
        if key not in seen and row["stage"]!="ended":
            values.append(dict(row))
        seen.add(key)
    return values
