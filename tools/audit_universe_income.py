"""Audit reported common earnings and quarter continuity for every Nasdaq listing, without fetching prices."""
import argparse
import json
import math
import sqlite3
import sys
import time
import zipfile
from collections import Counter,defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import date,datetime,timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from financial_snapshot import valuation_facts
from market_data import _Facts,_csv,_days,_num,_reporting_currency,_write_csv

FLOWS=("cash_income","income","operating_income","revenue")
METHODS={"reported_annual":"연간 공시 원액","reported_twelve_months":"12개월 공시 원액","four_quarters":"연속 4분기 합산","annual_ytd_bridge":"직전 연간 + 당기 누계 − 전년 동기 누계"}
FIELDS="티커 회사명 CIK 증권종류 점검기준거래일 종가검증 최근보유종가일 재무판정 확인사항 재무기준일 재무경과일 보고통화 보통주순이익_TTM 분모시작일 분모종료일 분모일수 산식 분모공시일 분모대표원문 분모전체원문 최근연속보통주분기수 분기별기간 분기별보통주순이익 명시4분기합계 연간대비차이 저장_비교순이익_TTM 매출_TTM 보통주이익률_pct 최근재무원표기말 최신정기보고기말 최신정기보고일 최신정기보고서 최신6K제출일 최신6K원문".split()
FIELDS.insert(1,"거래소")
FIELDS+=["매출_TTM_산식","현재PER_손익분모판정","원문대조_공시일","원문대조_내용","원문대조_URL"]
SAMPLES={
    "HWC":("2026-11-06","2026년 3분기 EPS 주석에서 110,056천 달러 중 참여증권 배분 283천 달러를 차감한 기본 보통주 이익 109,773천 달러를 확인.",
           "https://www.sec.gov/Archives/edgar/data/750577/000119312526450351/hwc-20260930.htm"),
    "SNEX":("2026-11-27","2026년 9월 결산 10-K가 공시한 참여증권 배분액은 16백만 달러. 순이익 525.4백만 달러 중 509.4백만 달러가 보통주에 귀속.",
            "https://www.sec.gov/Archives/edgar/data/913760/000091376026000049/intl-20260930.htm"),
    "MPLT":("2026-11-16","2025년 6개월 손실 52,185천 달러와 3분기 손실 29,418천 달러의 합은 9개월 공시 손실 81,604천 달러와 1천 달러 차이. 별도 4분기 기본 EPS 손익을 확인할 때까지 4개 분기 합산 보류.",
            "https://www.sec.gov/Archives/edgar/data/1770069/000119312526349554/mplt-20260630.htm | "
            "https://www.sec.gov/Archives/edgar/data/1770069/000119312526462097/mplt-20260930.htm"),
    "HUT":("2026-02-25","2025년 감사 EPS 주석에서 지배기업 귀속손실 226,149천 달러와 자회사 워런트 조정 712천 달러를 확인. 중단사업 손익은 0이며 기본 보통주 손실은 225,437천 달러.",
           "https://www.sec.gov/Archives/edgar/data/1964789/000110465926019392/hut-20251231x10k.htm"),
    "PEBO":("2026-02-26","2025년 감사 EPS 주석은 참여증권 배분 후 보통주 귀속이익을 105,800천 달러로 공시.",
            "https://www.sec.gov/Archives/edgar/data/318300/000031830026000099/pebo-20251231.htm"),
    "CIFR":("2026-11-02","2025년 보통주 손실 822,244천 달러에 2026년 9개월 손실 350,240천 달러를 더하고 전년 동기 손실 88,039천 달러를 빼면 12개월 손실 1,084,445천 달러. 같은 기간 매출은 146,087천 달러.",
            "https://www.sec.gov/Archives/edgar/data/1819989/000181998926000009/cifr-20251231.htm | "
            "https://www.sec.gov/Archives/edgar/data/1819989/000181998926000050/cifr-20260930.htm"),
    "PDD":("2026-11-19","2025년 감사 보통주 순이익 97,842.539백만 위안에서 9개월 실적 74,823.470백만 위안을 차감해 4분기 23,019.069백만 위안을 산출. "
           "최근 3개 분기를 합친 2026년 9월 말 TTM은 약 92,289백만 위안. 이전 잠정 4분기액 24,540.999백만 위안은 감사 후 변경됨.",
           "https://www.sec.gov/Archives/edgar/data/1737806/000110465925113490/tm2531580d1_ex99-1.htm | "
           "https://www.sec.gov/Archives/edgar/data/1737806/000110465926050727/R25.htm | "
           "https://www.sec.gov/Archives/edgar/data/1737806/000110465926130116/tm2630261d1_ex99-1.htm"),
    "JD":("2026-11-17","2025년 4분기부터 2026년 3분기까지 공시된 보통주 귀속손익 −2,713, 5,102, 7,129, 6,503백만 위안의 합계는 16,021백만 위안.",
          "https://www.sec.gov/Archives/edgar/data/1549802/000119312526464688/d179042dex991.htm"),
    "FVCB":("2026-11-05","2026년 3분기 10-Q 기본 EPS 주석에서 보통주 순이익 6,641천 달러, 9개월 누계 21,249천 달러 확인.",
            "https://www.sec.gov/Archives/edgar/data/1675644/000167564426000091/fvcb-20260930.htm"),
    "ARGX":("2026-10-22","2026년 3분기 미 달러 보고. 원표상 영업이익 486백만 달러, 지배기업 귀속이익 506백만 달러.",
            "https://www.sec.gov/Archives/edgar/data/1697862/000169786226000034/a02earningspressreleaseq3.htm"),
    "BIDU":("2026-11-16","2025년 귀속이익 5,589백만 위안에서 상환가능 비지배지분 조정 926백만 위안을 차감한 기본 EPS용 순이익은 4,663백만 위안. 최근 분기도 조정 전 귀속이익과 구분.",
            "https://www.sec.gov/Archives/edgar/data/1329099/000119312526109289/R32.htm"),
    "BILI":("2026-11-25","2025년 지배기업 귀속이익 1,193,531천 위안과 기본 EPS용 보통주 귀속이익 1,214,781천 위안이 달라 분기 발표문의 귀속이익을 그대로 PER에 사용하지 않음.",
            "https://www.sec.gov/Archives/edgar/data/1723690/000119312526158001/d432119dex991.pdf#page=159"),
}


def filing_index(data,day):
    grouped=defaultdict(dict)
    path=data/"filing_research.sqlite3"
    if path.is_file():
        with sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True) as db:
            for cik,form,period,filed,url in db.execute("""SELECT cik,form,period,filed,url FROM filings
                WHERE filed<? AND form IN ('10-Q','10-Q/A','10-K','10-K/A','20-F','20-F/A','40-F','40-F/A','6-K','6-K/A')""",(day,)):
                kind="6K" if form.startswith("6-K") else "financial"
                if kind=="financial" and (not period or period>filed):continue
                item=(period or "",filed,url) if kind=="financial" else (filed,url)
                if item>grouped[cik].get(kind,()):grouped[cik][kind]=item
    return grouped


def audit_facts(rows,day,reported):
    known=[r for r in rows if r["metric"] in FLOWS and r["filed"]<day and r["end"]<=day and r["start"]]
    currency=_reporting_currency(known,day)
    if not currency:
        return {"재무판정":"손익 원표 없음","확인사항":"기준일 전 저장된 기간 손익 없음"}
    known=[r for r in known if r["currency"]==currency]
    facts=_Facts(known,(date.fromisoformat(day)-timedelta(days=1)).isoformat(),currency)
    latest=facts.latest_valuation_period(day)
    raw_end=max((r["end"] for r in known if 65<=_days(r["start"],r["end"])<=380),default="")
    flags=[]
    result={"보고통화":currency,"최근재무원표기말":raw_end,"재무기준일":latest}
    if reported and (not latest or reported>latest):flags.append("SEC 정기보고 기말이 저장 분기·연간보다 최신")
    if raw_end>latest:flags.append("반기·누계 등 더 최근 원표 확인")
    if not latest:
        return {**result,"재무판정":"분기·연간 기간 없음","확인사항":" / ".join(flags)}
    age=(date.fromisoformat(day)-date.fromisoformat(latest)).days
    if age+1>230:flags.append("재무 230일 초과")
    result["재무경과일"]=age
    common=facts.trailing_detail("cash_income",latest)
    parent=facts.trailing_detail("income",latest)
    sales=facts.trailing_detail("revenue",latest)
    for label,det in (("저장_비교순이익_TTM",parent),("매출_TTM",sales)):
        if det:result[label]=det["value"]
    if sales:result["매출_TTM_산식"]=METHODS.get(sales["method"],sales["method"])
    observed=[]
    cursor=latest
    for _ in range(4):
        group=facts._quarter_evidence["cash_income"].get(cursor)
        if not group:break
        start,proof=group
        observed.append((start,cursor,facts.flow["cash_income"][cursor][0],len(proof)==1 and int(proof[0]["priority"])==0))
        cursor=(date.fromisoformat(start)-timedelta(days=1)).isoformat()
    result["최근연속보통주분기수"]=len(observed)
    result["분기별기간"]=" | ".join(f"{s}~{e}" for s,e,_,_ in reversed(observed))
    result["분기별보통주순이익"]=" | ".join(f"{v:.14g}" for _,_,v,_ in reversed(observed))
    direct=len(observed)==4 and all(o[3] for o in observed) and 364<=_days(observed[-1][0],latest)<=371
    if direct:result["명시4분기합계"]=sum(o[2] for o in observed)
    if common:
        amount=common["value"]
        result.update({"보통주순이익_TTM":amount,"산식":METHODS.get(common["method"],common["method"]),
                       "분모시작일":common["start"],"분모종료일":common["end"],"분모일수":_days(common["start"],common["end"]),
                       "분모공시일":common["filed"],"분모대표원문":common["source"],"분모전체원문":" | ".join(common["sources"])})
        result["재무판정"]="양수" if amount>0 else "적자" if amount<0 else "0"
        if not 364<=result["분모일수"]<=371:flags.append("12개월 기간 불일치")
        if common["end"]!=latest or common["filed"]>=day:flags.append("기준일·공시일 불일치")
        if direct and common["method"] in {"reported_annual","reported_twelve_months"}:
            delta=amount-result["명시4분기합계"];result["연간대비차이"]=delta
            if not math.isclose(amount,result["명시4분기합계"],rel_tol=.005,abs_tol=.01):flags.append("공시 12개월과 명시 4분기합 0.5% 초과 차이")
        if sales and sales["value"]>0:
            result["보통주이익률_pct"]=100*amount/sales["value"]
            if abs(result["보통주이익률_pct"])>500:flags.append("순이익 절댓값이 매출의 5배 초과")
        if parent and parent["value"]*amount<0:flags.append("보통주 손익과 비교 손익 부호 다름")
    else:
        result["재무판정"]="보통주 TTM 미확인"
        if parent:flags.append("비교 손익 있음 · 보통주 분모 미확인")
        if len(observed)<4:flags.append("기말까지 연속 4분기 보통주 손익 부족")
    result["확인사항"]=" / ".join(flags)
    return result


def issuer(task):
    data,cik,day,reported=task
    for attempt in range(4):
        try:
            rows,_=valuation_facts(cik,data)
            break
        except (PermissionError,FileNotFoundError):
            if attempt==3:raise
            time.sleep(.4*(attempt+1))
    return cik,audit_facts(rows,day,reported)


def exchange_summary(rows):
    groups={"전체":rows}
    for row in rows:
        groups.setdefault(row["거래소"],[]).append(row)
    result=[]
    for exchange,group in groups.items():
        statuses=Counter(r["재무판정"] for r in group)
        covered=sum(statuses[k] for k in ("양수","0","적자"))
        result.append({
            "거래소":exchange,"기준거래일":group[0]["점검기준거래일"],"종목수":len(group),
            "식별발행사수":len({r["CIK"] for r in group if r["CIK"]}),
            "보통주_TTM확인":covered,"TTM양수":statuses["양수"],"TTM적자":statuses["적자"],"TTM영":statuses["0"],
            "최근230일_양의분모":sum(r["현재PER_손익분모판정"]=="양의 12개월 분모 확인" for r in group),
            "보통주_TTM미확인":statuses["보통주 TTM 미확인"],
            "기간손익미확인":statuses["손익 원표 없음"]+statuses["분기·연간 기간 없음"],
            "CIK미확인":statuses["CIK 미확인"],"재무230일초과":sum("재무 230일 초과" in r["확인사항"] for r in group),
            "정기보고와기말간격":sum("SEC 정기보고" in r["확인사항"] for r in group),
            "기준일종가보유":sum(r["최근보유종가일"]==r["점검기준거래일"] for r in group),
            "이전종가만보유":sum(bool(r["최근보유종가일"]) and r["최근보유종가일"]<r["점검기준거래일"] for r in group),
            "가격미보유":sum(not r["최근보유종가일"] for r in group),
        })
    return result


def eps_changes(data,output,since=None):
    """Identify issuers affected by the newly published note numerators or exclusions."""
    base=Path(data)
    ciks=set()
    for name in ("shareholder_eps.zip","shareholder_allocations.zip"):
        with zipfile.ZipFile(base/name) as z:
            ciks.update(n.split("/")[0] for n in z.namelist() if n.endswith("/facts.csv"))
    threshold=datetime.fromisoformat(since).timestamp() if since else output.stat().st_mtime
    inputs={"facts.csv","fiscal_years.csv","annual_filings.csv","supplemental_facts.csv","shareholder_facts.csv",
            "shareholder_eps.csv","shareholder_supplement.csv","shareholder_allocations.csv","bank_statement.csv"}
    for folder in base.iterdir():
        if folder.name.isdigit() and folder.name not in ciks and folder.is_dir():
            if any(p.name in inputs and p.stat().st_mtime>=threshold for p in folder.iterdir()):
                ciks.add(folder.name)
    return {r["ticker"] for r in _csv(base/"universe.csv") if r["cik"] in ciks}


def audit(data,output,day,workers,tickers=(),keep_price_inventory=False):
    data=Path(data).resolve()
    roster=_csv(data/"universe.csv")
    filings=filing_index(data,day)
    prior=[]
    previous_quotes={}
    kst=ZoneInfo("Asia/Seoul")
    summary_path=output.with_name(output.stem+"_by_exchange.csv")
    price_snapshot=""
    if tickers:
        prior=_csv(output)
        symbols={r["ticker"] for r in roster}
        if (not prior or not set(tickers)<=symbols or
                any(r["점검기준거래일"]!=day for r in prior) or set(prior[0])!=set(FIELDS)):
            raise ValueError("선택 재검산은 같은 거래일·열의 전수 결과와 현재 상장 종목이 필요합니다.")
        historical={r["티커"]:(r["CIK"],r["거래소"],r["회사명"],r["증권종류"]) for r in prior}
        if keep_price_inventory:
            previous_quotes={(r["티커"],r["CIK"]):(r["최근보유종가일"],r["종가검증"]) for r in prior}
            old_summary=_csv(summary_path)
            price_snapshot=(old_summary[0].get("종가보유현황_확인시각") if old_summary else "") or datetime.fromtimestamp(output.stat().st_mtime,kst).isoformat(timespec="seconds")
        tickers=set(tickers)|{r["ticker"] for r in roster if historical.get(r["ticker"])!=
                             (r["cik"],r.get("exchange","Nasdaq"),r["name"],r["kind"])}
        selected={r["cik"] for r in roster if r["ticker"] in tickers and r["cik"]}
        roster=[r for r in roster if r["ticker"] in tickers or r["cik"] in selected]
        refreshed={r["ticker"] for r in roster}
        prior=[r for r in prior if r["티커"] in symbols and r["티커"] not in refreshed]
    ciks=sorted({r["cik"] for r in roster if r["cik"]})
    tasks=[(data,c,day,filings[c].get("financial",("",))[0]) for c in ciks]
    financial={}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for i,(cik,res) in enumerate(pool.map(issuer,tasks,chunksize=8),1):
            financial[cik]=res
            if i%250==0:print("재무 검산",i,"/",len(ciks),flush=True)
    rows=prior
    for item in sorted(roster,key=lambda r:r["ticker"]):
        cik=item["cik"];ticker=item["ticker"];notes=filings[cik]
        q=notes.get("financial",("","",""));foreign=notes.get("6K",("",""))
        row={"티커":ticker,"거래소":item.get("exchange","Nasdaq"),"회사명":item["name"],"CIK":cik,"증권종류":item["kind"],"점검기준거래일":day,
             "최신정기보고기말":q[0],"최신정기보고일":q[1],"최신정기보고서":q[2],
             "최신6K제출일":foreign[0],"최신6K원문":foreign[1]}
        row.update(financial.get(cik,{"재무판정":"CIK 미확인","확인사항":"SEC 발행사 식별자 없음"}))
        outcome=row["재무판정"]
        if row.get("재무경과일",0)+1>230:eligible="최근 230일 내 재무 없음"
        elif outcome=="양수":eligible="양의 12개월 분모 확인"
        elif outcome in {"적자","0"}:eligible="적자·이익 0으로 PER 미산출"
        else:eligible="보통주 분모 미확인"
        row["현재PER_손익분모판정"]=eligible
        sample=SAMPLES.get(ticker)
        if sample and sample[0]<day:
            row.update(zip(FIELDS[-3:],sample))
        rows.append(row)
    rows.sort(key=lambda r:r["티커"])
    # Count only actual positive closes from the local daily file. Quotes remain on demand.
    for row in rows:
        inventory=filings[row["CIK"]]
        period,filed,url=inventory.get("financial",("","",""))
        row.update({"최신정기보고기말":period,"최신정기보고일":filed,"최신정기보고서":url})
        row["최신6K제출일"],row["최신6K원문"]=inventory.get("6K",("",""))
        gap="SEC 정기보고 기말이 저장 분기·연간보다 최신"
        flags=[flag for flag in row.get("확인사항","").split(" / ") if flag and flag!=gap]
        if period>row.get("재무기준일",""):
            flags.insert(0,gap)
        row["확인사항"]=" / ".join(flags)
        key=(row["티커"],row["CIK"])
        if key in previous_quotes:
            row["최근보유종가일"],row["종가검증"]=previous_quotes[key]
            continue
        quotes=_csv(data/"prices"/(row["티커"]+".csv"))
        last=max((q["date"] for q in quotes if q.get("date") and q["date"]<=day
                  and (_num(q.get("close")) or 0)>0),default="")
        row["최근보유종가일"]=last
        row["종가검증"]=("기준일 종가 보유 · 배수 별도 검산" if last==day else
                       "이전 종가만 보유 · 배수 미검증" if last else "가격 미보유 · 배수 미검증")
    output.parent.mkdir(parents=True,exist_ok=True)
    _write_csv(output,FIELDS,rows)
    summary=exchange_summary(rows)
    finished=datetime.now(kst).isoformat(timespec="seconds")
    for entry in summary:
        entry.update({"재무검산완료시각":finished,"종가보유현황_확인시각":price_snapshot or finished})
    _write_csv(summary_path,list(summary[0]),summary)
    print(json.dumps({"종목":len(rows),"식별발행사":len({r["CIK"] for r in rows if r["CIK"]}),"재무판정":dict(Counter(r["재무판정"] for r in rows)),
                      "종가":dict(Counter(r["종가검증"] for r in rows))},ensure_ascii=False),flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data",type=Path,default=ROOT/"data")
    p.add_argument("--output",type=Path,default=ROOT/"output"/"per-audit"/"universe.csv")
    p.add_argument("--as-of")
    p.add_argument("--workers",type=int,default=4)
    p.add_argument("--refresh",nargs="+",default=(),help="같은 명부와 거래일의 전수 파일에서 선택한 종목 및 동일 발행사를 재검산")
    p.add_argument("--refresh-file",type=Path,help="재검산할 종목 기호를 한 줄씩 적은 UTF-8 파일")
    p.add_argument("--keep-price-inventory",action="store_true",help="같은 거래일의 이전 종가 보유 현황을 고정하고 재무만 재검산")
    p.add_argument("--refresh-eps",action="store_true",help="새 EPS 주석·제외 목록과 최근 변경 발행사를 다시 계산하고 앞선 종가 보유 현황을 유지")
    p.add_argument("--changed-since",help="함께 확인할 기업 CSV 변경 시각. ISO 8601, 기본값은 기존 결과 생성 시각")
    a=p.parse_args()
    from report_routes import completed_session
    tickers=set(a.refresh)
    if a.refresh_file:tickers.update(a.refresh_file.read_text(encoding="utf-8-sig").split())
    if a.refresh_eps:
        tickers.update(eps_changes(a.data,a.output,a.changed_since))
    audit(a.data,a.output,completed_session(a.as_of).isoformat(),max(1,a.workers),tickers,a.refresh_eps or a.keep_price_inventory)
