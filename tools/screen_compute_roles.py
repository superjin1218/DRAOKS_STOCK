"""Screen active issuers' latest available SEC reports for explicit external HPC offerings."""
import csv
import argparse
import gzip
import json
import re
import sys
from datetime import date,timedelta
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from filing_research import open_store
from industry_roles import HPC
from market_data import _write_csv

FIELDS="ticker cik code stage detail date source quote scope".split()
OFFER=r"(?:we (?:currently )?(?:provide|offer|operate|sell)|(?:the|our) (?:company|subsidiary) (?:provides|offers|operates))\s+"
PRODUCTS={
    "GPU":(r"(?:our |a |an |commercial |dedicated |enterprise |on.demand )*(?:GPU.as.a.service|GPU cloud (?:services?|platform)|GPU rental services?|GPU cluster rental)", "GPU 클라우드 서비스 제공"),
    "COLO":(r"(?:our |a |an |dedicated |purpose.built )*(?:(?:HPC|AI|high.performance comput(?:ing|e)|high.density) (?:data.center )?(?:hosting|colocation) services?)", "고밀도 데이터센터 호스팅·임대"),
    "INFERENCE":(r"(?:our |a |an |fully |serverless |enterprise )*managed (?:AI |model )?inference (?:service|platform|API)", "관리형 추론 플랫폼 운영")}
RULES={code:re.compile(r"\b"+OFFER+phrase+r"\b",re.I) for code,(phrase,_) in PRODUCTS.items()}
EXCLUDE=re.compile(r"\b(?:not|did not|discontinued|intend|may|might|plan|would|could|expect|prospective|previously|formerly|if|on behalf of our supplier)\b",re.I)


def offerings(blocks):
    found={}
    for block in blocks:
        if not re.search("GPU|HPC|hosting|colocation|inference",block,re.I):continue
        for sentence in re.split(r"(?<=[.!?])\s+",block):
            if len(sentence)>1350 or EXCLUDE.search(sentence):continue
            for code,rule in RULES.items():
                match=rule.search(sentence)
                if match and code not in found and match.start()<200:
                    found[code]=match[0]
    return found


def build(data,cache):
    roster={r["cik"]:r for r in csv.DictReader((data/"universe.csv").open(encoding="utf-8-sig")) if r["cik"]}
    manual={r["cik"] for r in csv.DictReader((data/"compute_roles.csv").open(encoding="utf-8-sig"))}
    cutoff=(date.today()-timedelta(days=550)).isoformat()
    with open_store(data) as db:
        docs=db.execute("SELECT cik,accession,form,url,filed FROM filings WHERE active=1 AND filed>=? AND form IN ('10-K','10-Q','20-F','40-F') ORDER BY filed DESC",(cutoff,)).fetchall()
    identified={};checked=set();used=set()
    for r in docs:
        cik=r["cik"];group=(cik,"quarter" if r["form"]=="10-Q" else "annual")
        if cik not in roster or group in used:continue
        used.add(group)
        path=cache/(r["accession"]+".json.gz")
        if not path.is_file():continue
        blocks=json.loads(gzip.decompress(path.read_bytes()))
        checked.add(cik)
        offers=offerings(blocks)
        for code,quote in offers.items():
            if (cik,code) in identified or cik in manual:continue
            identified[cik,code]=dict(ticker=roster[cik]["ticker"],cik=cik,code=HPC+"."+code,stage="상업 운영",
                detail=PRODUCTS[code][1],date=r["filed"],source=r["url"],quote=quote,scope="segment")
    if checked or not roster:
        _write_csv(data/"compute_filing_roles.csv",FIELDS,identified.values())
    print("Nasdaq issuers:",len(roster),"latest available reports checked for issuers:",len(checked),
          "additional evidenced offerings:",len(identified),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    args=parser.parse_args()
    build(args.data,args.data.parent/".cache"/"filing-research"/"texts")
