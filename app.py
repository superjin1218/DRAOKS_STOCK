"""DRAKOS, a loopback-only US equity research dashboard."""
import csv
import io
import json
import logging
import sqlite3
import time
import zipfile
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

import market_data as market
import forecast
import indicators
import research
from consensus import ConsensusQueue, AUDIT_FIELDS, audit as consensus_audit
from filing_research import open_store
from collector import Collection
from price_queue import PriceQueue
from report_jobs import ReportService
from report_routes import install_routes
from flow_runs import FlowRuns, install as install_flow_routes
from insider_flows import Board as InsiderBoard, install as install_insider_routes

ROOT = Path(__file__).resolve().parent
MAX_UPLOAD = 4 * 1024 * 1024


class Question(BaseModel):
    question: str = Field(min_length=1,max_length=4000)


def download_csv(rows, name, fields):
    out=io.StringIO(newline="")
    writer=csv.DictWriter(out,fields,extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        record={}
        for key in fields:
            value=row.get(key,"")
            if isinstance(value,(dict,list)):
                value=json.dumps(value,ensure_ascii=False)
            if isinstance(value,str) and value.lstrip().startswith(("=","+","-","@")):
                value="'"+value
            record[key]=value
        writer.writerow(record)
    return Response(out.getvalue().encode("utf-8-sig"),media_type="text/csv",
                    headers={"Content-Disposition":f'attachment; filename="{name}"'})


@lru_cache(maxsize=4)
def archived_issuers(path, version):
    with zipfile.ZipFile(path) as archive:
        return frozenset(json.loads(archive.read("manifest.json"))["issuers"])


def create_app(data_dir=None, runtime_dir=None, workers=True):
    data = Path(data_dir or ROOT / "data")
    runtime = Path(runtime_dir or ROOT / ".local")
    catalog = Collection(data,runtime / "folio.sqlite3")
    prices = PriceQueue(data)
    consensus=ConsensusQueue(data)

    def active_securities():
        with catalog.connection() as db:
            return [dict(r) for r in db.execute("SELECT ticker,cik,name,exchange FROM securities WHERE active=1 ORDER BY ticker")]
    reports = ReportService(data,runtime)
    flows = FlowRuns(data,runtime,catalog.db,prices.request)
    insiders = InsiderBoard(data)

    @asynccontextmanager
    async def lifespan(_app):
        catalog.initialize()
        reports.initialize()
        flows.initialize()
        if workers:
            catalog.start()
            prices.start(active_securities)
            consensus.start(active_securities)
            reports.start()
            flows.start()
            insiders.warm()
        try:
            yield
        finally:
            reports.stop.set()
            flows.close()
            consensus.close()
            prices.close()
            catalog.close()
            reports.close()

    app = FastAPI(title="DRAKOS · 미국 기업 리서치",lifespan=lifespan,docs_url=None,redoc_url=None)
    app.state.collection = catalog
    app.state.reports = reports
    app.state.flows = flows
    app.state.insiders = insiders

    @app.middleware("http")
    async def local_requests(request, call_next):
        try:
            host = urlsplit("//"+request.headers.get("host","")).hostname
            origin = request.headers.get("origin")
            trusted_origin = not origin or urlsplit(origin).netloc == request.headers.get("host")
        except ValueError:
            host, trusted_origin = None, False
        if host not in {"127.0.0.1","localhost","::1"}:
            return JSONResponse({"detail":"로컬 주소로 접속해 주세요."},status_code=403)
        if request.url.path.startswith("/api/") and (not trusted_origin or request.headers.get("sec-fetch-site")=="cross-site"):
            return JSONResponse({"detail":"로컬 앱에서 요청해 주세요."},status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["Referrer-Policy"]="no-referrer"
        response.headers["X-Frame-Options"]="DENY"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"]="no-store"
        return response

    def lookup(ticker):
        item = catalog.find(ticker)
        if not item:
            raise HTTPException(404,"검색 목록에 없는 종목입니다.")
        return item

    def request_prices(symbol,force=False):
        prices.request(symbol,force)
        for other in market.companion_tickers(symbol,data):
            prices.request(other,force)

    install_routes(app,reports,lookup)
    install_flow_routes(app,flows)
    install_insider_routes(app,insiders)

    @app.get("/api/health")
    def health():
        return {"app":"drakos"}

    @app.post("/api/shutdown")
    def shutdown():
        server=getattr(app.state,"server",None)
        if server is None:
            raise HTTPException(409,"실행 중인 서버 콘솔에서 종료해 주세요.")
        catalog.stop.set()
        catalog.wake.set()
        server.should_exit=True
        return {"stopping":True}

    @app.get("/api/search")
    def search(q: str = Query("", max_length=160)):
        import industry_roles
        result=catalog.search(q)
        result["industries"]=[]
        if q.strip():
            try:
                result["industries"]=industry_roles.search(q,search_industries(int(time.monotonic()//45)))
            except (OSError,sqlite3.Error) as exc:
                logging.getLogger(__name__).warning("Industry search unavailable: %s",exc)
        return result

    @lru_cache(maxsize=1)
    def search_industries(bucket):
        stored=market._read_json(data/"industry_search.json")
        return stored or research.industry_directory(catalog.db,data)["industries"]

    @app.get("/api/status")
    def status():
        def cached_keys(name):
            path=data/name
            return archived_issuers(path,path.stat().st_mtime_ns) if path.is_file() else set()
        financial=set(cached_keys("financials_10y.zip"))
        financial.update(p.name.split(".")[0] for p in (data/"sec_companyfacts").glob("*.csv.gz"))
        for path in data.glob("*/fundamentals.csv"):
            if path.parent.name not in financial:
                with path.open(encoding="utf-8-sig",newline="") as f:
                    if next(csv.DictReader(f),None):
                        financial.add(path.parent.name)
        with catalog.connection() as conn:
            active_ciks={r[0] for r in conn.execute("SELECT DISTINCT cik FROM securities WHERE active=1 AND cik!=''")}
            graph=conn.execute("SELECT count(DISTINCT issuer) FROM rg_market").fetchone()[0]
            broad=conn.execute("SELECT count(*) FROM rg_baseline").fetchone()[0]
        return {"collection":catalog.status(),"codex":research.codex_status(),
                "coverage":{"financial_issuers":len(financial & active_ciks),"research_issuers":graph,"baseline_issuers":broad,
                            "insider_issuers":len(cached_keys("insiders_5y.zip") & active_ciks)},
                "yahoo_authorized":market.yahoo_enabled()}

    @app.get("/api/taxonomy")
    def taxonomy():
        return {"items":research.industry_directory(catalog.db,data)["industries"]}

    @app.get("/api/taxonomy.csv")
    def taxonomy_csv():
        rows = research.taxonomy_rows(catalog.db,data)
        out = io.StringIO(newline="")
        fields = ["code","parent","name_ko","name_en","definition","inclusion","exclusion","examples","basis"]
        writer=csv.DictWriter(out,fields,extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
        return Response(out.getvalue().encode("utf-8-sig"),media_type="text/csv",
                        headers={"Content-Disposition":'attachment; filename="sector-taxonomy.csv"'})

    def detail(item, quote=None):
        symbol, cik=item["ticker"],item["cik"]
        # Read job state before the cache so a just-finished write always triggers another poll or is visible.
        state=prices.info(symbol)
        pending=[other for other in market.companion_tickers(symbol,data)
                 if prices.info(other).get("state") in {"queued","loading","retry"}]
        quote=quote if quote is not None else market.load_prices(symbol,data)
        from report_routes import price_sessions
        quote={**quote,"state":"ready" if quote["history"] else "idle",**state,"pending_companions":pending}
        quote["sessions"]=price_sessions(quote["history"],quote.get("partial_session",""))
        return {**item, **market.load_company(symbol,cik,data,prices=quote),
                "prices":quote,
                "research":research.profile(catalog.db,symbol,cik),"collection":catalog.status(item)}

    def company_research(item):
        symbol=item["ticker"]
        pack=research.industry_research(catalog.db,symbol,item["cik"],data)
        return {**pack,"ticker":symbol,**indicators.company_links(symbol,data,pack["businesses"],item["name"],
                    findings=pack["filing_review"]["items"])}

    def projection(item, financials=None, force=False):
        rows=financials if financials is not None else market.load_company(item["ticker"],item["cik"],data)
        result=forecast.profile(item["ticker"],item["cik"],data,rows["fundamentals"],rows["segments"],company_name=item["name"])
        if workers:
            result["collection"]=consensus.request(item["ticker"],item["name"],force,item["cik"])
        return result

    @app.get("/api/company/{ticker}/industry-research")
    def company_industry(ticker: str):
        item=lookup(ticker)
        pack=company_research(item)
        if workers:
            from filing_research import prioritize
            if item["cik"]:prioritize(data,item["cik"])
            for peer in pack["peer_comparison"]["rows"]:
                symbol=peer.get("ticker")
                if (peer.get("include_in_distribution") or peer.get("include_in_screened_distribution")) and symbol and catalog.find(symbol):
                    request_prices(symbol)
        return pack

    @app.get("/api/company/{ticker}/forecast")
    def company_forecast(ticker: str,refresh: bool=False):
        return projection(lookup(ticker),force=refresh)

    @app.get("/api/company/{ticker}/diligence")
    def diligence(ticker: str):
        from diligence_financials import saved, LABELS
        from filing_window import company_window
        from guidance import history
        from insider_snapshot import activity
        item=lookup(ticker)
        symbol,cik=item["ticker"],item["cik"]
        latest=saved(data,symbol,cik,latest=True)
        return dict(ticker=symbol,labels=LABELS,financial=latest or saved(data,symbol,cik),
                    window=company_window(data,cik or symbol,limit=35),guidance=history(symbol,market._dir(symbol,cik,data)),
                    insiders=activity(cik,data,limit=25))

    @app.get("/api/company/{ticker}/insider-activity")
    def insider_activity(ticker: str,offset: int=Query(0,ge=0),limit: int=Query(100,ge=1,le=1000)):
        from insider_snapshot import activity
        return activity(lookup(ticker)["cik"],data,limit=limit,offset=offset)

    @app.get("/api/company/{ticker}/filings.csv")
    def filings_csv(ticker: str):
        from contextlib import closing
        from filing_window import NAME,bounds,connection
        item=lookup(ticker)
        first,last=bounds()
        fields="accession filed form document reviewed source".split()
        rows=[]
        if (data/NAME).is_file():
            with closing(connection(data/NAME,readonly=True)) as db:
                rows=db.execute("""WITH target AS (SELECT * FROM filings WHERE issuer=? AND filed BETWEEN ? AND ?)
                    SELECT accession,filed,form,'본문' AS document,body AS reviewed,url AS source FROM target
                    UNION ALL SELECT t.accession,t.filed,t.form,e.label,e.reviewed,e.url FROM target t
                    JOIN exhibits e USING(issuer,accession) ORDER BY filed DESC,accession,document""",
                    (item["cik"] or item["ticker"],first,last)).fetchall()
        return download_csv((dict(r) for r in rows),item["ticker"]+"-filings.csv",fields)

    @app.get("/api/company/{ticker}/filings")
    def browse_filings(ticker: str,offset: int=Query(0,ge=0),limit: int=Query(35,ge=1,le=100)):
        from filing_window import company_filings
        item=lookup(ticker)
        return company_filings(data,item["cik"] or item["ticker"],offset=offset,limit=limit)

    @app.get("/api/company/{ticker}/valuation-proof")
    def multiple_proof(ticker: str,day: date):
        from diligence_financials import valuation_proof
        item=lookup(ticker)
        if day>date.today():
            raise HTTPException(422,"실제 종가가 확정된 날짜를 선택하세요.")
        return valuation_proof(data,item["ticker"],item["cik"],day.isoformat())

    @app.get("/api/company/{ticker}/indicators.csv")
    def company_indicator_csv(ticker: str):
        result=company_research(lookup(ticker))
        rows=[{**r,"date":(r["latest"] or {}).get("date"),"value":(r["latest"] or {}).get("value")}
              for r in result["indicators"]]
        fields="id name business relation channel direction lag mechanism basis unit frequency date value status source_name source latest".split()
        return download_csv(rows,result["ticker"]+"-indicators.csv",fields)

    @app.get("/api/company/{ticker}/peers.csv")
    def peer_csv(ticker: str):
        result=company_research(lookup(ticker))
        return download_csv(result["peer_comparison"]["rows"],result["ticker"]+"-peers.csv",
                            "ticker name market relation scope role include_in_distribution evidence similarity_limit url other_url date metrics valuation_session metric_dates metric_fundamentals_dates metric_fundamentals_filed metric_sources metric_status reason".split())

    @app.get("/api/indicators/{key}")
    def indicator_series(key: str):
        row=indicators.indicator_detail(data,key)
        if row is None:
            raise HTTPException(404,"등록되지 않은 지표입니다.")
        return row

    @app.get("/api/data-providers")
    def providers():
        return {"items":list(indicators.PROVIDERS.values())}

    @app.get("/api/industries")
    def directory():
        return research.industry_directory(catalog.db,data)

    def industry_page(code):
        row=research.industry_members(catalog.db,code,data)
        if row is None:
            raise HTTPException(404,"분류표에 없는 업종입니다.")
        return row

    @app.get("/api/industries/{code}")
    def industry(code: str):
        row=industry_page(code)
        industry_list=research.industry_directory(catalog.db,data)["industries"]
        members={m["cik"] or m["ticker"]:m for m in reversed(row["members"])}
        return {**row,"companies":row["members"],"description":row.get("definition",{}).get("definition"),
                "children":[r for r in industry_list if r["parent"]==code],"indicators":indicators.shared(members.values(),data)}

    @app.get("/api/industries/{code}/members.csv")
    def industry_members_csv(code: str):
        return download_csv(industry_page(code)["members"],code+"-members.csv","ticker name cik date level source relation roles".split())

    @app.get("/api/industries/{code}/distribution.csv")
    def industry_distribution_csv(code: str):
        return download_csv(industry_page(code)["distribution"],code+"-distribution.csv",
                            "metric n p25 median p75 asof_min asof_max tickers".split())

    @lru_cache(maxsize=1)
    def coverage_snapshot(bucket):
        roster=active_securities()
        issuers={r["cik"] or r["ticker"]:r for r in reversed(roster)}
        metrics=[]
        def add(key,label,count,definition):
            metrics.append(dict(key=key,label=label,count=count,definition=definition))
        add("securities","검색 가능 종목",len(roster),"보통주·ADR 티커 수. 아래 회사 집계는 같은 발행사의 복수 주식 종류를 한 번 셉니다.")
        tickers={r["ticker"] for r in roster}
        histories={p.stem for p in (data/"prices").glob("*.csv")} & tickers
        daily_closes={p.stem for p in (data/"listing_closes").glob("*.csv")} & tickers
        listings={r["ticker"] for r in market._csv(data/"listing_quotes.csv")} & tickers
        former_count=0
        halts=market.listing_records(data,"listing_halts.csv")
        halt_references=0
        confirmed_halt_trades=0
        for ticker in (market.listing_changes(data).keys() | halts.keys()) & tickers:
            security_prices=market.load_prices(ticker,data)
            if not security_prices["history"]:
                histories.discard(ticker)
                daily_closes.discard(ticker)
            if security_prices["quote"] or (security_prices["listing_quote"] and not security_prices["trading_halt"]):
                listings.add(ticker)
            else:
                listings.discard(ticker)
                former_count+=bool(security_prices["former_quote"])
                if security_prices["halt_trade"]:
                    confirmed_halt_trades+=1
                elif security_prices["trading_halt"] and (security_prices["halt_reference"] or security_prices["listing_quote"]):
                    halt_references+=1
        add("quoted_securities","주가 표시 가능 종목",len(histories | daily_closes | listings),"일별 가격 이력 또는 Nasdaq의 표시 가격이 있는 티커. 시점은 종목 화면에 표시")
        add("price_histories","일별 가격 이력 확보 종목",len(histories | daily_closes),"일별 종가 파일을 보유한 티커. 기간은 상장일과 거래 이력에 따라 다름")
        if former_count:
            add("former_quotes","티커 변경 전 마지막 종가 표시",former_count,"새 티커의 첫 시세가 아직 없어 이전 티커의 실제 종가와 거래일을 별도로 표시한 종목")
        if halt_references:
            add("halt_references","거래정지로 참고가만 표시",halt_references,"현재 거래소 정지 공시가 있고 정지 전 일별 종가 대신 제공처의 날짜와 참고가를 표시한 종목")
        if confirmed_halt_trades:
            add("confirmed_halt_trades","거래소 확인 최종 체결가 표시",confirmed_halt_trades,"일별 종가 이력이 없지만 거래소가 공표한 정지 전 마지막 체결가와 거래일을 확인한 종목")
        bulk=[r for r in market._csv(data/"sec_companyfacts"/"coverage.csv") if r["cik"] in issuers]
        if bulk:
            add("sec_financial_facts","SEC 표준 재무 수치 확보 회사",sum(int(r["observations"])>0 for r in bulk),
                "SEC Company Facts에 회사가 공시한 지원 재무 항목이 하나 이상 있는 발행사")
        definitions=research.industry_directory(catalog.db,data)["coverage"]
        add("industries","분류 기준 수",definitions["definitions"],"거래소 광역 분류와 세부 제품·공정·용도 분류의 전체 노드")
        add("industry_members","종목이 있는 분류",definitions["with_members"],"하나 이상의 상장 종목이 연결된 노드")
        add("occupied_leaf_markets","발행사가 확인된 최하위 세부 산업",definitions["occupied_leaf_markets"],"공시·기관 자료에서 발행사가 확인된 가장 세부적인 사업 유형 수. 거래소 업종·SEC SIC·상위 분류는 제외")
        add("products","세부 사업 연결 회사",definitions["product_issuers"],"공시·기관 근거가 있는 제품·사업 분류를 하나 이상 연결")
        from industry_analysis import issuer_reviews
        from classification_review import LABELS
        by_issuer=issuer_reviews(catalog.db,data)
        reviews=list(by_issuer.values())
        indexed=set()
        for state,label in LABELS.items():
            add("classification_"+state,label,sum(r["state"]==state for r in reviews),
                "발행사별 최종 판정. 확인·보류·원문 대기의 합은 전체 활성 발행사 수")
        observed=indicators.latest_values(data)
        exposures=indicators.exposure_context(data)
        linked=observed20=0
        for item in issuers.values():
            counts=indicators.company_links(item["ticker"],data,name=item["name"],latest=observed,context=exposures)["indicator_coverage"]
            linked+=counts["linked"]>=20
            observed20+=counts["observed"]>=20
        add("linked","외부 지표 20개 이상 연결",linked,"대표 업종 기준 중복 제거. 공시한 회사 자체 KPI는 제외")
        add("observed20","외부 지표 20개 이상 실측",observed20,"대표 업종 기준 날짜와 수치가 있는 서로 다른 외부 지표")
        add("observed","관측값이 있는 외부 지표",len(observed),f"전체 {len(indicators.CATALOG)}개 중 원자료 수치와 관측일을 확보한 시계열")
        if (data/"filing_research.sqlite3").is_file():
            with open_store(data) as conn:
                rows=conn.execute("""SELECT cik, count(*) n,
                    sum(status='reviewed') checked, sum(priority=0 AND status='reviewed') annual
                    FROM filings WHERE active=1 GROUP BY cik""").fetchall()
            rows=[r for r in rows if r["cik"] in issuers]
            indexed={r["cik"] for r in rows}
            add("inventory","SEC 공시목록 확보 회사",len(rows),"최신 연차 및 이후 분기·수시공시 목록이 있는 회사")
            add("annual","연차보고서 원문 추출 회사",sum(r["annual"]>0 for r in rows),"현재 검토 대상 연차보고서 본문을 읽은 회사")
            add("complete","대상 SEC 본문 전체 추출 회사",sum(r["annual"]>0 and r["checked"]==r["n"] for r in rows),
                "대상 연차와 후속 보고서 본문의 자동 추출 완료. 첨부 및 애널리스트 전수 검토는 별도")
            add("filings","추출 완료 SEC 문서",sum(r["checked"] for r in rows),f"대상 원문 {sum(r['n'] for r in rows):,}건")
        action_tickers={p.stem for p in (data/"dividends").glob("*.json")}
        add("actions","배당락 이력 조회 회사",len({r["cik"] or r["ticker"] for r in roster if r["ticker"] in action_tickers}),
            "Yahoo에서 기업행동 구간을 조회한 회사. 실제 무배당 기간을 포함")
        extra=research.industry_coverage(catalog.db,data)
        for key,label,definition in (
            ("fdic_banks","FDIC 대체 공시 확인 은행","상장 은행의 기관명·주·인증번호를 대조한 FDIC 분기 Call Report 원자료"),
            ("fdic_mapped_issuers","FDIC 대출 포트폴리오 연결 회사","상장 발행사와 예금보험 가입 기관의 지배 관계와 지역을 대조"),
            ("at_least_three_listed_with_metrics","상장 동종기업 재무지표 3곳 이상","근거가 있는 제품·사업·대출구성 비교와 재무 수치가 모두 있는 후보"),
            ("screened_at_least_three","공시 본문으로 후보 3곳 이상 대조","양쪽 회사의 사업 설명과 제품 노출로 선별한 상장 후보"),
            ("pilots_with_three_consolidated_comparables","지정 표본 중 연결재무 피어 3곳 확인","제품 비교와 연결기업 배수 산입 조건을 함께 충족")):
            add(key,label,extra.get(key,0),definition)
        audits=consensus_audit(data,roster)
        def issuer_count(field):
            return len({r["cik"] or r["ticker"] for r in audits if r[field]})
        add("consensus_checked","외부 컨센서스 조회 회사",issuer_count("checked"),"외부 제공처 조회를 시도한 활성 발행사. 미수록·오류 포함")
        add("consensus_first_pass","컨센서스 1차 조회 완료",issuer_count("first_pass_complete"),"적용 가능한 제공처의 1차 조회 결과 또는 요청 제한을 기록한 발행사")
        add("consensus_retry","제공처 재조회 대기",issuer_count("retry_sources"),"외부 요청 제한 등으로 재조회할 발행사. 다른 제공처에서 추정치를 확보한 회사도 포함")
        add("consensus_annual","애널리스트 연간 추정 확보",issuer_count("annual_years"),"원문·관측일·통화를 확인한 연간 추정치가 있는 발행사")
        add("consensus_three","매출·영업손익·순손익 추정 동시 확보",issuer_count("full_earnings_years"),"같은 회계연도에 세 항목이 모두 있는 발행사")
        add("consensus_book","예상 주당순자산·자본 추정 확보",issuer_count("book_years"),"선행 PBR 분모를 공개한 연간 추정치가 있는 발행사")
        from statement_revenue import manifest as sales_manifest
        statements=sales_manifest(data)
        add("revenue_changed","연결 매출 교정·보완 발행사",len(statements.get("corrected",{})),
            f"연결손익계산서 명칭과 XBRL을 대조해 {statements.get('periods',0):,}개 발행사별 기간에서 매출을 재산정")
        exchanges=[]
        fdic_tickers={r["ticker"] for r in market._csv(data/"fdic_bank_review.csv")}
        for venue in ("Nasdaq","NYSE","NYSE American"):
            stocks=[r for r in roster if r["exchange"]==venue]
            ids={r["cik"] or r["ticker"] for r in stocks}
            exchanges.append(dict(exchange=venue,securities=len(stocks),issuers=len(ids),filings=len(ids & indexed),
                fdic=len({r["cik"] or r["ticker"] for r in stocks if r["ticker"] in fdic_tickers}),
                verified=sum(by_issuer.get(i,{}).get("state")=="verified" for i in ids)))
        return dict(total=len(issuers),metrics=metrics,exchanges=exchanges,asof=datetime.now(timezone.utc).isoformat(timespec="seconds"))

    @app.get("/api/research-coverage")
    def research_coverage():
        if workers:
            snapshot=market._read_json(data/"research_coverage_snapshot.json")
            if snapshot:
                return snapshot
        return coverage_snapshot(int(time.monotonic()//600))

    app.state.coverage_snapshot=coverage_snapshot

    @app.get("/api/research-coverage/diligence")
    def diligence_counts():
        return market._read_json(data/"diligence_register.json")

    @app.get("/api/research-coverage/diligence.csv")
    def diligence_csv():
        path=data/"diligence_register.csv"
        if not path.exists():
            raise HTTPException(503,"첫 전 종목 점검표를 작성 중입니다.")
        return FileResponse(path,media_type="text/csv; charset=utf-8",filename="diligence-by-listing.csv")

    @app.get("/api/research-coverage/exchanges")
    def listed_venues():
        with catalog.connection() as db:
            return [dict(r) for r in db.execute("""SELECT exchange,count(*) securities,
                count(DISTINCT coalesce(nullif(cik,''),ticker)) issuers FROM securities
                WHERE active=1 GROUP BY exchange ORDER BY exchange COLLATE NOCASE""")]

    @app.get("/api/research-coverage/listings.csv")
    def listing_directory_csv():
        return download_csv(active_securities(),"us-listed-stocks.csv",["exchange","ticker","name","cik"])

    @app.get("/api/research-coverage/forecasts.csv")
    def forecast_audit():
        return download_csv(consensus_audit(data,active_securities()),"consensus-coverage.csv",AUDIT_FIELDS)

    @app.get("/api/research-coverage/industries.csv")
    def industry_audit():
        from industry_analysis import classification_audit
        return download_csv(classification_audit(catalog.db,data),"industry-coverage.csv","ticker name cik status code path role scope evidence date source review_state review_reason review_source".split())

    @app.get("/api/research-coverage/issuer-reviews.csv")
    def issuer_review_audit():
        from industry_analysis import issuer_reviews
        from classification_review import FIELDS
        return download_csv(issuer_reviews(catalog.db,data).values(),"issuer-classification-review.csv",FIELDS)

    @app.get("/api/research-coverage/minerals.csv")
    def mineral_audit():
        return download_csv(market._csv(data/"mineral_coverage.csv"),"mineral-review.csv","ticker cik state reason role_count documents date source quote".split())

    @app.get("/api/research-coverage/revenue.csv")
    def revenue_audit():
        archive=data/"statement_revenue.zip"
        changes={}
        if archive.exists():
            with zipfile.ZipFile(archive) as z:
                if "latest_corrections.json" in z.NameToInfo:
                    changes=json.loads(z.read("latest_corrections.json"))
        rows=({**r,**changes[r["cik"]]} for r in active_securities() if r["cik"] in changes)
        return download_csv(rows,"revenue-corrections.csv","ticker name cik start end filed currency previous verified concepts source income_statement_source".split())

    @app.get("/api/company/{ticker}")
    def company(ticker: str, cached: bool=False):
        item=lookup(ticker)
        if cached:
            return detail(item)
        catalog.prioritize(item)
        request_prices(item["ticker"])
        return detail(item)

    @app.post("/api/company/{ticker}/refresh")
    def refresh(ticker: str):
        item=lookup(ticker)
        request_prices(item["ticker"],force=True)
        if workers:consensus.request(item["ticker"],item["name"],True,item["cik"])
        return detail(item)

    @app.post("/api/company/{ticker}/prices")
    async def upload(ticker: str, request: Request):
        item=lookup(ticker)
        body=bytearray()
        async for chunk in request.stream():
            if len(body)+len(chunk)>MAX_UPLOAD:
                raise HTTPException(413,"가격 CSV는 4MB 이하여야 합니다.")
            body.extend(chunk)
        def save():
            try:
                price=market.import_prices(item["ticker"],bytes(body),data)
            except (ValueError,UnicodeError,csv.Error) as exc:
                raise HTTPException(422,str(exc)) from exc
            return detail(item,price)
        return await run_in_threadpool(save)

    @app.get("/api/company/{ticker}/chat")
    def history(ticker: str):
        item = lookup(ticker)
        return {"messages":research.history(catalog.db,item["ticker"])}

    @app.post("/api/company/{ticker}/chat")
    def chat(ticker: str, body: Question):
        item=lookup(ticker)
        question=body.question.strip()
        if not question:
            raise HTTPException(422,"질문을 입력해 주세요.")
        snapshot=detail(item)
        valuation_query=research.valuation_followup(question,research.history(catalog.db,item["ticker"]))
        snapshot["requested_tickers"]=research.valuation_tickers(valuation_query,catalog.find)
        asof=research.valuation_query_day(valuation_query)
        if asof:
            from peer_valuation import value_on
            snapshot["requested_valuation"]=value_on(data,item["ticker"],item["cik"],asof)
        snapshot["industry_research"]=company_research(item)
        snapshot["forecast"]=projection(item,snapshot)
        # Only the current issuer is supplied to this conversation.
        try:
            return research.chat(catalog.db,item["ticker"],item["name"],item["cik"],question,snapshot)
        except (ValueError,RuntimeError) as exc:
            raise HTTPException(503,str(exc)) from exc

    @app.post("/api/login")
    def login():
        try:
            return research.start_login()
        except (OSError,RuntimeError,ValueError) as exc:
            raise HTTPException(503,str(exc)) from exc

    @app.get("/")
    def home():
        return FileResponse(ROOT / "web" / "index.html")

    app.mount("/",StaticFiles(directory=ROOT / "web"),name="web")
    return app


app=create_app()
