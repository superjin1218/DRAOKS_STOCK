"""Identify the issuer's own revenue-generating activity in dated filing passages."""
import csv
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from filing_research import HOTEL_NON_OPERATING, offering

RULES = Path(__file__).resolve().parent / "data" / "operating_markets.tsv"
BRANCHES = {
    "FIN.BANK.LEND": ("은행 대출 상품", "Bank lending products"),
    "IND.BUILD": ("건설·엔지니어링", "Construction and engineering"),
    "IND.WASTE": ("폐기물 처리", "Waste management"),
    "IND.HR": ("인력·고용 서비스", "Employment services"),
    "IND.PROF": ("전문 자문", "Professional advisory services"),
    "CONS.EDU": ("교육 서비스", "Education services"),
    "MEDIA.AUDIO": ("오디오 방송", "Audio broadcasting"),
}
ACTIONS = {
    "lend": ("대출 취급", r"originate|lend|provide|mak(?:e|es)|offer|extend"),
    "issue": ("카드 발급", r"issu(?:e|es|ing|er)"),
    "service": ("서비스 제공", r"provid|perform|offer|deliver|specializ|business (?:is|includes)|services (?:include|consist)|provider"),
    "manage": ("투자 운용", r"manag|advis(?:e|es|or)"),
    "invest": ("직접 대출·투자", r"invest|originat|provid|lend"),
    "insure": ("보험 인수", r"underwrit|insurer|insurance carrier"),
    "fleet": ("선박 보유·운항", r"operat|own|fleet (?:includes|consists|comprises)"),
    "lessor": ("임대 제공", r"lessor|leas(?:e out|es out)|leasing company|lease (?:our|engines to|aircraft to)"),
    "make": ("설계·제조·생산", r"manufactur(?:e|es|er|ers|ing)\b|design(?:s|er|ers)?\b|produc(?:e|es|er|ers)\b|fabricat(?:e|es|or|ors)\b|process(?:es)?\b|brew(?:s|er|ery)?\b"),
    "build": ("주택 건설", r"build|construct|homebuilder"),
    "publish": ("개발·퍼블리싱", r"develop|publish"),
    "distribute": ("제품 유통", r"distribut|wholesal"),
    "operate": ("시설 운영", r"operat|restaurant chain"),
    "franchise": ("가맹사업 운영", r"franchis(?:or|e\b|es\b|ing)"),
    "extract": ("탐사·생산", r"explor(?:e|es)\b|produc(?:e|es|er)\b|extract(?:s)?\b|exploration and production company"),
    "landlord": ("부동산 보유·임대", r"own|lessor|landlord|real estate investment trust"),
}
SUBJECT = re.compile(r"\b(?:we|our company|our bank|the company|the bank|our (?:business|fleet|services?|products?))\b",re.I)
IDENTITY = re.compile(r"\b(?:we (?:are|operate as)|the (?:company|bank) is|our (?:company|business) is)\b",re.I)
NEGATIVE = re.compile(r"\b(?:customer[s’']* (?:are|operate|provide)|our (?:clients|suppliers|competitors)|could|may|might|expects? to|intends? to|plans? to|will (?:provide|operate)|formerly|previously|no longer|discontinued|divested|we do not|we have not|our ability to|prior to|cost of|purchased from|we buy|acquir(?:e|ed) an interest|employee benefits|for (?:our|its) employees)\b",re.I)
OBJECT_END = re.compile(r"\b(?:used (?:in|for|to|across)|customers? (?:who|that|include)|(?:for|to) (?:operators|providers|manufacturers|producers|owners|distributors|suppliers|the production) of|our customers|borrowers? (?:who|that)|purchas(?:e|es|ing) from|for use (?:in|by)|inputs? include|investments? in|exposure to|except for|in order to|in order for|while it|prior to|until 20\d\d|consumer demand for)\b",re.I)
EXIT = re.compile(r"\b(?:we|(?:the|our) company) (?:have |has )?(?:sold|divested|discontinued|ceased operating|completed the (?:divestiture|sale) of) (?:all of |substantially all of )?(?:our |its |the )?",re.I)
EXIT_END = re.compile(r"\b(?:business|segment|division|operations)\b",re.I)


@lru_cache(maxsize=1)
def rules():
    with RULES.open(encoding="utf-8",newline="") as stream:
        return list(csv.DictReader(stream,delimiter="\t"))


@lru_cache(maxsize=1)
def patterns():
    groups=defaultdict(dict)
    for r in rules():
        groups[r["action"]][r["code"]]=re.compile(r"\b(?:"+r["product"].strip()+r")\b",re.I)
    return [(k,re.compile(r"\b(?:"+ACTIONS[k][1]+r")",re.I),v) for k,v in groups.items()]


def taxonomy(existing):
    out=[]
    for code,(ko,en) in BRANCHES.items():
        if code not in existing:
            out.append(dict(code=code,parent=code.rsplit(".",1)[0],name_ko=ko,name_en=en,
                definition=ko+"를 제공하는 사업",inclusion="아래 제품·서비스의 직접 제공",exclusion="해당 서비스 구매",
                examples=ko,basis="발행사 사업 공시"))
    for r in rules():
        if r["code"] in existing:continue
        role=ACTIONS[r["action"]][0]
        out.append(dict(code=r["code"],parent=r["code"].rsplit(".",1)[0],name_ko=r["name_ko"],name_en=r["name_en"],
            definition=r["name_ko"]+" 사업",inclusion="발행사의 "+role+" 및 대상 제품·서비스를 같은 공시 문장에서 확인",
            exclusion="원료 구매·고객 사업·향후 계획·종료된 사업",examples=r["name_ko"],basis="발행사 SEC 사업·경영 공시"))
    return out


def match(sentence):
    subject=SUBJECT.search(sentence)
    if not subject or subject.start()>110 or len(sentence)>1150 or NEGATIVE.search(sentence):return {}
    text=sentence[subject.start():]
    offer=offering(text)
    if not offer:
        # Financial origination, ship fleets and franchisors use a different operating verb.
        actor=re.match(r"(?:we|the (?:company|bank)|our (?:company|bank|fleet)) (?:also |primarily |currently )?(?:are (?:a|an) |is (?:a|an) |originate|make |underwrit|invest |lease |franchis|build |manage |publish |consists of|comprises)",text,re.I)
        if not actor:return {}
        offer=text
    offer=OBJECT_END.split(offer,maxsplit=1)[0]
    result={}
    for action,verb,products in patterns():
        agent=verb.search(offer)
        if not agent or agent.start()>145:continue
        for code,pattern in products.items():
            hit=pattern.search(offer)
            if hit is None or hit.start()>agent.end()+170:continue
            if hit.end()<agent.start() and not IDENTITY.match(offer):continue
            if re.search(r"\b(?:for|to|from|within|at|in|using|supplying|supporting|holding|including loans to)\b",offer[agent.end():hit.start()],re.I):
                continue
            if action=="operate" and re.match(r"\s+(?:industry|sector|market)\b",offer[hit.end():],re.I):continue
            if code=="CONS.HOSP.HOTEL" and (re.search(r"casino|management software",offer,re.I) or HOTEL_NON_OPERATING.search(offer)):continue
            if action=="franchise" and re.search(r"\bfranchisee",offer,re.I):continue
            result[code]=action
    return result


def exits(sentence):
    match=EXIT.search(sentence)
    if not match:return set()
    subject=sentence[match.end():match.end()+200]
    end=EXIT_END.search(subject)
    if not end:return set()
    unit=subject[:end.end()]
    if re.search(r"\$|\d+%|\b(?:interest|stake|portion|part of|some of|certain|facility|individual|one of|portfolio|through|to third|generated by|from|held for|including|relating to|nationwide|regional|selected)\b",unit,re.I):return set()
    return {code for action,_,group in patterns() for code,p in group.items()
            if p.search(unit) and (action!="franchise" or "franchis" in unit.lower())}
