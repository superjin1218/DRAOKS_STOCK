"""Filing-level evidence inventory; the original URL and reporting window travel with each fact."""
import csv
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import date
from functools import lru_cache
from pathlib import Path

PROCESS_VERSION=4
DATA=Path(__file__).resolve().parent/"data"
ANNUAL={"10-K","20-F","40-F"}
IPO_FORMS={"424B4","F-1","F-1/A","S-1","S-1/A"}
OTHER_BUSINESS_REPORTS={"20FR12B","20FR12B/A","20FR12G","8-K12B","N-CSR","N-2","N-2/A","424B3","S-4","F-4"}
MATERIAL={"1.01","1.02","1.03","1.05","2.01","2.02","2.03","2.04","2.05","2.06","4.01","4.02","5.01","5.02","7.01","8.01"}
_schema_lock=threading.Lock()
_ready=set()


@contextmanager
def open_store(data):
    path=Path(data)/"filing_research.sqlite3"
    db=sqlite3.connect(path,timeout=40)
    db.row_factory=sqlite3.Row
    try:
        with _schema_lock:
            if str(path.resolve()) not in _ready or not db.execute("SELECT 1 FROM sqlite_master WHERE name='filings'").fetchone():
                db.executescript("""
                    PRAGMA journal_mode=WAL;
                    CREATE TABLE IF NOT EXISTS issuers(cik TEXT PRIMARY KEY,ticker TEXT,name TEXT,sic TEXT,sic_name TEXT,checked TEXT);
                    CREATE TABLE IF NOT EXISTS filings(cik TEXT,accession TEXT PRIMARY KEY,form TEXT,filed TEXT,period TEXT,url TEXT,
                        items TEXT,description TEXT,priority INTEGER,active INTEGER,status TEXT,version INTEGER DEFAULT 0);
                    CREATE INDEX IF NOT EXISTS rf_filing_cik ON filings(cik,active,priority);
                    CREATE TABLE IF NOT EXISTS evidence(cik TEXT,accession TEXT,category TEXT,code TEXT,label TEXT,value TEXT,
                        quote TEXT,section TEXT,PRIMARY KEY(accession,category,code,quote));
                    CREATE INDEX IF NOT EXISTS rf_evidence_cik ON evidence(cik,category);
                    CREATE INDEX IF NOT EXISTS rf_evidence_market ON evidence(category,code,cik);
                    CREATE TABLE IF NOT EXISTS reviewed_exhibits(accession TEXT,url TEXT,description TEXT,status TEXT,version INTEGER,
                        PRIMARY KEY(accession,url));
                    CREATE TABLE IF NOT EXISTS exhibit_scan(accession TEXT PRIMARY KEY,checked INTEGER);
                    CREATE TABLE IF NOT EXISTS exhibit_evidence(cik TEXT,accession TEXT,category TEXT,code TEXT,label TEXT,value TEXT,
                        quote TEXT,section TEXT,source_url TEXT,PRIMARY KEY(source_url,category,code,quote));
                    CREATE INDEX IF NOT EXISTS rf_exhibit_cik ON exhibit_evidence(cik,category);
                    CREATE VIEW IF NOT EXISTS filing_evidence AS
                        SELECT e.*,f.url AS source_url FROM evidence e JOIN filings f USING(accession)
                        UNION ALL SELECT cik,accession,category,code,label,value,quote,section,source_url FROM exhibit_evidence;
                    """)
                _ready.add(str(path.resolve()))
        with db:
            yield db
    finally:
        db.close()


def register_filings(data,issuer,raw):
    cik=issuer["cik"]
    table=raw["filings"]["recent"]
    entries=[dict(zip(table,records)) for records in zip(*table.values())]
    annual=next((r for r in entries if r["form"] in ANNUAL),None)
    registration=None
    if not annual:
        registration=next((r for r in entries if r["form"] in IPO_FORMS),None)
        if not registration:registration=next((r for r in entries if r["form"] in OTHER_BUSINESS_REPORTS),None)
    if annual:
        floor=annual["filingDate"]
    else:
        floor=(date.today().replace(year=date.today().year-1)).isoformat()
    selected=[]
    for r in entries:
        if r["filingDate"]<floor:
            continue
        form=r["form"]
        normalized=form.removesuffix("/A")
        items=str(r.get("items") or "")
        if normalized in ANNUAL:
            if annual and form.endswith("/A") and (normalized!=annual["form"] or r["reportDate"]!=annual["reportDate"]):
                continue
            priority=0
        elif r is registration:
            priority=1
        elif normalized=="10-Q":
            priority=1
        elif normalized=="6-K":
            priority=2
        elif normalized=="8-K" and MATERIAL.intersection(re.findall(r"\d\.\d\d",items)):
            priority=3
        else:
            continue
        doc=r["primaryDocument"].split("/")[-1]
        acc=r["accessionNumber"]
        if not re.fullmatch(r"[A-Za-z0-9_%.+\-]+\.html?",doc,re.I) or not re.fullmatch(r"\d{10}-\d{2}-\d{6}",acc):
            continue
        url=f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-','')}/{doc}"
        selected.append((cik,acc,form,r["filingDate"],r["reportDate"],url,items,r.get("primaryDocDescription",""),priority))
    with open_store(data) as db:
        db.execute("INSERT OR REPLACE INTO issuers VALUES (?,?,?,?,?,?)",(cik,issuer["ticker"],issuer["name"],raw.get("sic",""),raw.get("sicDescription",""),date.today().isoformat()))
        db.execute("UPDATE filings SET active=0 WHERE cik=?",(cik,))
        db.executemany("""INSERT INTO filings(cik,accession,form,filed,period,url,items,description,priority,active,status,version)
            VALUES (?,?,?,?,?,?,?,?,?,1,'indexed',0) ON CONFLICT(accession) DO UPDATE SET active=1,priority=excluded.priority""",selected)


def priority_table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS filing_priority(cik TEXT PRIMARY KEY,requested REAL,processed REAL DEFAULT 0)""")


def prioritize(data,cik):
    """Persist an interactive request for the ordinary rate-limited SEC worker."""
    if not str(cik or "").isdigit():
        return
    cik=str(int(cik))
    with open_store(data) as db:
        priority_table(db)
        remaining=db.execute("""SELECT COUNT(*),SUM(status!='reviewed' OR version<?) FROM filings
            WHERE active=1 AND cik=?""",(PROCESS_VERSION,cik)).fetchone()
        if remaining[0] and not remaining[1]:
            return
        now=time.time()
        db.execute("""INSERT INTO filing_priority(cik,requested) VALUES (?,?) ON CONFLICT(cik)
            DO UPDATE SET requested=excluded.requested WHERE filing_priority.processed>=filing_priority.requested
            AND filing_priority.processed<?""",(cik,now,now-900))


KPI={
    "순이자마진":r"net interest margin", "부실채권 비율":r"nonperforming (?:loan|asset)s? (?:as a percentage|ratio)",
    "경상운영자금(FFO)":r"(?:adjusted )?funds from operations|AFFO per share",
    "가동률·점유율":r"occupancy rate|economic occupancy|capacity utilization|utilization rate",
    "용선수익(TCE)":r"time charter equivalent|TCE rate", "운송 단가":r"revenue per available seat mile|yield per passenger mile",
    "수주잔고":r"order backlog|contracted backlog|bookings backlog","매출유지율":r"net (?:dollar|revenue) retention|dollar.based net retention",
    "구독·반복매출":r"annual recurring revenue|average revenue per user", "출하·생산":r"gigawatts? (?:sold|produced|shipped)|bits shipped|wafer starts",
    "판매점 성과":r"comparable.store sales|same.store sales","사료·곡물 물량":r"bushels (?:sold|shipped|handled)|grain handling volume",
    "보험 합산비율":r"combined ratio","임상 단계":r"(?:initiated|completed|enrolled).{0,45}phase (?:1|2|3|I|II|III) (?:clinical|trial)",
    "세그먼트 이익":r"segment operating (?:income|profit)",
}
MEASUREMENT=re.compile(r"(?:[$€£]\s*\d|\d[\d,.]*\s*(?:%|percent|million|billion|thousand|basis points|gigawatts|bushels|days|vessels))",re.I)
OWN=re.compile(r"\b(?:we|our company|the company|our bank|our operations|our business)\b.{0,80}\b(?:manufactur\w*|produc\w*|sell\w*|develop\w*|design\w*|offer\w*|provid\w*|operat\w*|deliver\w*|supply|supplies|specializ\w*|distribut\w*|own\w*)\b|\bour (?:principal |primary |main |key )?(?:products?|services?|portfolio|fleet) (?:are|include|consist)",re.I)
_ACTOR=re.compile(r"\b(?:we|the company|our (?:bank|company|business))\s+(?:(?:currently|also|primarily|principally|directly|mainly|now|jointly|successfully|exclusively)\s+){0,2}(?:(?:are|is) (?:a |an |one of the |among the )[\w -]{0,60}?(?:providers?|manufacturers?|operators?|distributors?|developers?|suppliers?|companies|company|retailers?|banks?|contract research organization)|(?:manufacture|design|develop|produce|supply|supplies|sell|offer|provide|operate|own and operate|specialize|deliver|distribute|market)\w*\b)|\b(?:our|the company[’']s) (?:principal |primary |key |main )?(?:products?|services?|portfolio|fleet|business) (?:are|is|includes?|consists?|provides?|offers?)\b",re.I)
_ROLE_END=re.compile(r"\b(?:used (?:to|in|by|for)|for use (?:in|by|with)|to (?:enable|allow|support|customers?|our customers|enterprise customers|retail and|a diversified|slaughterhouses?)|through (?:a variety|third.party|distributors)|for (?:smartphones?|personal computers?|the production of)|on mobile devices|that connects?|applied to|industries (?:such as|including)|sold at|operated by|we purchase|procured from|supplied by|from suppliers|which we sell to|depending on|purchased from)\b",re.I)
_VETO=re.compile(r"\b(?:depend on|rely (?:upon|on)|risk factors?|our competitors?|our vendors?|accounting policies|executive officers|company.owned life insurance|employee benefits|compensation|litigation|alleging|patent infringement|we may |we expect|we intend|we plan|could adversely|subject to seasonal|pursuant to|related party|interest expense|share.based|income tax|social insurance|recognized as revenue|recognized over time|right to payment|derivative instruments?|credit agreement)\b",re.I)


def offering(sentence):
    if (_VETO.search(sentence) or re.search(r"\b(?:social security insurance|for (?:the benefit of )?(?:our|its) employees|pension insurance|unemployment insurance|employee compensation|employee welfare|crimes enforcement|regulatory environment|governmental agencies|laws and regulations|subject to regulation|comply with|(?:are|is) dependent on|company policy|suppliers? of our|supply disruption)\b",sentence,re.I)):
        return ""
    actor=_ACTOR.search(sentence)
    if not actor or actor.start()>100:
        return ""
    text=_ROLE_END.split(sentence[actor.start():],maxsplit=1)[0]
    return re.split(r"\b(?:are embedded in|is embedded in|incorporated into|via our website|target markets include)\b",text,maxsplit=1,flags=re.I)[0]


HOTEL_NON_OPERATING=re.compile(r"last[- ]resort|(?:hotel|resort)[’']s (?:room service|restaurants?|spa|cafeteria|banquet)|hotel and transportation business of Holland America Princess Alaska Tours",re.I)


@lru_cache(maxsize=8000)
def confirms_product(code,sentence):
    if code=="CONS.HOSP.HOTEL" and HOTEL_NON_OPERATING.search(sentence):
        return False
    text=offering(sentence)
    if not text:
        return False
    pattern=next((p for c,_,p in rules() if c==code),None)
    p=pattern.search(text) if pattern else None
    if not p or p.start()>230:
        return False
    if code.startswith("CONS.RETAIL.") and not re.search(r"operat\w*|retailer|retail chain",text[:p.start()+35],re.I):
        return False
    if code.startswith("SEMI.FAB.") and re.search(r"modules?|controllers?|assembly|used for|services for",text,re.I) and not re.search(r"manufactur\w* (?:and (?:sell|market) )?(?:advanced )?(?:DRAM|NAND|high.bandwidth memory)",text,re.I):
        return False
    if code in {"TECH.DEV.PHONE","TECH.DEV.PC","TECH.DEV.TAB","TECH.DEV.WEAR"}:
        if (re.search(r"\b(?:sensors?|components?|protocols?|cases?|gaming|software|platforms?|packaging|applications?|displays?|drivers?|chips?|accessor(?:y|ies)|integrated circuits?|peripherals?|information|communications? networks?|screens?)\b",text[:p.end()+35],re.I)
              or re.search(r"\b(?:for|with|in|via|which|using|embedded|compatible|connects?)\b",text[:p.start()],re.I)
              or not re.search(r"manufactur|sell|market|design|produc|portfolio|distribut",text[:p.start()],re.I)):
            return False
    if code=="REAL.REIT.DC.COLO" and not re.search(r"carrier.neutral",text,re.I):
        return False
    if code.startswith("REAL.REIT.") and not re.search(r"real estate investment trust|\bREIT\b|propert(?:ies|y)|real estate portfolio|landlord",text,re.I):
        return False
    return True
RISK=re.compile(r"could (?:adversely|materially|negatively)|may (?:adversely|materially|negatively)|we depend on|we rely (?:primarily |heavily )?on|revenue is concentrated",re.I)
ACCOUNTING=re.compile(r"recognized? (?:an? )?impairment|recorded (?:an? )?(?:impairment|valuation allowance|write.down)|remaining performance obligations|change in accounting estimate|revenue is recognized (?:over time|when|at a point)|useful lives of",re.I)
RETURN=re.compile(r"(?:board|directors).{0,100}(?:declared|authorized|approved).{0,75}(?:dividend|repurchase)|we (?:paid|repurchased).{0,65}(?:dividends|shares of our common)|(?:do not|have never) (?:currently )?(?:intend to (?:pay|declare)|declared or paid).{0,65}dividend",re.I)
FILINGS_SECTIONS=[
    (r"^item\s+1a[.\s].{0,15}risk factors","Item 1A · Risk Factors"),
    (r"^item\s+1[.\s].{0,15}business","Item 1 · Business"),
    (r"^item\s+7[.\s].{0,35}management","Item 7 · MD&A"),
    (r"^item\s+8[.\s].{0,30}financial","Item 8 · Financial Statements"),
    (r"^item\s+4[.\s].{0,40}information on the company","Item 4 · Information on the Company"),
    (r"^item\s+3[.\s].{0,35}key information","Item 3 · Key Information"),
    (r"^item\s+5[.\s].{0,35}operating","Item 5 · Operating and Financial Review"),
    (r"^item\s+(\d\.\d\d)\b","Material filing"),
]


@lru_cache(maxsize=1)
def rules():
    path=DATA/"market_rules.csv"
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig",newline="") as f:
        return [(r["code"],r["label"],re.compile(r["pattern"],re.I)) for r in csv.DictReader(f)]


def inspect_filing(data,record,blocks):
    form=record["form"].removesuffix("/A")
    exhibit=record.get("exhibit_url","")
    source=exhibit or record.get("url","")
    if record.get("filed") and source:
        from tools.filing_exhibits import eligible
        primary=not exhibit and form in {"10-K","10-Q","20-F","40-F"}
        financial=bool(exhibit and form in {"8-K","6-K","40-F"} and eligible(record,blocks))
        if primary or financial:
            from shareholder_eps import reviewed
            reviewed(record["cik"],data,blocks,record["filed"],source,form)
    annual=form in ANNUAL
    describes_business=annual or form in {"S-1","F-1","424B4"}
    found={}
    descriptions=[]
    section="보고서 본문"
    for block in blocks:
        if len(block)<220:
            section=next((label for pat,label in FILINGS_SECTIONS if re.search(pat,block,re.I)),section)
        if not 28<=len(block)<=10000:
            continue
        for s in re.split(r"(?<=[.!?])\s+(?=[A-Z])",block):
            if not 36<=len(s)<=1150 or re.search(r"forward.looking statements|actual results may differ",s,re.I):
                continue
            def add(cat,code,label,value):
                key=(cat,code)
                if key not in found:
                    found[key]=(record["cik"],record["accession"],cat,code,label,value,s[:900],section)
            if describes_business and len(s)<=720 and not re.search(r"forward.looking|not a guarantee|our ability to|risks and uncertainties|we believe that|we may |we expect|we intend|as used in|for purposes of|consolidated financial statements|additional information|qualified electing|securities act|human capital|code of ethics",s,re.I):
                intro=re.search(r"\b(we (?:are (?:a|an|one of)|serve|sell|manufacture|develop|design|provide|operate|specialize)|our (?:business|products?|services?|fleet|platform|portfolio) (?:includes?|consists?|provides?|is)|is (?:a|an) (?:leading |global |clinical.stage |commercial.stage |regional |independent |specialty )?(?:provider|manufacturer|developer|bank|operator|supplier|biopharmaceutical|biotechnology|pharmaceutical)|our (?:lead|principal) product candidate)\b",s,re.I)
                if intro and len(s.split())>=9:
                    score=(4 if section.startswith(("Item 1 ·","Item 4 ·")) else 0)+(3 if intro.start()<50 else 0)+(1 if len(s)>75 else 0)
                    descriptions.append((score,len(descriptions),s[:700],section))
            if describes_business and (offer:=offering(s)):
                for code,label,pattern in rules():
                    if pattern.search(offer) and confirms_product(code,s):
                        add("business",code,label,"발행사가 설명한 제품·서비스")
            if MEASUREMENT.search(s):
                for label,pat in KPI.items():
                    if re.search(pat,s,re.I):
                        add("kpi",label,label,"공시 수치와 측정 단위는 아래 원문 기준")
            if annual and RISK.search(s) and len(s)>70:
                topic=next((label for word,label in (("supplier","공급망"),("customer","고객 의존도"),("credit","신용위험"),
                    ("rate","금리·요율"),("regulat","규제"),("demand","수요 변동"),("cyber","정보보안"),("exchange","환율")) if word in s.lower()),"사업 위험")
                add("risk",topic,topic,"발행사가 밝힌 위험요인")
            if ACCOUNTING.search(s):
                add("accounting","accounting","회계정책·추정","주석·재무 설명 발췌")
            if RETURN.search(s):
                label="자사주" if re.search(r"repurchas",s,re.I) else "배당"
                add("shareholder_return",label,label,"공개된 주주환원 정책·집행")
            if form in {"8-K","6-K"} and re.search(r"\b(?:entered into|completed the acquisition|announced (?:its|the) (?:results|acquisition)|appointed|declared a (?:cash |quarterly )?dividend)\b",s,re.I):
                add("event","event","수시공시 사항","주요 공시 본문 발췌")
    for score,idx,s,ctx in sorted(descriptions,key=lambda row:(-row[0],row[1])):
        if sum(k[0]=="business_description" for k in found)>=8:
            break
        if any(r[6]==s for key,r in found.items() if key[0]=="business_description"):
            continue
        key=("business_description",str(idx))
        found[key]=(record["cik"],record["accession"],*key,"공시 사업 설명","회사 본문에서 추출",s,ctx)
    with open_store(data) as db:
        source=record.get("exhibit_url","")
        if source:
            db.execute("DELETE FROM exhibit_evidence WHERE source_url=?",(source,))
            db.executemany("INSERT OR IGNORE INTO exhibit_evidence VALUES (?,?,?,?,?,?,?,?,?)",[(*v,source) for v in found.values()])
            db.execute("INSERT OR REPLACE INTO reviewed_exhibits VALUES (?,?,?,?,?)",(record["accession"],source,
                       record.get("exhibit_label",""),"reviewed",PROCESS_VERSION))
        else:
            db.execute("DELETE FROM evidence WHERE accession=?",(record["accession"],))
            db.executemany("INSERT OR IGNORE INTO evidence VALUES (?,?,?,?,?,?,?,?)",found.values())
            db.execute("UPDATE filings SET status='reviewed',version=? WHERE accession=?",(PROCESS_VERSION,record["accession"]))
