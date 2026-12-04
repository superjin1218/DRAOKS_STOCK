"""Build dated evidence packets and validate Codex selections before publication."""
import json
import hashlib
import re
from contextlib import closing
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup

import codex_bridge
import industry_roles
import indicators
import guidance
import market_data as market
from flow_market import LABELS, NY

SKILL = Path(__file__).parent/"skills"/"drakos-flow-picks"/"SKILL.md"
MODEL = "gpt-6-luna"
SIP_URL = "https://docs.alpaca.markets/us/docs/market-data-faq"


@lru_cache(maxsize=2048)
def series_evidence(data, sid, day, revision=None):
    if not (data/"indicator_history.sqlite3").is_file():
        return []
    result=[]
    with closing(indicators.store(data)) as db:
        for r in db.execute("SELECT * FROM obs WHERE id=? AND date<? ORDER BY date DESC,contract LIMIT 90",(sid,day)):
            info=indicators.unpack(r)
            # Period-end dates on revised macro series are not publication dates.
            published=str(info.get("vintage") or info.get("published") or (info["date"] if info.get("contract") else ""))
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}",published) or published>=day or not info.get("url"):
                continue
            result.append(dict(label=indicators.CATALOG[sid]["name"],date=published,url=info["url"],
                               value={k:info[k] for k in ("date","contract","value","delivery","expiry","iv","basis") if k in info}))
            if len(result)==3:
                break
    return result


def public_excerpt(ref, cutoff, filing_dates=None):
    """Accept a public claim only when its original page carries matching text and a publication timestamp."""
    url=str(ref.get("url",""))
    u=urlsplit(url)
    domains={"www.sec.gov","www.cboe.com","www.cmegroup.com","www.federalreserve.gov","www.nasdaq.com",
             "www.reddit.com","www.bls.gov","www.eia.gov","www.bea.gov","x.com","twitter.com"}
    if u.scheme!="https" or u.netloc not in domains or len(url)>1500:
        return None
    quote=" ".join(str(ref.get("quote","")).split())
    if not 12<=len(quote)<=450:
        return None
    x_id=re.fullmatch(r"/\w+/status/(\d{8,21})/?",u.path) if u.netloc in ("x.com","twitter.com") else None
    target="https://publish.twitter.com/oembed" if x_id else url
    with requests.get(target,params={"url":url,"omit_script":"true"} if x_id else None,stream=True,
                      allow_redirects=False,timeout=(3,6),headers={"User-Agent":"DRAKOS personal equity research"}) as res:
        if res.status_code!=200:
            return None
        raw=bytearray()
        for chunk in res.iter_content(32768):
            raw.extend(chunk)
            if len(raw)>1_500_000:
                return None
    if x_id:
        soup=BeautifulSoup(json.loads(raw)["html"],"html.parser")
        stamp=datetime.fromtimestamp(((int(x_id[1])>>22)+1288834974657)/1000,timezone.utc)
    else:
        soup=BeautifulSoup(bytes(raw),"html.parser")
        meta=soup.select_one('meta[property="article:published_time"],meta[itemprop="datePublished"],time[itemprop="datePublished"]')
        raw_date=(meta.get("content") or meta.get("datetime")) if meta else None
        if not raw_date:
            match=re.search(r'"datePublished"\s*:\s*"(\d{4}-\d{2}-\d{2}[^"]*)"',bytes(raw).decode("utf8","replace"))
            raw_date=match[1] if match else None
        if not raw_date and u.netloc=="www.sec.gov" and filing_dates:
            accession=re.match(r"/Archives/edgar/data/(\d+)/(\d{18})/",u.path,re.I)
            if accession:
                raw_date=filing_dates.get((accession[1],accession[2]))
        if not raw_date and u.netloc=="www.reddit.com":
            post=soup.select_one("shreddit-post[created-timestamp][id]")
            post_id=re.search(r"/comments/([a-z0-9]+)(?:/|$)",u.path)
            if post is not None and post_id and post.get("id")=="t3_"+post_id[1]:
                raw_date=post.get("created-timestamp")
        if not raw_date:
            return None
        stamp=datetime.fromisoformat(raw_date.replace("Z","+00:00"))
        if stamp.tzinfo is None:
            if stamp.date()>=cutoff.astimezone(NY).date():
                return None
            stamp=stamp.replace(tzinfo=NY)
    if stamp>cutoff or quote.casefold() not in " ".join(soup.get_text(" ",strip=True).split()).casefold():
        return None
    return dict(label=str(ref.get("label","공개 원문"))[:70],date=stamp.isoformat(),url=url,value=quote)


def enrich(packets,period,cutoff,stop,cache,data=None,question="",lookup=True):
    """Look up missing catalysts, derivatives and social evidence once per dated candidate group."""
    import flow_sources
    import hashlib
    directory=cache/hashlib.sha256((cutoff+question).encode()).hexdigest()
    files={p["ticker"]:directory/("t-"+p["ticker"]+".z") for p in packets}
    results={s:flow_sources.read(f) for s,f in files.items() if f.is_file()}
    by_sector={}
    for p in packets:
        by_sector.setdefault(p["sector"],[]).append(p["ticker"])
    for group in by_sector.values():
        if all(s in results for s in group):
            continue
        legacy={}
        found=False
        for old_period in LABELS:
            signature=json.dumps([old_period,cutoff,group]).encode()
            path=cache/(hashlib.sha256(signature).hexdigest()+".z")
            if path.is_file():
                found=True
                for s,items in flow_sources.read(path).items():
                    saved=legacy.setdefault(s,[])
                    saved.extend(e for e in items if e not in saved)
        if found:
            for s in group:
                if s not in results:
                    results[s]=legacy.get(s,[])
                    flow_sources.save(files[s],results[s])
    tickers={p["ticker"]:p["name"] for p in packets if p["ticker"] not in results}
    if tickers and lookup:
        task=(f"확인할 질문 {question}. 미국 주식 {tickers} · 공개시각 {cutoff}까지 최근 1년, 단기 촉매 포함. 웹검색으로 후보의 산업·기술, 실적 가이던스, "
              "옵션·선물 움직임, Reddit 및 X 관심도를 찾아라. Cboe/CME, SEC, Nasdaq, 정부기관, Reddit·X 원문만 사용한다. "
              "이미 보유한 시세·재무 수치를 반복 조사하지 말고, 판단을 바꿀 만한 누락 촉매에 집중하라. "
              "공개일을 확인할 수 있는 원문에서 각 후보의 핵심 사실과 영문 연속 인용 12~220자, URL을 제공하라. "
              'JSON {"sources":[{"ticker":"","label":"","quote":"","url":""}]} 없으면 빈 배열.')
        try:
            raw=codex_bridge.run_agent("공개 원문 조사 담당",task,live=True,model=MODEL)
        except (RuntimeError,OSError):
            for p in packets:
                if p["ticker"] in tickers:
                    p["lookup_status"]="공개 원문 추가 조회 실패 · 제공된 자료로만 선정"
            # A failed lookup must neither clear cached evidence nor become a negative cache entry.
            raw={}
            tickers={}
        filing_dates={}
        if data is not None:
            for p in packets:
                cik=p.get("cik")
                if cik and cik.isdigit():
                    filing_dates[p["ticker"]]={(cik,f["accession"].replace("-","")):f["date"] for f in
                        market._read_json(data/cik/"metadata.json").get("filings",[]) if f.get("date") and f.get("accession")}
        for ref in (raw.get("sources") or [])[:3*len(tickers)]:
            if stop.is_set():
                raise InterruptedError()
            if not isinstance(ref,dict) or ref.get("ticker") not in tickers:
                continue
            try:
                evidence=public_excerpt(ref,datetime.fromisoformat(cutoff),filing_dates.get(ref["ticker"]))
            except (ValueError,OSError,KeyError,OverflowError):
                continue
            if evidence:
                results.setdefault(ref["ticker"],[]).append(evidence)
                key=hashlib.sha256(json.dumps(evidence,sort_keys=True).encode()).hexdigest()
                flow_sources.save(cache/"verified"/ref["ticker"]/(key+".z"),evidence)
        for symbol in tickers:
            flow_sources.save(files[symbol],results.get(symbol,[]))
    added=0
    for p in packets:
        items=list(results.get(p["ticker"],[]))
        for path in sorted((cache/"verified"/p["ticker"]).glob("*.z")):
            item=flow_sources.read(path)
            age=datetime.fromisoformat(cutoff)-datetime.fromisoformat(item["date"])
            if 0<=age.total_seconds()<=365*86400:
                items.append(item)
        for item in items:
            if item not in p["evidence"].values():
                p["evidence"][p["ticker"]+"/"+str(len(p["evidence"]))]=item
                added+=1
    return added


METRICS=("current","base","pct","delta","ret","relative","sector_relative","share_change","rising_days","volatility","drawdown")


def packet(data, row, window, source):
    ticker, cik = row["ticker"], row["cik"]
    day = window["cutoff"][:10]
    url = SIP_URL if source=="SIP" else f"https://finance.yahoo.com/quote/{ticker}/history/"
    evidence = [dict(label="시세·거래대금", date=window["cutoff"], url=url,
                     value={k:row.get(k) for k in METRICS})]
    for r in industry_roles.by_issuer(data).get(cik, ()):
        if r["code"]==row["code"] and r["date"]<day:
            evidence.append(dict(label="사업·기술·산업", date=r["date"],url=r["source"],value=r["quote"][:500]))
            break
    if cik and cik.isdigit():
        folder = data/cik
        # Filing date without an acceptance time is conservatively eligible from the next day.
        facts = market._csv(folder/"facts.csv")
        for metric in ("revenue","operating_income","income","cash_income","cash","equity","shares"):
            latest = {}
            for f in facts:
                if f["metric"]==metric and f.get("filed","") and f["filed"]<day and f.get("source"):
                    key = (f.get("end",""), f.get("start",""))
                    if key not in latest or f["filed"]>latest[key]["filed"]:
                        latest[key]=f
            for key in sorted(latest,reverse=True)[:3]:
                f = latest[key]
                evidence.append(dict(label=metric,date=f["filed"],url=f["source"],
                                     value={k:f.get(k) for k in ("start","end","value","currency")}))
        filings = market._read_json(folder/"insider_filings.json")
        for f in sorted(filings.values(),key=lambda x:x.get("filed",""),reverse=True):
            if not f.get("filed") or f["filed"]>=day:
                continue
            for r in f.get("rows",[]):
                if r.get("code") in ("P","S") and r.get("source"):
                    evidence.append(dict(label="Form 4 "+r["code"],date=f["filed"],url=r["source"],
                                         value={k:r.get(k) for k in ("date","owner","role","amount")}))
            if sum(e["label"].startswith("Form 4") for e in evidence)>=5:
                break
        for r in guidance.read(ticker,folder):
            filed=r.get("announced") or r.get("filed") or r.get("date")
            url=r.get("source") or r.get("url")
            if filed and filed<day and url:
                evidence.append(dict(label="경영진 가이던스",date=filed,url=url,value=r))
        consensus=market._read_json(data/"consensus"/(ticker+".json"))
        checked=consensus.get("checked_epoch")
        if checked and checked<=datetime.fromisoformat(window["cutoff"]).timestamp():
            for r in consensus.get("rows",[])[:4]:
                if r.get("source") or r.get("url"):
                    evidence.append(dict(label="시장 컨센서스",date=consensus["checked"],
                                         url=r.get("source") or r["url"],value=r))
    profiles=indicators.exposure_groups(ticker,data,[{"code":row["code"],"label":row["sector"]}],row["name"])
    relevant=dict.fromkeys(["long","usd","spread","vx","vxopt"]+
                           [sid for key,_,_ in profiles for sid in indicators.PROFILES[key]["series"].split()[:8]])
    store=data/"indicator_history.sqlite3"
    revision=[]
    for f in (store,store.with_name(store.name+"-wal")):
        try:
            revision.append(f.stat().st_mtime_ns)
        except FileNotFoundError:
            revision.append(0)
    for sid in relevant:
        if sid in indicators.CATALOG:
            evidence.extend(series_evidence(data,sid,day,tuple(revision)))
    return dict(ticker=ticker, name=row["name"], sector=row["sector"],cik=cik,
                evidence={f"{ticker}/{i}":e for i,e in enumerate(evidence)})


def sector_packets(data, rows, window, source, cache, stop):
    packets=[packet(data,r,window,source) for r in rows]
    enrich(packets,"",window["cutoff"],stop,cache,data,lookup=False)
    return packets


def resolve_tie(picks, question, packets, period, cutoff, scope, stop, cache, data):
    if not question or len(picks)<2 or cache is None:
        return picks
    pair={p["ticker"] for p in picks[:2]}
    finalists=[p for p in packets if p["ticker"] in pair]
    try:
        if enrich(finalists,period,cutoff,stop,cache,data,question=str(question)[:300]):
            return select(packets,period,cutoff,len(picks),scope,stop)
    except InterruptedError:
        raise
    except (RuntimeError,OSError,ValueError,KeyError,TypeError):
        pass  # Keep the validated initial ranking when optional corroboration fails.
    for p in picks[:2]:
        p["gaps"]=" · ".join(filter(None,[p["gaps"],"추가 조사 미확인: "+str(question)[:300]]))
    return picks


def validate(payload, packets, count):
    candidates = {p["ticker"]:p for p in packets}
    picks = payload.get("picks")
    if not isinstance(picks,list) or len(picks)!=count:
        raise ValueError("Codex 선정 수가 후보 수와 일치하지 않습니다.")
    result, seen = [], set()
    for p in picks:
        if not isinstance(p,dict):
            raise ValueError("Codex 선정 형식을 확인하세요.")
        symbol = p.get("ticker")
        if symbol not in candidates or symbol in seen:
            raise ValueError("Codex 응답에 중복 또는 후보 밖의 티커가 있습니다.")
        candidate = candidates[symbol]
        fields = ("reason","comparison","risk")
        if any(not isinstance(p.get(k),str) or not p[k].strip() for k in fields):
            raise ValueError("선정 이유·후보 비교·위험이 필요합니다.")
        refs = p.get("refs")
        if not isinstance(refs,list) or not refs or any(not isinstance(i,str) or i not in candidate["evidence"] for i in refs):
            raise ValueError("검증 가능한 후보별 근거가 필요합니다.")
        seen.add(symbol)
        result.append(dict(ticker=symbol,name=candidate["name"], **{k:p[k] for k in fields},
                           sources=[candidate["evidence"][i] for i in dict.fromkeys(refs)],
                           gaps=str(p.get("gaps",""))))
    return result


def select(packets, period, cutoff, count, scope, stop, cache=None, data=None):
    """All candidates participate; reduce bounded groups until the final comparison fits."""
    if stop.is_set():
        raise InterruptedError()
    if len(packets)>16:
        finalists = []
        for i in range(0,len(packets),16):
            group = packets[i:i+16]
            picks = select(group,period,cutoff,min(count,len(group)),scope,stop)
            winners = {p["ticker"] for p in picks}
            finalists.extend(p for p in group if p["ticker"] in winners)
        return select(finalists,period,cutoff,count,scope,stop,cache,data)
    presented=[{**p,"evidence":list(p["evidence"].values())} for p in packets]
    task = (SKILL.read_text(encoding="utf8")+f"\n범위 {scope}, 관측기간 {LABELS[period]}, 공개 마감 {cutoff}. "
            f"제공한 증거로 {count}명을 순서대로 선정하세요. 수급 금액 단위 USD, 상대 수익률 단위 %p. "
            "현재와 기준은 일평균(장중에는 같은 시각 누계), ret은 기간 수익률입니다. "
            "각 refs는 그 종목 evidence 배열의 0부터 시작하는 정수 위치입니다. 근거에 없는 사실이나 수치를 쓰지 마세요.\n"
            +json.dumps(presented,ensure_ascii=False,separators=(",",":")))
    item=pick_schema("integer")
    labels={p["ticker"]:list(p["evidence"]) for p in packets}
    item["properties"]["ticker"]["enum"]=list(labels)
    payload=codex_bridge.run_agent("퀀트·주식·매크로 종목선정 전문가",task,live=False,model=MODEL,
                                   output_schema=object_schema({"picks":array_schema(item),"review_question":{"type":"string"}}))
    for p in payload.get("picks",[]):
        keys=labels.get(p.get("ticker"),[])
        ids=p.get("refs",[])
        if any(type(i) is not int or not 0<=i<len(keys) for i in ids):
            raise ValueError("후보별 근거 번호가 범위를 벗어났습니다.")
        p["refs"]=[keys[i] for i in ids]
    ranked=validate(payload,packets,count)
    return resolve_tie(ranked,payload.get("review_question"),packets,period,cutoff,scope,stop,cache,data)


def object_schema(fields):
    return {"type":"object","properties":fields,"required":list(fields),"additionalProperties":False}


def array_schema(item):
    return {"type":"array","items":item}


def pick_schema(ref_type):
    return object_schema({**{k:{"type":"string"} for k in ("ticker","reason","comparison","risk","gaps")},
                          "refs":array_schema({"type":ref_type})})


def select_batch(data, tasks, cutoff, source, cache, stop, prepared=None):
    """One evidence lookup and decision for several small sectors/horizons at the same cutoff."""
    if stop.is_set():
        raise InterruptedError()
    packets, inputs, rows_by_key = dict(prepared or {}), {}, {}
    for (code,period), rows in tasks.items():
        rows_by_key[code,period]={r["ticker"]:r for r in rows}
        scope=inputs.setdefault(code,{"name":rows[0]["sector"],"periods":{}})
        stats=scope["periods"][period]={}
        for r in rows:
            ticker=r["ticker"]
            if ticker not in packets:
                packets[ticker]=packet(data,r,{"cutoff":cutoff},source)
            stats[ticker]={k:r.get(k) for k in METRICS}
    if prepared is None:
        enrich(list(packets.values()),"",cutoff,stop,cache,data,lookup=False)
    facts={}
    documents={}
    shared=[]
    evidence_ids={}
    for ticker,p in packets.items():
        records=list(p["evidence"].values())
        ids=[0]
        for r in records[1:]:
            # Repeated filings and macro observations share a prompt entry; original sources stay in the audit record.
            doc=documents.setdefault(r["url"],len(documents))
            item=[r["label"],r["date"],doc,r["value"]]
            signature=json.dumps(item,ensure_ascii=False,sort_keys=True)
            if signature not in evidence_ids:
                shared.append(item)
                evidence_ids[signature]=len(shared)
            ids.append(evidence_ids[signature])
        facts[ticker]=ids
    entry=object_schema({"review_question":{"type":"string"},"code":{"type":"string","enum":list(inputs)},
                         "periods":array_schema({"type":"string","enum":list(dict.fromkeys(p for _,p in tasks))}),
                         "picks":array_schema(pick_schema("integer"))})
    instruction=(SKILL.read_text(encoding="utf8")+f"\n공개 마감 {cutoff}. 섹터와 기간별로 해당 표에 포함된 종목 중 최대 3개를 선정한다. "
        "모든 요청된 code와 period를 한 번씩 반환한다. 각 기간을 독립적으로 검토하고 순위와 선정 이유가 모두 같을 때만 "
        "periods에 여러 기간을 묶는다. 같은 이유를 묶을 때 특정 기간 수치를 다른 기간에 귀속하지 않는다. 단독 후보는 단독임을 명시한다. "
        "reason·comparison·risk는 각각 핵심 수치나 비교 근거를 담은 한국어 한 문장. gaps에는 판단에 중요한 미확인 항목 최대 3개만 적는다. "
        "refs에는 facts[티커]에 적힌 허용 자료 번호를 그대로 복사한다. "
        "0은 해당 기간의 종목 수급표다. 자료집 1번부터 [항목, 공개일, 출처 번호, 값]이며 출처 배열은 0부터 시작한다. "
        "current/base/delta는 USD, pct/ret은 %, relative와 sector_relative는 시장·섹터 대비 %p다. "
        "거래량 급증과 주가가 반대로 움직이면 명시하고, 기업·파생·소셜 주장은 검증된 해당 원문만 인용한다.\n")
    answer=codex_bridge.run_agent("세부 섹터별 퀀트·매크로 종목 선정",instruction+
              json.dumps({"sectors":inputs,"facts":facts,"자료집":dict(enumerate(shared,1)),"출처":list(documents)},ensure_ascii=False,separators=(",",":")),live=False,model=MODEL,
              output_schema=object_schema({"groups":array_schema(entry)}))
    results={}
    invalid=set()
    for group in answer.get("groups",[]):
        for period in group["periods"]:
            key=(group["code"],period)
            if key not in tasks:
                continue
            if key in results:
                invalid.add(key)
                continue
            try:
                pool=[]
                for ticker,r in rows_by_key[key].items():
                    p=packets[ticker]
                    evidence=dict(p["evidence"])
                    evidence[ticker+"/0"]={**evidence[ticker+"/0"],"value":inputs[key[0]]["periods"][period][ticker]}
                    pool.append({**p,"evidence":evidence})
                converted=[{**v,"refs":[f"{v['ticker']}/{facts[v['ticker']].index(idx)}" for idx in v["refs"]]}
                           for v in group["picks"]]
                ranked=validate({"picks":converted},pool,min(3,len(pool)))
                results[key]=resolve_tie(ranked,group.get("review_question"),pool,period,cutoff,inputs[key[0]]["name"],stop,cache,data)
            except (KeyError,ValueError,TypeError):
                invalid.add(key)
    return {k:v for k,v in results.items() if k not in invalid}
