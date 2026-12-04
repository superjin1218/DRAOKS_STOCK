"""Resolve remaining product markets from local SEC passages with the configured Codex OAuth worker."""
import argparse
import csv
import hashlib
import json
import re
import sqlite3
import sys
from collections import Counter,defaultdict,deque
from concurrent.futures import FIRST_COMPLETED,ThreadPoolExecutor,wait
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from codex_bridge import run_agent
from market_data import _csv,_write_csv
from industry_analysis import issuer_reviews
from filing_window import bounds
from tools.review_listed_businesses import FIELDS

TAX_FIELDS="code parent name_ko name_en definition inclusion exclusion examples basis".split()
STAGES={"sale":"제품 판매","service":"서비스 운영","manufacture":"제품 제조","distribution":"제품 유통",
        "license":"라이선스 제공","develop":"개발 단계","lease":"시설·장비 임대"}
PARENTS={"FIN","FIN.INS","FIN.BANK","FIN.PAY","FIN.MGMT","FIN.BROKER","CONS","CONS.RETAIL","CONS.FOOD","CONS.HOSP",
         "CONS.EDU","CONS.GOODS","IND","IND.LOG","IND.AERO","IND.AUTO","IND.BUILD","IND.GRID","ENER","REAL","REAL.REIT",
         "MEDIA","MAT","MAT.CHEM","TEL","TECH","TECH.NET","SOFT","SOFT.APP","HEALTH","HEALTH.DEV","HEALTH.CARE","SEMI","SEMI.DES"}
AVOID=re.compile(r"\b(?:employee benefits|our competitors|we may|we intend|we plan|if we|internal control|going concern|we previously|we ceased|we sold our|we discontinued|business combination|blank check company|forward.looking|financial statements)\b",re.I)
GENERIC={"software","financial services","consulting","technology","products","industrial products","biotechnology","pharmaceuticals","commercial banking","medical devices","online platform","retail","services","consumer products"}
COMMON_WORDS=set("the and for with from other company service product solution technology provider business system integrated platform market related operation offering commercial development manufacture manufacturing management specialized".split())


def product_words(text):
    words=(w[:-1] if len(w)>4 and w.endswith("s") else w for w in re.findall(r"[a-z0-9]+",text.lower()))
    return {w for w in words if len(w)>=3 and w not in COMMON_WORDS}


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def passages(data,roster):
    db=sqlite3.connect((data/"filing_research.sqlite3").resolve().as_uri()+"?mode=ro",uri=True)
    docs=defaultdict(list)
    for cik,url,filed,quote,section in db.execute("""SELECT e.cik,e.source_url,f.filed,e.quote,e.section FROM filing_evidence e
        JOIN filings f USING(accession) WHERE f.active=1 AND f.filed BETWEEN ? AND ? AND category='business_description'
        ORDER BY f.filed DESC, CASE WHEN e.section LIKE 'Item 1 %' OR e.section LIKE 'Item 4 %' THEN 0 ELSE 1 END, length(e.quote) DESC""",bounds()):
        if cik not in roster or AVOID.search(quote) or len(quote)>700 or len(docs[cik])>=6:continue
        if not any(r["quote"]==quote for r in docs[cik]):docs[cik].append(dict(source=url,date=filed,quote=quote))
    db.close()
    return docs


def propose(batch,terms):
    descriptions={c:{"name":name,"filing_sentences":[r["quote"] for r in sources]} for c,name,sources in batch}
    task="""각 발행사가 직접 공급하는 세부 제품 또는 서비스의 산업을 SEC 원문만으로 분류하세요. 아래 발췌에 적힌 사실만 사용하세요.
고객·공급자·인수 대상의 제품, 과거 매각, 목표 산업, 회사 내부용 도구, 연구계획은 상업 사업으로 분류하지 마세요.
최대 2개 역할. 누구에게 무엇을 제공하는지 특정되지 않으면 생략하세요. 적응증만 언급한 제약회사와 기업인수목적회사는 이 작업에서 생략하세요.
각 결과는 [발행사식별번호, 0부터 시작하는 근거문장번호, 원문 안의 연속된 직접 사업 설명 영문 그대로 20~240자, 기존 코드 또는 부모코드,
제품·서비스 산업명 한국어, 동일 산업명 영어, 행위] 형식. 행위는 sale/service/manufacture/distribution/license/develop/lease 중 선택.
기존 코드의 정의와 정확히 같은 제품만 해당 코드를 쓰고, 새 분야면 가장 가까운 부모 코드와 명칭을 쓰세요.
새 명칭은 타사와 공유 가능한 제품·서비스여야 하며 회사명, 브랜드명, 포괄 업종명은 제외하세요.
결과는 {"rows":[...]} 한 객체. 행을 생략한 회사는 검토 보류로 처리됩니다.
"""
    return run_agent("공시 사업 역할 분류",task+json.dumps({"markets":terms,"issuers":descriptions},ensure_ascii=False),live=False,timeout=300)


def accepted(batch,answer,terms):
    companies={c:(name,sources) for c,name,sources in batch}
    result=defaultdict(list)
    if not isinstance(answer.get("rows"),list):raise ValueError("분류 응답에서 rows 배열을 확인할 수 없습니다.")
    for row in answer["rows"]:
        if not isinstance(row,list) or len(row)!=7:continue
        cik,i,quote,base,ko,en,action=row
        if not isinstance(cik,str) or cik not in companies or type(i)!=int:continue
        if not all(isinstance(s,str) for s in (quote,base,ko,en,action)):continue
        name,sources=companies[cik]
        if not 0<=i<len(sources) or not 20<=len(quote)<=250 or quote not in sources[i]["quote"]:continue
        if base not in terms or action not in STAGES or not 3<=len(ko)<=65 or not re.search("[가-힣]",ko):continue
        if not 4<=len(en)<=95 or not re.fullmatch(r"[A-Za-z0-9 &'()/.,+–‐-]+",en) or en.casefold() in GENERIC:continue
        statement=sources[i]["quote"]
        company_token=next(iter(re.findall(r"[A-Za-z0-9][A-Za-z0-9-]{3,}",name)),"")
        named=bool(company_token and re.search(r"\b"+re.escape(company_token)+r"\b",statement,re.I))
        if not named and not re.search(r"\b(?:we|our|the company|provid(?:er|es)|specializ\w*|manufacturer|operat(?:or|es))\b",statement,re.I):continue
        if not re.search(r"\b(?:provid\w*|offer\w*|sell\w*|operat\w*|manufactur\w*|design\w*|develop\w*|produc\w*|market\w*|suppl\w*|own\w*|leas\w*|manag\w*|speciali\w*|distribut\w*|retailer|invest\w*|underwrit\w*|franchis\w*|licens\w*|revenue\w*|sales)\b",statement,re.I):continue
        created=base in PARENTS
        code=base+".P"+digest(re.sub(r"[^a-z0-9]","",en.casefold()))[:12].upper() if created else base
        result[cik].append(dict(code=code,name_ko=ko if created else terms[base],name_en=en,parent=base if created else "",
                           stage=STAGES[action],detail=ko,scope="project" if action=="develop" else "segment",**sources[i]))
    return result


def build(data,graph,batch_size,concurrency,max_batches):
    roster={r["cik"]:r for r in reversed(_csv(data/"universe.csv")) if r["cik"]}
    broad={r["cik"]:r["industry"] for r in _csv(data/"nasdaq_industries.csv")}
    verified={k for k,r in issuer_reviews(graph,data).items() if r["state"]=="verified"}
    with sqlite3.connect(graph) as db:
        catalog={code:(ko,en) for code,ko,en in db.execute("SELECT code,name_ko,name_en FROM rg_taxonomy") if not code.startswith(("SIC","NQ"))}
    docs=passages(data,roster)
    db=sqlite3.connect(data/"codex_classifications.sqlite3",timeout=60)
    db.execute("CREATE TABLE IF NOT EXISTS decisions(cik TEXT PRIMARY KEY, fingerprint TEXT, details TEXT)")
    seen={k:(fp,json.loads(s)) for k,fp,s in db.execute("SELECT * FROM decisions")}
    extra=defaultdict(list)
    start,end=bounds()
    for r in _csv(data/"issuer_product_passages.csv"):
        if r["cik"] in roster and start<=r["date"]<=end:extra[r["cik"]].append({k:r[k] for k in ("source","date","quote")})
    for c,rows in extra.items():
        base=docs[c]
        original=digest(json.dumps(base,ensure_ascii=False))
        if c in verified and c in seen and seen[c][0]==original:continue
        passages_by_text={}
        for r in rows+base:passages_by_text.setdefault(r["quote"],r)
        docs[c]=list(passages_by_text.values())[:8]
    fingerprints={k:digest(json.dumps(v,ensure_ascii=False)) for k,v in docs.items()}
    targets=sorted((c for c,v in docs.items() if v and (c not in verified or c in seen) and seen.get(c,(None,))[0]!=fingerprints[c]),
                   key=lambda c:(bool(re.search("biotechnology|pharmaceutical|medical|semiconductor|prepackaged software",broad.get(c,""),re.I)),broad.get(c,"~"),c))
    batches=[[(c,roster[c]["name"],docs[c]) for c in targets[i:i+batch_size]] for i in range(0,len(targets),batch_size)]
    if max_batches:batches=batches[:max_batches]
    words={k:product_words(en) for k,(_,en) in catalog.items() if k.count(".")>=2}
    frequency=Counter(w for label in words.values() for w in label)
    def run(batch):
        choices=PARENTS.intersection(catalog)
        for _,_,rows in batch:
            source_words=product_words(" ".join(r["quote"] for r in rows))
            ranking=[]
            for code,label in words.items():
                hits=label & source_words
                if hits:
                    ranking.append((len(hits)/len(label),sum(1/frequency[w] for w in hits),code))
            choices.update(code for _,_,code in sorted(ranking,reverse=True)[:16])
        terms={k:catalog[k][0] for k in sorted(choices)}
        return batch,accepted(batch,propose(batch,terms),terms)
    def publish():
        tax={};roles=[]
        for c,(fp,items) in sorted(seen.items()):
            if c not in roster or fp!=fingerprints.get(c):continue
            for r in items:
                if r["parent"]:tax[r["code"]]=dict(code=r["code"],parent=r["parent"],name_ko=r["name_ko"],name_en=r["name_en"],definition=r["name_ko"]+" 제품·서비스 공급",
                    inclusion="발행사가 이 제품 또는 서비스를 외부에 직접 제공하거나 개발함을 공시",exclusion="고객 사업, 내부 사용, 원재료 구매",examples=r["name_ko"],basis="발행사 SEC 사업 설명")
                roles.append({**r,"ticker":roster[c]["ticker"],"cik":c})
        _write_csv(data/"codex_taxonomy.csv",TAX_FIELDS,tax.values())
        _write_csv(data/"codex_roles.csv",FIELDS,({f:r[f] for f in FIELDS} for r in roles))
    publish()
    print("source-bound OAuth review:",len(targets),"remaining issuers,",len(batches),"batches",flush=True)
    completed=0
    target=sum(map(len,batches))
    pending=deque(batches)
    try:
        # Persist each completed response while the other worker is still running.
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            active={}
            failure=None
            while pending or active:
                while not failure and pending and len(active)<concurrency:
                    batch=pending.popleft()
                    active[pool.submit(run,batch)]=batch
                if not active:break
                finished,_=wait(active,return_when=FIRST_COMPLETED)
                for future in finished:
                    batch=active.pop(future)
                    try:batch,records=future.result()
                    except (RuntimeError,OSError,ValueError,TimeoutError) as exc:
                        if len(batch)>4 and (isinstance(exc,(ValueError,TimeoutError)) or
                                any(reason in str(exc) for reason in ("시간이 초과","자료 형식","JSON 객체"))):
                            half=len(batch)//2
                            pending.extendleft((batch[half:],batch[:half]))
                            print("retrying smaller filing batches after",type(exc).__name__,flush=True)
                            continue
                        failure=exc
                        continue
                    with db:
                        for c,_,_ in batch:
                            seen[c]=(fingerprints[c],records[c])
                            db.execute("INSERT OR REPLACE INTO decisions VALUES(?,?,?)",(c,fingerprints[c],json.dumps(records[c],ensure_ascii=False)))
                    completed+=len(batch)
                publish()
                print("reviewed",completed,"of",target,"this run;",len(seen),"issuer decisions;",sum(bool(r) for _,r in seen.values()),"with proposals",flush=True)
            if failure:raise failure
    finally:db.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"data")
    parser.add_argument("--graph",type=Path,default=ROOT/".local"/"folio.sqlite3")
    parser.add_argument("--batch-size",type=int,default=20)
    parser.add_argument("--workers",type=int,choices=[1,2],default=2)
    parser.add_argument("--max-batches",type=int)
    args=parser.parse_args()
    build(args.data,args.graph,max(1,min(args.batch_size,30)),args.workers,args.max_batches)
