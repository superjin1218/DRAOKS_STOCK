"""Verify REIT property types in the issuer's own dated statement of portfolio ownership."""
import argparse
import csv
import gzip
import json
import re
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from filing_research import open_store
from market_data import _csv, _write_csv
from tools.collect_product_passages import SENTENCE
from tools.review_listed_businesses import FIELDS

OWNER=re.compile(r"\b(?:we (?:own(?:ed)?|wholly own(?:ed)?|operate(?:d)? and own(?:ed)?)|(?:our|the company.s|the partnership.s) (?:real estate |property |operating |investment )?portfolio (?:is comprised of|was comprised of|consist(?:s|ed)? of|includes?|included|compris(?:es|ed))|the (?:company|partnership) (?:owns?|owned))\b",re.I)
VETO=re.compile(r"\b(?:could|would|may|might|if|do not|does not|did not|security interest|mortgage|collateral|guarantee|foreclosure|development pipeline|we sold|we acquired in 20\d\d and sold|sold or disposed|formerly|no longer|prior to|previously|business combination|discontinued)\b",re.I)
END=re.compile(r"\b(?:sold to|leased from|including our competitors|operated by tenants who|nearby|surrounding|proximity to|converted to|to develop|borrower|tenant owns)\b",re.I)


def classify(blocks, rules, year):
    found={}
    for block in blocks:
        if not 30<len(block)<18000 or not OWNER.search(block):
            continue
        for sentence in SENTENCE.split(block):
            sentence=sentence.strip()
            own=OWNER.search(sentence)
            if not own or own.start()>175 or len(sentence)>930 or VETO.search(sentence) or re.search(r"\b(?:equity|debt) investments? in (?:entities|companies|funds)\b",sentence,re.I):
                continue
            years=[int(v) for v in re.findall(r"\b20\d{2}\b",sentence)]
            if years and max(years)<year-1:
                continue
            object_text=END.split(sentence[own.end():],maxsplit=1)[0][:290]
            for code,term,pattern in rules:
                hit=pattern.search(object_text)
                if not hit or re.search(r"\b(?:and sold|sold|privately operated|to invest|expects? to|does not include|to construct|consumers of|across from|not own|does not own)\b",object_text[:hit.end()],re.I):
                    continue
                rank=(bool(years),bool(re.search(r"\b\d+\b",object_text[:hit.end()])), -hit.start(),-len(sentence))
                if code not in found or rank>found[code][0]:
                    found[code]=(rank,term,sentence)
    return found


def build(data):
    with (data/"reit_property_rules.tsv").open(encoding="utf-8-sig",newline="") as f:
        spec=list(csv.DictReader(f,delimiter="\t"))
    taxonomy={r["code"] for name in ("taxonomy.csv","product_taxonomy.csv","operating_taxonomy.csv") for r in _csv(data/name)}
    rules=[(r["code"],r["name_ko"],re.compile(r"\b(?:"+r["property"]+r")\b",re.I)) for r in spec]
    extra=[dict(code=r["code"],parent=r["code"].rsplit(".",1)[0],name_ko=r["name_ko"],name_en=r["name_en"],
                definition=r["name_ko"],inclusion="해당 시설이 발행사 소유 부동산 포트폴리오에 포함된다는 사업보고서 서술",
                exclusion="입주자 사업·담보대출·향후 개발 계획",examples=r["name_ko"],basis="SEC 사업보고서 부동산 소유 현황") for r in spec if r["code"] not in taxonomy]
    if extra:
        _write_csv(data/"reit_taxonomy.csv",list(extra[0]),extra)
    companies={r["cik"]:r for r in reversed(_csv(data/"universe.csv")) if r["cik"]}
    with open_store(data) as db:
        # SIC scopes the reader. Only a matching ownership passage can assign a role.
        docs=[dict(r) for r in db.execute("""SELECT f.* FROM filings f JOIN issuers i USING(cik)
              WHERE active=1 AND sic='6798' AND form IN ('10-K','20-F') ORDER BY filed DESC""")]
    rows=[]
    seen=set()
    for doc in docs:
        cik=doc["cik"]
        if cik in seen or cik not in companies:
            continue
        seen.add(cik)
        source=data.parent/".cache"/"filing-research"/"texts"/(doc["accession"]+".json.gz")
        if not source.is_file():
            continue
        raw=json.loads(gzip.decompress(source.read_bytes()))
        blocks=raw["blocks"] if isinstance(raw,dict) else raw
        for code,(_,term,quote) in classify(blocks,rules,int(doc["filed"][:4])).items():
            rows.append(dict(ticker=companies[cik]["ticker"],cik=cik,code=code,stage="부동산 보유·임대",
                             detail=term,date=doc["filed"],source=doc["url"],quote=quote,scope="segment"))
    _write_csv(data/"reit_roles.csv",FIELDS,sorted(rows,key=lambda r:(r["ticker"],r["code"])))
    print(len(rows),"property interests across",len({r["cik"] for r in rows}),"reporting issuers",flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    build(parser.parse_args().data)
