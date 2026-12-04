"""Write one Markdown file listing every ticker's unfinished PER/PSR/PBR with the stored reason."""
import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import sqlite3

ROOT=Path(__file__).resolve().parents[1]
KEYS=(("per","PER"),("psr","PSR"),("pbr","PBR"))
DONE="값 확인"


def cell(value):
    return "" if value is None else str(value).replace("|","/").replace("\n"," ")


def num(value):
    return "" if not isinstance(value,(int,float)) else f"{value:,.4g}" if abs(value)<1000 else f"{value:,.0f}"


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    with sqlite3.connect((args.data/"latest_listing_financials.sqlite3").resolve().as_uri()+"?mode=ro",uri=True) as con:
        rows=[json.loads(p) for p, in con.execute("SELECT payload FROM reviews ORDER BY ticker")]
    totals={k:Counter() for k,_ in KEYS}
    reasons={k:Counter() for k,_ in KEYS}
    gaps=[]
    for row in rows:
        miss=[]
        for key,label in KEYS:
            m=row["metrics"][key]
            totals[key][m["status"]]+=1
            if m["status"]!=DONE:
                reasons[key][(m["status"],m.get("reason") or "")]+=1
                miss.append((label,m))
        if miss:gaps.append((row,miss))
    statuses=sorted({s for t in totals.values() for s in t})
    lines=[f"# 전 종목 PER·PSR·PBR 미완료 사유 ({datetime.now():%Y-%m-%d})","",
           f"- 종목 수: {len(rows):,}개 (`data/latest_listing_financials.sqlite3`)",
           f"- 미완료 지표가 하나라도 있는 종목: {len(gaps):,}개",
           "- `산출 비적용`은 적자·매출 0·자본잠식처럼 정의상 배수를 낼 수 없는 경우이고, `자료 부족`·`검산 보류`는 입력값을 입증하지 못한 경우입니다. 입증되지 않은 값으로 배수를 만들지 않았습니다.","",
           "## 요약","","| 지표 | "+" | ".join(statuses)+" |","|---|"+"---:|"*len(statuses)]
    for key,label in KEYS:
        lines.append(f"| {label} | "+" | ".join(f"{totals[key][s]:,}" for s in statuses)+" |")
    lines+=["","## 사유별 종목 수",""]
    for key,label in KEYS:
        lines+=[f"### {label}","","| 상태 | 사유 | 종목 수 |","|---|---|---:|"]
        lines+=[f"| {s} | {cell(r)} | {n:,} |" for (s,r),n in reasons[key].most_common()]
        lines.append("")
    lines+=["## 종목별 미완료 내역","",
            "| 티커 | 지표 | 상태 | 사유 | 결산기준 | 공시일 | 종가일 | 종가 | 통화 | 시총 | 주식수 | 주식수 기준일 | 분모 |",
            "|---|---|---|---|---|---|---|---:|---|---:|---:|---|---:|"]
    for row,miss in gaps:
        for label,m in miss:
            lines.append("| "+" | ".join(cell(x) for x in (row["ticker"],label,m["status"],m.get("reason"),m.get("period"),m.get("filed"),
                         m.get("price_date"),num(m.get("price")),m.get("currency"),num(m.get("market_cap")),num(m.get("shares_value")),
                         m.get("shares_date"),num(m.get("denominator"))))+" |")
    args.out.write_text("\n".join(lines)+"\n",encoding="utf-8")
    print(len(rows),len(gaps),args.out)


if __name__=="__main__":
    main()
