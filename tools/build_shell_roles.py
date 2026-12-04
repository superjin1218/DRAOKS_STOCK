"""Confirm acquisition target search separately from redeemable common stock."""
import argparse
import gzip
import json
import re
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from filing_research import open_store
from market_data import _csv,_write_csv
import spac_peers

ROLE_FIELDS="ticker cik code stage detail date source quote scope".split()
REVIEW_FIELDS="ticker cik status reason inventory_checked date source identity_quote operations_quote search_quote event_date event_source event_quote open_documents redemption_verified".split()
EXIT_FIELDS="ticker cik status event_date event_source event_quote".split()
BASE={"10-Q","10-K","20-F","40-F","424B4"}
PENDING={"S-4","F-4","S-4/A","F-4/A","425","DEFM14A","DEFM14C"}
CANCEL={"25","25-NSE","15-12G","15-12B"}
FLAGS={"1.01","1.02","2.01","2.02","3.01","5.01","5.03","5.06","5.07","8.01"}
BLANK=r"(?:an? |the )?(?:(?:newly (?:formed|organized|incorporated)|special purpose acquisition|Cayman Islands|exempted) )?blank[- ]check company\b"
ID=re.compile(r"(?:\bwe (?:are|were formed as)|(?:\bthe (?:company|corporation|registrant)|[“\"]company[”\"](?: or [“\"][^”\"]{1,35}[”\"])?\))(?: \(formerly [^)]{1,150}\))? (?:is|was formed as)) "+BLANK,re.I)
LIMITED_OP=re.compile(r"\b(?:all (?:the )?activit(?:y|ies)|our entire activit(?:y|ies)) (?:for|from|since) [^.;]{5,140}\brelat(?:ed|es?) to (?:our|the company.s) formation[^.;]{0,200}(?:public offering|identifying a target)",re.I)
NO_OP=re.compile(r"(?:\b(?:we|the company|the corporation|it) (?:have|has|had|did) not (?:yet )?(?:commenced?|conduct(?:ed)?|begun|engag(?:e|ed) in|undertaken) (?:any |material |substantive |substantial |business |commercial |operating )*(?:operations|business activities)|\b(?:we|the company|the corporation) (?:have|has|had) no (?:material |substantive |business |commercial |operating )*(?:operations|operating revenues?)|\b(?:we|the company) (?:have|has|had) (?:neither )?(?:engaged in [^.;]{0,18}operations nor )?(?:not generated|generated no) (?:any )?operating revenues?|\b(?:we|the company) (?:have|has) not engaged in any business (?:operations|activities))",re.I)
ACTUAL_SEARCH=re.compile(r"(?:\b(?:we|the company) (?:have|has|had) not (?:yet )?(?:identified|selected) (?:any |a )?(?:specific |potential |initial |business combination )*(?:target|business combination)|\b(?:companies|businesses|business) that (?:we|the company) (?:have|has|had) not yet identified|\b(?:identifying|evaluating|locating|search for) (?:and (?:evaluating|completing) )?(?:(?:a|our|the|prospective|suitable|possible|potential|acquisition|initial) ){0,5}(?:target|business combination|acquisition candidate))",re.I)
SEARCH_CONTEXT=re.compile(r"\b(?:all activit|only activit|entire activit|our activit|the company.s activit|our efforts|company.s efforts|since (?:our|the) (?:initial public offering|IPO)|after (?:our|the) (?:initial public offering|IPO)|subsequent to (?:our|the) (?:initial public offering|IPO)|we are (?:actively )?(?:searching|identifying|evaluating)|we (?:have|had) not|the company (?:has|had) not|(?:businesses|companies) that (?:we|the company) (?:ha[vs]e?|had) not)",re.I)
DONE=re.compile(r"(?:\b(?:we|the company|the registrant|the parties) (?:have |has |successfully )?(?:consummated|completed|closed) (?:its |our |the |their |a )?(?:initial |previously announced |proposed )*(?:business combination|merger)|(?:the |our |its )?(?:initial |previously announced )?(?:business combination|merger) (?:was (?:consummated|completed)|closed) on)",re.I)
SIGNED=re.compile(r"(?:\b(?:we|the company|the registrant|the parties|company[”’)]?) (?:has |have |had )?(?:entered into|executed|signed) (?:a |an |the )?(?:definitive |proposed |amended and restated )*(?:business combination agreement|(?:agreement and plan|plan and agreement) of merger|merger agreement)|(?:pursuant to|under) (?:the|that certain) (?:definitive |amended and restated )?(?:business combination agreement|agreement and plan of merger) (?:dated|by and among|between)|(?:\b(?:we|the company|the registrant) (?:has |have )?(?:signed|entered into) (?:a|an)(?: non.binding)? letter of intent (?:with|to acquire)))",re.I)
LIQ=re.compile(r"(?:\b(?:we|the company|our board|the board|the trustees?|the company.s board) (?:has |have )?(?:decided|resolved|elected|approved (?:a plan)|determined) to (?:liquidate|redeem all|dissolve|wind up)|(?:the company|we) (?:commenced|began) (?:liquidation|winding up)|(?:we|the company) (?:has |have )?(?:redeemed|will redeem) all (?:of )?(?:its |our |the )?(?:outstanding )?(?:public shares|public (?:Class A )?(?:shares|stock))\b)",re.I)
NEG=re.compile(r"if (?:we|the company|a company)|if (?:the|our) (?:business combination|company)|would have|upon (?:completion|consummation)|prior to (?:the )?(?:completion|consummation)|unless and until|in the event|if an initial|if (?:it|we) (?:fails?|is unable)|if (?:a|the) business combination|had not|have not|has not|have never|has never|failed to (?:enter|complete)|no (?:binding |definitive )?agreement",re.I)
DATE_TEXT=r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.? \d{1,2},? (?:19|20)\d{2}"
DATED=re.compile(DATE_TEXT,re.I)
CONDITIONAL=re.compile(r"\b(?:if|unless|until|would|upon (?:the )?(?:completion|consummation)|in the event|on which|from the date|prior to|in case|failure to|whether)\b",re.I)
LOI=re.compile(r"\b(?:we|the company|the registrant)(?: announced that (?:it|we))? (?:had |have |has )?(?:entered into|signed|executed) (?:an? |the )?(?:non[- ]binding |binding )?letter of intent (?:with|to acquire)",re.I)
TERMINATED=re.compile(r"(?:entered into (?:a |an )(?:mutual )?termination(?: and release)? agreement[^.;]{0,100}(?:business combination|merger) agreement|(?:business combination|merger) agreement[^.;]{0,150}\b(?:was|has been) (?:mutually |automatically )?terminated|(?:the parties|the company|we) (?:mutually )?(?:agreed to terminate|terminated) (?:the |our |their )?(?:(?:\w+ ){0,4}(?:merger|business combination) )?agreement\b)",re.I)
SENT=re.compile(r"(?<!U\.S\.)(?<!Inc\.)(?<!Ltd\.)(?<=[.!?])\s+(?=[A-Z(])|[\r\n]+")


def sentences(blocks):
    for b in blocks:
        s=" ".join(b.split())
        if not 15<=len(s)<=14000:continue
        yield from (v for v in SENT.split(s) if 16<=len(v)<=2400)


def excerpt(s,m):
    if len(s)<=480:return s
    left=max(0,m.start()-75);right=min(len(s),m.end()+105)
    return s[left:right]


def state_quotes(blocks,issuer=""):
    evidence={}
    rank=0
    legal=re.escape(issuer.strip().rstrip(".,"))
    own_name=re.compile(r"\b"+legal+r"[.,]? is "+BLANK,re.I) if legal else None
    for s in sentences(blocks):
        for name,p in (("identity",ID),("operations",NO_OP)):
            m=p.search(s)
            if name=="identity" and not m and own_name:m=own_name.search(s)
            if name=="operations" and not m:m=LIMITED_OP.search(s)
            if m and name not in evidence:evidence[name]=excerpt(s,m)
        match=ACTUAL_SEARCH.search(s)
        if not match or not SEARCH_CONTEXT.search(s) or re.search(r"\b(?:risk|costs?|would|could|might|unless|if|litigation)\b",s,re.I):
            continue
        actual=bool(re.search(r"(?:all|entire|only|our) activit|our efforts",s,re.I))
        score=2 if actual else 1
        if score>rank:
            rank=score
            evidence["search"]=excerpt(s,match)
    return evidence


def adverse(blocks):
    """Return an exclusion, without treating a contractual deadline as a liquidation."""
    hits={}
    for s in sentences(blocks):
        for name,p in (("combination_completed",DONE),("liquidation",LIQ),("combination_agreed",SIGNED),("letter_of_intent",LOI),("agreement_terminated_review",TERMINATED)):
            for m in p.finditer(s):
                context=s[max(0,m.start()-100):m.end()+95]
                if NEG.search(context) or re.search(r"if (?:not|no|a business|unable)|unless [^,]{0,30}(?:complete|extend)|prior SPAC|another blank.check",context,re.I):continue
                if name in {"combination_completed","liquidation"} and CONDITIONAL.search(s):continue
                if name=="combination_completed" and not (DATED.search(s[max(0,m.start()-100):m.start()]) or re.match(r"(?: on|\s)*"+DATE_TEXT,s[m.end():],re.I)):continue
                if name=="liquidation" and "will redeem" in m.group().lower():
                    if not DATED.search(s) or not re.search(r"\b(?:announced|resolved|decided|elected|approved|determined)\b",s,re.I):
                        continue
                if name=="combination_agreed" and "letter of intent" in m.group().lower():continue
                if name=="agreement_terminated_review" and not re.search(r"merger|business combination|\bthe parties mutually agreed to terminate the agreement\b",s,re.I):continue
                hits.setdefault(name,excerpt(s,m))
    return next(((n,hits[n]) for n in ("combination_completed","liquidation","agreement_terminated_review","combination_agreed","letter_of_intent") if n in hits),None)


def submission(cik,cache):
    file=cache/"submissions"/(cik+".json.gz")
    if not file.exists():return []
    payload=json.loads(gzip.decompress(file.read_bytes()))
    if str(payload.get("cik","")).lstrip("0")!=str(cik).lstrip("0"):return []
    t=payload["filings"]["recent"];entries=[]
    for acc,form,dt,p,items in zip(*(t[k] for k in ("accessionNumber","form","filingDate","primaryDocument","items"))):
        if not re.fullmatch(r"[\w.-]+",p) or not re.fullmatch(r"\d{10}-\d{2}-\d{6}",acc):continue
        entries.append(dict(cik=cik,acc=acc,form=form,filed=dt,items=set(items.split(",")),url=f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-','')}/{p}"))
    return sorted(entries,key=lambda e:(e["filed"],e["acc"]),reverse=True)


def blocks(cache,e,fetch=False):
    primary=cache/"texts"/(e["acc"]+".json.gz")
    supplement=cache/"shell"/(e["acc"]+".json.gz")
    for p in (primary,supplement):
        if p.exists():
            val=json.loads(gzip.decompress(p.read_bytes()))
            if isinstance(val,list):return val
            if val.get("url")==e["url"]:return val["blocks"]
    if fetch:
        from tools.collect_research_filings import _blocks,get,write
        try:
            val=_blocks(get(e["url"]))
            if val:
                supplement.parent.mkdir(parents=True,exist_ok=True)
                write(supplement,gzip.compress(json.dumps(dict(url=e["url"],blocks=val),ensure_ascii=False).encode("utf8")))
                return val
        except (OSError,RuntimeError,ValueError) as ex:print("shell filing",e["acc"],str(ex)[:95],flush=True)
        finally:time.sleep(.55)
    return []


def review(i,cache,redemptions,today,fetch):
    c=i["cik"];existing=c in redemptions
    events=submission(c,cache)
    row=dict(ticker=i["ticker"],cik=c,inventory_checked=i["checked"],date="",source="",identity_quote="",operations_quote="",
             search_quote="",event_date="",event_source="",event_quote="",open_documents=0,redemption_verified=int(existing))
    def finish(state,reason,e=None,quote=""):
        if e:row.update(event_date=e["filed"],event_source=e["url"],event_quote=quote)
        return {**row,"status":state,"reason":reason}
    if not events or not i["checked"] or (today-date.fromisoformat(i["checked"][:10])).days>7:
        return finish("inventory_unavailable","최근 SEC 제출 목록을 확인할 수 없음")
    anchor=next((e for e in events if e["form"] in BASE),None)
    if not anchor:return finish("no_periodic_source","정기보고서 또는 최종 IPO 투자설명서 없음")
    row.update(date=anchor["filed"],source=anchor["url"])
    after=[e for e in events if e["filed"]>=anchor["filed"] and e["acc"]!=anchor["acc"]]
    # Item 5.06 is an issuer's formal notice that its shell-company status changed.
    change=next((e for e in events if e["form"].startswith("8-K") and "5.06" in e["items"]),None)
    if change:
        text=blocks(cache,change,fetch)
        found=adverse(text)
        if found and found[0]=="combination_completed":
            return finish(found[0],"쉘 상태 변경 신고 및 공시된 사업 결합 종결",change,found[1])
        if "2.01" in change["items"]:
            for s in sentences(text):
                m=re.search(r"(?:consummated|completed|closed) the (?:previously announced |initial )?business combination\b",s,re.I)
                if m and DATED.search(s[:m.start()]) and (not CONDITIONAL.search(s) or re.match(r"On "+DATE_TEXT+r" \(the [“\"]Closing Date[”\"]\)",s,re.I)):
                    return finish("combination_completed","쉘 상태 변경 신고 및 공시된 사업 결합 종결",change,s[:m.end()])
        return finish("shell_status_changed","SEC 8-K 5.06항 쉘 지위 변경 신고",change,"Item 5.06 · Change in Shell Company Status")
    for e in after:
        if e["form"] in CANCEL:return finish("listing_event","상장 폐지 또는 등록 종료 후속 서류",e,e["form"])
        if e["form"].startswith("8-K") and "2.01" in e["items"]:
            text=blocks(cache,e,fetch)
            found=adverse(text)
            return finish(found[0] if found else "closing_or_shell_status_event","자산 취득·처분 완료 관련 신고",e,found[1] if found else ", ".join(sorted(e["items"])))
    src=blocks(cache,anchor,fetch and not existing)
    if not src:return finish("source_unavailable","최신 정기·등록 공시 원문 확보 대기")
    proof=state_quotes(src,i.get("name",""))
    for name,v in proof.items():row[name+"_quote"]=v
    initial=adverse(src)
    for e in after:
        if e["form"] in PENDING:return finish("combination_filing","합병 거래·주주 의결 관련 후속 서류",e,e["form"])
        relevant=e["form"] in {"10-Q/A","10-K/A","20-F/A","40-F/A","6-K","DEF 14A","DEFA14A"} or (e["form"].startswith("8-K") and e["items"] & FLAGS)
        if not relevant:continue
        text=blocks(cache,e,fetch)
        if not text:
            row["open_documents"]+=1
            if not row["event_source"]:row.update(event_source=e["url"],event_date=e["filed"])
            continue
        findings=adverse(text)
        if findings:return finish(findings[0],"기준일 이후 중요 공시에서 상태 변화를 확인",e,findings[1])
    if initial:
        reasons={"combination_agreed":"최신 공시에 체결된 합병 계약 기재","letter_of_intent":"합병 후보와 의향서 체결 공시",
                 "agreement_terminated_review":"합병 계약 종료 공시, 현재 탐색 재개 여부 별도 확인",
                 "combination_completed":"사업 결합 종결일 공시","liquidation":"청산·전체 환매 결정 공시"}
        return finish(initial[0],reasons[initial[0]],anchor,initial[1])
    if existing:return finish("redemption_class","환매 대상 보통주 장부의 FIN.SPAC 분류 적용")
    if row["open_documents"]:return finish("later_filing_pending","기준일 이후 중요 공시 원문 추가 확인 필요")
    if (today-date.fromisoformat(anchor["filed"])).days>165:return finish("old_evidence","공시 기준일이 오래되어 현재 탐색 상태 추가 확인 필요")
    if len(proof)!=3:
        required={"identity":"쉘 설립 목적","operations":"영업 미개시","search":"당기 인수 대상 탐색"}
        missing="·".join(label for key,label in required.items() if key not in proof)
        return finish("inconclusive",missing+" 원문 근거 부족")
    return finish("search","합병 전 탐색 근거와 후속 제출 내역 확인")


def build(data,cache,fetch=False,today=None):
    today=today or date.today()
    universe={r["cik"] for r in _csv(data/"universe.csv") if r["cik"]}
    prior={r["cik"] for r in spac_peers.eligible(data,today,apply_terminations=False).values()}
    with open_store(data) as db:
        profiles=[dict(i) for i in db.execute("SELECT cik,ticker,name,checked FROM issuers WHERE sic='6770' ORDER BY ticker") if i["cik"] in universe]
    audits=[review(i,cache,prior,today,fetch) for i in profiles]
    roles=[]
    for r in audits:
        if r["status"]!="search":continue
        match=ACTUAL_SEARCH.search(r["search_quote"])
        unselected=match and re.search(r"\bnot\b",match.group(),re.I)
        stage="인수 대상 미선정" if unselected else "인수 대상 탐색"
        detail=("발행사는 영업을 개시하지 않았고 특정 인수 대상을 정하지 않았다고 공시했다." if unselected else
                "발행사는 영업을 개시하지 않았으며 사업 결합 후보의 탐색 또는 평가를 당기 활동으로 공시했다.")
        roles.append(dict(ticker=r["ticker"],cik=r["cik"],code="FIN.VEH.SEARCH",stage=stage,scope="company",
                          date=r["date"],source=r["source"],quote=r["search_quote"],detail=detail))
    _write_csv(data/"shell_roles.csv",ROLE_FIELDS,roles)
    _write_csv(data/"shell_review.csv",REVIEW_FIELDS,audits)
    # Retain the dated public event after a merger changes the Nasdaq ticker or SEC SIC.
    exit_path=data/"shell_exits.csv"
    exits={(r["cik"],r["event_source"]):r for r in _csv(exit_path)} if exit_path.exists() else {}
    for r in audits:
        if r["status"] in spac_peers.TERMINAL and r["event_source"] and r["event_quote"]:
            exits[r["cik"],r["event_source"]]={k:r[k] for k in EXIT_FIELDS}
    _write_csv(exit_path,EXIT_FIELDS,sorted(exits.values(),key=lambda r:(r["event_date"],r["cik"])))
    print(dict(sic6770=len(audits),new_roles=len(roles),states=dict(Counter(r["status"] for r in audits))),flush=True)
    return audits


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data",type=Path,default=ROOT/"data");p.add_argument("--cache",type=Path,default=ROOT/".cache"/"filing-research")
    p.add_argument("--fetch",action="store_true",help="Cache missing recent material filings, including redemption-class issuers' status changes")
    a=p.parse_args();build(a.data,a.cache,a.fetch)
