"""Map explicitly reported revenue-line labels to product markets and preserve their weights."""
import csv
import math
import re
from collections import defaultdict
from functools import lru_cache

from filing_research import DATA,open_store


def _norm(value):
    return re.sub(r"[^\w]","",value).casefold()


@lru_cache(maxsize=1)
def rules():
    terms={}
    aliases=defaultdict(list)
    with (DATA/"disclosed_segments.csv").open(encoding="utf-8-sig",newline="") as stream:
        for r in csv.DictReader(stream):
            code=r["code"]
            terms[code]=dict(code=code,parent=r["parent"],name_ko=r["label"],name_en=r["en"],
                definition=r["label"]+" 제품·서비스에서 발생한 매출",
                inclusion="연결 매출과 대조된 공시의 해당 제품 또는 서비스 매출 항목",
                exclusion=r["exclusion"],examples=r["members"].replace("|"," · "),basis="발행사 SEC 제품·서비스별 매출 공시")
            for alias in r["members"].split("|"):
                if alias:
                    aliases[_norm(alias)].append((code,r["issuers"]))
    terms["FIN.SPAC"].update(definition="합병 전 공개 보통주 환매 부담을 보고한 기업인수목적회사",
         inclusion="SEC SIC 6770과 재무상태표의 환매 대상 보통주·기말 장부액을 확인",examples="환매 대상 보통주 및 공시 주당 환매가",
         basis="SEC 발행사 등록자료와 주석·재무상태표, 이후 사업결합 취득 공시 대조")
    return terms,aliases


def mapped(cik,raw):
    if not cik or not raw:
        return []
    groups=defaultdict(list)
    for r in raw:
        if not r.get("period") or not re.match(r"https://www\.sec\.gov/Archives/edgar/data/"+re.escape(str(cik))+r"/\d{18}/",r.get("source","")):
            return []
        try:
            weight=float(r["pct"])
        except (ValueError,KeyError,TypeError):
            return []
        if not math.isfinite(weight) or not 0<=weight<=100:
            return []
        groups[r["period"],r["source"]].append((r["name"],weight))
    result=[]
    for (period,url),values in groups.items():
        if abs(sum(p for _,p in values)-100)>.61:
            continue
        totals=defaultdict(list)
        for name,weight in values:
            if weight<=0:
                continue
            codes=[code for code,issuer in rules()[1].get(_norm(name),()) if not issuer or issuer==str(cik)]
            if codes:
                totals[max(codes,key=lambda c:c.count("."))].append((name,weight))
        for code,parts in totals.items():
            dates=re.findall(r"\d{4}-\d{2}-\d{2}",period)
            if len(dates)<2:
                continue
            result.append(dict(cik=cik,code=code,period=period,date=dates[-1],weight=sum(p for _,p in parts),url=url,
                         quote=" · ".join(f"{n} {p:.2f}%" for n,p in parts)))
    return result


def update(data,roster):
    records=[]
    for cik in roster:
        file=data/cik/"segments.csv"
        if not file.is_file():
            continue
        with file.open(encoding="utf-8-sig",newline="") as stream:
            records.extend(mapped(cik,list(csv.DictReader(stream))))
    with open_store(data) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS disclosed_segments(cik TEXT,code TEXT,period TEXT,date TEXT,
            weight REAL,url TEXT,quote TEXT,PRIMARY KEY(cik,code,period))""")
        db.execute("DELETE FROM disclosed_segments")
        db.executemany("INSERT INTO disclosed_segments VALUES (:cik,:code,:period,:date,:weight,:url,:quote)",records)
    return records
