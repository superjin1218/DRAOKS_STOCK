"""Classify filed commodity exposures only when the filing shows the issuer's value-chain role."""
import argparse
import csv
import json
import re
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import minerals as m
from market_data import _csv, _write_csv

FIELDS=("ticker","cik","code","stage","detail","date","source","quote","scope")


def rows(data):
    names=m.candidates(data)
    result={}
    coverage={}
    for cik,symbol in names.items():
        found={}
        evidence_docs={}
        exited={}
        weak=None
        for doc,blocks in m.source_blocks(data,cik):
            evidence_docs[doc["url"]]=doc["filed"]
            for s in m.sentences(blocks):
                if "exploration" in s.lower():
                    for metal in m.exited_exploration(s):
                        exited[metal]=max(doc["filed"],exited.get(metal,""))
                if m.OWN.search(s) and len(s)<540:
                    note=next((reason for pattern,reason in (
                        (r"we (?:are .*?still in|remain in) the exploration stage|we have not (?:produced|commenced)", "상업 생산 미개시"),
                        (r"(?:we|our company).{0,50}(?:purchase|source|consume)|our (?:key |primary )?raw materials?", "구매·원재료 언급"),
                        (r"(?:we|our).{0,65}(?:suspend|cease|discontinue)|care and maintenance|not have the scale", "가동 중단 또는 사업성 조건"),
                        (r"(?:we|our).{0,65}(?:trad(?:e|ing)|digital token|securities)|investment portfolio","투자·거래 언급"),
                    ) if re.search(pattern,s,re.I)),None)
                    if note and (not weak or doc["filed"]>weak[0]):
                        weak=(doc["filed"],doc["url"],note,s)
                if not m.OWN.search(s) or m.SKIP.search(s):
                    continue
                signals=[k for k,p in m.REGEX.items() if p.search(s)]
                actions=[k for k,p in m.ACTION.items() if p.search(s)]
                for metal in signals:
                    for stage in actions:
                        if stage not in m.stages(metal) or not m.evidence(s,metal,stage):
                            continue
                        rank=(doc["filed"],bool(re.search(r"^we|^the company",s,re.I)),len(s)<300)
                        if rank<=found.get((metal,stage),((),))[0]:
                            continue
                        ko=m.METALS[metal][0]
                        label=m.stage_spec(metal,stage)[0]
                        scope="project" if stage in {"EXP","DEV"} else "segment"
                        found[metal,stage]=(rank,dict(ticker=symbol,cik=cik,code="MAT.MIN."+metal+"."+stage,
                            stage=label,detail=ko+" "+label+" 활동을 공시에 명시",date=doc["filed"],
                            source=doc["url"],quote=s,scope=scope))
        for (metal,stage),v in found.items():
            r=v[1]
            if stage=="EXP" and r["date"]<=exited.get(metal,""):
                continue
            result[r["ticker"],r["code"]]=r
        coverage[cik]=(evidence_docs,weak)
    curated=data/"mineral_verified.csv"
    if curated.exists():
        with curated.open(encoding="utf-8-sig",newline="") as f:
            for r in csv.DictReader(f):
                metal,stage=r["code"].removeprefix("MAT.MIN.").rsplit(".",1)
                r["stage"]=m.stage_spec(metal,stage)[0]
                result[r["ticker"],r["code"]]=r
                coverage.setdefault(r["cik"],({},None))[0][r["source"]]=r["date"]
    return sorted(result.values(),key=lambda r:(r["ticker"],r["code"])),coverage


def review_coverage(data,roles,scanned):
    from collections import defaultdict
    role_count=defaultdict(int)
    reviewed={r["cik"]:r for r in _csv(data/"mineral_review_notes.csv")}
    for role in roles:
        role_count[role["cik"]]+=1
    out=[]
    for row in _csv(data/"universe.csv"):
        cik=row["cik"]
        docs,weak=scanned.get(cik,({},None))
        if cik in reviewed:
            docs={**docs,reviewed[cik]["source"]:reviewed[cik]["date"]}
        url=max(docs,key=docs.get) if docs else ""
        quote=""
        n=role_count.get(cik,0)
        if n:
            state="verified"
            reason="공시에서 광종과 발행사 역할을 함께 확인"
        elif docs:
            state="inconclusive"
            reason="원문 검토 결과 광종과 발행사 사업 단계의 직접 근거가 기준에 미달"
            if weak:
                _,url,subject,quote=weak
                reason=subject+" 확인. 해당 광종의 직접 사업 역할 근거는 추가 검토 대상"
            if cik in reviewed:
                note=reviewed[cik]
                url,reason,quote=note["source"],note["reason"],note["quote"]
                docs[url]=note["date"]
        elif cik in scanned:
            state="awaiting_source"
            reason="후보로 선별됐으며 분석 가능한 정기공시·첨부 본문 확보 대기"
        else:
            state="outside_screen"
            reason="광업·금속 업종 코드, 회사명, 확보된 사업 설명의 선별 기준 밖"
        out.append(dict(ticker=row["ticker"],cik=cik,state=state,reason=reason,
                        role_count=n,documents=len(docs),date=docs.get(url,""),source=url,quote=quote))
    _write_csv(data/"mineral_coverage.csv",list(out[0]),out)


def build(data):
    taxonomy=m.taxonomy()
    _write_csv(data/"mineral_taxonomy.csv",list(taxonomy[0]),taxonomy)
    result,scanned=rows(data)
    _write_csv(data/"mineral_roles.csv",FIELDS,result)
    review_coverage(data,result,scanned)
    print(dict(definitions=len(taxonomy),candidates=len(scanned),listed_issuers=len({r["cik"] for r in result}),
               evidence=len(result),commodities=len({r["code"].rsplit(".",1)[0] for r in result}),
               stages=len({r["code"].rsplit(".",1)[1] for r in result}),
               process_labels=len({r["stage"] for r in result})),flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--data",type=Path,default=ROOT/"data")
    build(p.parse_args().data)
