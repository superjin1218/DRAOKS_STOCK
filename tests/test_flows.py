import csv
import json
import threading
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

import flow_market as fm
import flow_picks as picks
import flow_sources as sources
from app import create_app


def test_intraday_holiday_and_matching_cutoff():
    w=fm.windows(datetime(2026,11,30,11,18,tzinfo=fm.NY),True)
    assert w["today"]["cutoff"].endswith("11:00:00-05:00")
    assert w["today"]["intraday"] and len(w["today"]["base"])==20
    assert w["yesterday"]["current"]==["2026-11-27"]
    assert w["yesterday"]["cutoff"].endswith("13:00:00-05:00")
    afternoon=fm.windows(datetime(2026,11,30,15,45,tzinfo=fm.NY),True)
    assert "2026-11-27" not in afternoon["today"]["base"]
    holiday=fm.windows(datetime(2026,11,26,15,45,tzinfo=fm.NY),False)
    assert holiday["today"]["current"]==["2026-11-25"]
    assert len(w["4w"]["current"])==len(w["4w"]["base"])==20
    assert len(w["1y"]["base"])==252


def test_sector_ratios_breadth_missing_and_duplicates():
    members={s:dict(ticker=s,code=code,sector=code) for s,code in
             (("A","small"),("B","large"),("C","large"),("D","large"))}
    bars={s:{"old":[old,10,2],"new":[new,20,3]} for s,old,new in
          (("A",200,600),("B",1000,1800),("C",300,280))}
    g=fm.rank_sectors(members,bars,dict(current=["new"],base=["old"],intraday=False))
    assert g["small"]["pct"]>g["large"]["pct"] and g["small"]["delta"]<g["large"]["delta"]
    assert g["large"]["excluded"]==["D"] and g["large"]["leader_share"]==100
    assert g["large"]["rising"]==1 and g["large"]["relative"]==0
    bars["A"]["old"][0]=0
    assert fm.measure(bars["A"],dict(current=["new"],base=["old"],intraday=False)) is None


def test_sip_ignores_after_hours_and_incomplete_intervals(monkeypatch):
    class Reply:
        status_code=200
        def raise_for_status(self): pass
        def json(self):
            return {"bars":{"A":[dict(t="2026-12-01T"+t+"Z",v=100,vw=10,o=9,c=11)
                                 for t in ("14:25:00","14:30:00","14:35:00","14:40:00")]}}
    monkeypatch.setattr(sources.requests,"get",lambda *a,**k:Reply())
    opening=datetime(2026,12,1,9,30,tzinfo=fm.NY)
    cutoff=opening.replace(minute=40)
    rows=sources.sip_batch(["A"],{"2026-12-01":(opening,cutoff)},opening,cutoff,5,threading.Event())
    assert rows["A"]["2026-12-01"]==[2000,200,11,9]


def test_validated_refs_and_historical_publication(tmp_path):
    folder=tmp_path/"1"
    folder.mkdir()
    (folder/"facts.csv").write_text("metric,start,end,filed,value,currency,source\n"
        "revenue,2026-01-01,2026-03-31,2026-05-05,20,USD,https://www.sec.gov/prior\n"
        "revenue,2026-01-01,2026-03-31,2026-12-01,30,USD,https://www.sec.gov/future\n",encoding="utf8")
    row=dict(ticker="A",cik="1",name="A",code="TEST",sector="Test",
             current=2,base=1,pct=100,delta=1,ret=1,relative=0,rising_days=1)
    p=picks.packet(tmp_path,row,{"cutoff":"2026-12-01T10:00:00-05:00"},"Yahoo")
    assert any(e["url"].endswith("/prior") for e in p["evidence"].values())
    assert all(not e["url"].endswith("/future") for e in p["evidence"].values())
    with pytest.raises(ValueError):
        picks.validate({"picks":[dict(ticker="A",reason="r",comparison="c",risk="r",refs=["B/0"])]},[p],1)


def test_batch_compares_each_period_and_isolates_bad_citations(tmp_path,monkeypatch):
    calls=[]
    def agent(role,task,**kwargs):
        calls.append((role,kwargs["live"]))
        if kwargs["live"]:
            return {"sources":[]}
        data=json.loads(task.split("\n")[-1])
        assert set(data["sectors"])=={"chip","cloud"}
        def ranked(tickers,refs):
            return [dict(ticker=t,reason="기간별 강도",comparison="동종 비교",risk="집중",gaps="",refs=refs) for t in tickers]
        return {"groups":[dict(code="chip",periods=["today"],picks=ranked(["A","B"],[0])),
                          dict(code="chip",periods=["4w"],picks=ranked(["B","A"],[0])),
                          dict(code="cloud",periods=["today"],picks=ranked(["C"],[9999]))]}
    def row(t,c,v):
        return dict(ticker=t,name=t,code=c,sector=c,cik="",pct=v)
    tasks={("chip","today"):[row("A","chip",100),row("B","chip",20)],
           ("chip","4w"):[row("A","chip",1),row("B","chip",75)],
           ("cloud","today"):[row("C","cloud",5)]}
    monkeypatch.setattr(picks.codex_bridge,"run_agent",agent)
    result=picks.select_batch(tmp_path,tasks,"2026-12-02T16:00:00-05:00","Yahoo",
                              tmp_path/"run"/"public-evidence",threading.Event())
    assert [v for _,v in calls]==[False]
    assert result["chip","today"][0]["ticker"]=="A" and result["chip","4w"][0]["ticker"]=="B"
    assert result["chip","4w"][0]["sources"][0]["value"]["pct"]==75
    assert ("cloud","today") not in result


def test_sec_excerpt_uses_exact_filing_identity_and_cutoff(monkeypatch):
    class Reply:
        status_code=200
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def iter_content(self,_):yield b"<p>Revenue   rose during the quarter.</p>"
    monkeypatch.setattr(picks.requests,"get",lambda *args,**kwargs:Reply())
    accession="000000000126000001"
    ref=dict(url=f"https://www.sec.gov/Archives/edgar/data/1/{accession}/quarter.htm",
             quote="Revenue rose during the quarter.")
    cutoff=datetime(2026,12,2,10,tzinfo=fm.NY)
    assert picks.public_excerpt(ref,cutoff,{("1",accession):"2026-12-01"})
    assert picks.public_excerpt(ref,cutoff,{("2",accession):"2026-12-01"}) is None
    assert picks.public_excerpt(ref,cutoff,{("1",accession):"2026-12-02"}) is None


def test_failed_lookup_keeps_verified_cache_and_retries_missing_ticker(tmp_path,monkeypatch):
    import hashlib
    cutoff="2026-12-02T16:00:00-05:00"
    directory=tmp_path/hashlib.sha256(cutoff.encode()).hexdigest()
    evidence=dict(label="공시",date="2026-12-01",url="https://www.sec.gov/example",value="published")
    sources.save(directory/"t-A.z",[evidence])
    def offline(*args,**kwargs):
        raise OSError("offline")
    monkeypatch.setattr(picks.codex_bridge,"run_agent",offline)
    packets=[dict(ticker=t,name=t,sector=t,evidence={t+"/0":{}}) for t in ("A","B")]
    picks.enrich(packets,"today",cutoff,threading.Event(),tmp_path)
    assert packets[0]["evidence"]["A/1"]==evidence
    assert packets[1]["lookup_status"] and not (directory/"t-B.z").exists()


def test_flow_run_and_sector_api(tmp_path,monkeypatch):
    data=tmp_path/"data"
    data.mkdir()
    (data/"prices").mkdir()
    roster="ticker,name,cik,kind,exchange\nAAA,Alpha,1,보통주,Nasdaq\nBBB,Beta,2,보통주,Nasdaq\nCCC,Gamma,3,보통주,Nasdaq\nDDD,Delta,4,보통주,NYSE\n"
    (data/"universe.csv").write_text(roster,encoding="utf8")
    (data/"operating_roles.csv").write_text("ticker,cik,code,stage,detail,date,source,quote,scope\n"+"".join(
        f"{s},{i},TEST,서비스 제공,사업 설명,2024-01-01,https://www.sec.gov/filing,제품 제조,company\n"
        for i,s in enumerate(("AAA","BBB","CCC","DDD"),1)),encoding="utf8")
    frozen=datetime(2026,12,2,17,tzinfo=fm.NY)
    for i,symbol in enumerate(("AAA","BBB","CCC"),1):
        with (data/"prices"/(symbol+".csv")).open("w",newline="") as f:
            writer=csv.writer(f);writer.writerow(["date","close","adj_close","volume"])
            for n,(day,*_) in enumerate(fm.sessions(frozen.date())[-510:]):
                writer.writerow([day,100,100,100+n*i])
    monkeypatch.setattr(sources,"credentials",lambda:("",""))
    monkeypatch.setattr(sources.market,"yahoo_enabled",lambda:True)
    # This fixture has three stocks in one sector; the production thresholds would pool them away.
    monkeypatch.setattr(fm,"DETAIL_MIN",1)
    monkeypatch.setattr(fm,"PARENT_MIN",1)
    calls=[]
    def fake_agent(role,task,**kwargs):
        assert kwargs["model"]==picks.MODEL and not kwargs["live"]
        inputs=json.loads(task.split("\n")[-1])
        pick=lambda t:dict(ticker=t,reason="거래 비교",comparison="기간 확인",risk="거래 집중",gaps="",refs=[0])
        if "sectors" in inputs:
            groups=[]
            for code,scope in inputs["sectors"].items():
                for period,stocks in scope["periods"].items():
                    calls.append((period,code))
                    groups.append(dict(code=code,periods=[period],picks=[pick(t) for t in list(stocks)[:3]],review_question=""))
            return {"groups":groups}
        calls.append(("banner",inputs[0]["ticker"]))
        return {"picks":[pick(inputs[0]["ticker"])],"review_question":""}
    monkeypatch.setattr(picks.codex_bridge,"run_agent",fake_agent)
    app=create_app(data,tmp_path/"runtime",workers=False)
    with TestClient(app,base_url="http://127.0.0.1") as http:
        service=app.state.flows
        original=service.build_market
        monkeypatch.setattr(service,"build_market",lambda p,now:original(p,frozen))
        def refresh(p):
            assert http.post("/api/flows/refresh?period="+p).status_code==202
            service.refreshes[p].result(timeout=15)
            return http.get("/api/flows/latest?period="+p).json()["id"]
        yesterday,today=refresh("yesterday"),refresh("today")
        assert yesterday!=today and refresh("yesterday")==yesterday and calls==[]
        def result(p="yesterday",rid=yesterday):
            return http.get(f"/api/flows/runs/{rid}?period={p}").json()
        assert result()["sectors"][0]["leader"]["ticker"]=="CCC"
        assert http.post(f"/api/flows/runs?period=4w&rid={yesterday}").status_code==409
        assert http.post("/api/flows/runs?period=no").status_code==422
        # An explicitly opened sector can finish before the automatic shortlist is requested.
        detail=f"/api/flows/runs/{yesterday}/sectors/TEST"
        assert http.get(detail+"?period=yesterday").json()["picks"]==[] and calls==[]
        for _ in range(2):
            assert http.post(detail+"/prioritize?period=yesterday").status_code==202
        service.process(result()["run"])
        assert calls==[("yesterday","TEST")] and result()["banner"] is None
        assert http.post(f"/api/flows/runs?period=yesterday&rid={yesterday}").status_code==202
        assert http.post(f"/api/flows/runs?period=yesterday&rid={yesterday}").status_code==202
        service.process(result()["run"])
        d=http.get(detail+"?period=yesterday").json()
        assert [p["ticker"] for p in d["picks"]]==["AAA","BBB","CCC"]
        assert d["picks"][0]["sources"][0]["value"]["current"]==d["members"][0]["current"]
        assert result()["banner"]["ticker"]=="AAA" and calls==[("yesterday","TEST"),("banner","AAA")]
        assert result("today",today)["sectors"][0]["top"] is None
        assert refresh("yesterday")==yesterday
        assert http.post(detail+"/prioritize?period=yesterday").status_code==202
        assert result()["run"]["state"]=="done" and len(calls)==2
        # A newly downloaded file can change the snapshot without changing any eligible evidence.
        issuer=data/"1"
        issuer.mkdir(exist_ok=True)
        (issuer/"guidance.json").write_text('{"rows":[]}')
        refreshed=refresh("yesterday")
        assert refreshed!=yesterday
        service.submit(refreshed,"yesterday")
        service.process(service.result(refreshed,"yesterday")["run"])
        assert service.result(refreshed,"yesterday")["banner"]==result()["banner"] and len(calls)==2


def test_top_twenty_union_and_manual_outside():
    from flow_runs import top_sectors
    rows=[dict(code=str(i),included=1,pct=i,delta=45-i) for i in range(45)]
    assert set(top_sectors(rows))=={str(i) for i in range(45) if i<20 or i>=25}
    for r in rows:r["delta"]=r["pct"]
    assert len(top_sectors(rows))==20


def test_close_race_only_researches_two_finalists_once(tmp_path,monkeypatch):
    cutoff="2026-12-02T16:00:00-05:00"
    packets=[dict(ticker=t,name=t,sector="test",evidence={t+"/0":dict(label="시세",date=cutoff,url="https://example.com",value=1)}) for t in "ABC"]
    calls=[]
    def agent(role,task,**kwargs):
        calls.append(kwargs["live"])
        assert kwargs["model"]=="gpt-6-luna"
        if kwargs["live"]:
            assert "'A': 'A'" in task and "'B': 'B'" in task and "'C': 'C'" not in task
            return {"sources":[{"ticker":"A","url":"https://www.sec.gov/example"}]}
        return {"picks":[dict(ticker=t,reason="r",comparison="c",risk="x",gaps="",refs=[0]) for t in "ABC"],
                "review_question":"Which issuer disclosed a changed order?"}
    monkeypatch.setattr(picks.codex_bridge,"run_agent",agent)
    monkeypatch.setattr(picks,"public_excerpt",lambda *a:dict(label="주문",date=cutoff,url="https://www.sec.gov/example",value="order"))
    ranked=picks.select(packets,"today",cutoff,3,"test",threading.Event(),tmp_path)
    assert [p["ticker"] for p in ranked]==list("ABC") and calls==[False,True,False]
    historical=[dict(ticker="A",name="A",sector="test",evidence={})]
    picks.enrich(historical,"yesterday","2026-12-01T16:00:00-05:00",threading.Event(),tmp_path,lookup=False)
    assert not historical[0]["evidence"] and calls==[False,True,False]


def test_migration_freezes_legacy_and_manual_outside_never_enters_banner(tmp_path,monkeypatch):
    from contextlib import closing
    from flow_runs import FlowRuns,encode
    s=FlowRuns(tmp_path,tmp_path,tmp_path/"catalog.db")
    s.initialize()
    window=dict(cutoff="2026-12-02T16:00:00-05:00",current=["2026-12-02"],base=["2026-12-01"])
    with closing(s.connect()) as db,db:
        db.execute("INSERT INTO runs(id,created,priority,feed,state) VALUES('old','2026-12-02','today','Yahoo','running')")
        db.execute("INSERT INTO periods VALUES('old','today',?,'Yahoo',NULL)",(encode(window),))
        for i in range(21):
            code=str(i)
            row=dict(ticker="T"+code,name=code,code=code,sector=code,cik="")
            summary=dict(code=code,name=code,included=1,pct=i,delta=i)
            db.execute("INSERT INTO sectors VALUES('old','today',?,?,?,?,?, '')",
                       (code,code,encode(summary),encode(dict(members=[row],excluded=[])),encode([row])))
    s.initialize()
    monkeypatch.setattr(s,"_refresh",lambda p:None)
    rid=s.refresh("today")["id"]
    assert rid!="old" and s.result("old","today")["run"]["state"]=="cancelled"
    calls=[]
    def agent(role,task,**kwargs):
        payload=json.loads(task.split("\n")[-1])
        def pick(t):return dict(ticker=t,reason="r",comparison="c",risk="x",gaps="",refs=[0])
        if "sectors" in payload:
            return {"groups":[dict(code=c,periods=["today"],picks=[pick("T"+c)]) for c in payload["sectors"]]}
        calls.append([p["ticker"] for p in payload])
        return {"picks":[pick(payload[0]["ticker"])]}
    monkeypatch.setattr(picks.codex_bridge,"run_agent",agent)
    def drain():
        for _ in range(12):
            r=s.result(rid,"today")["run"]
            if r["state"]=="done":return
            s.process(r)
        pytest.fail("selection still running")
    s.submit(rid,"today");drain()
    d=s.result(rid,"today")
    assert len(d["targets"])==20 and sum(bool(r["top"]) for r in d["sectors"])==20
    assert "T0" not in {t for group in calls for t in group}
    banner=d["banner"];banner_calls=len(calls)
    s.submit(rid,"today","0");drain()
    assert s.result(rid,"today","0")["picks"][0]["ticker"]=="T0"
    assert s.result(rid,"today")["banner"]==banner and len(calls)==banner_calls
    s.close()


def test_turnover_uses_unadjusted_close_and_distinguishes_missing(tmp_path):
    import market_data
    folder=tmp_path/"prices";folder.mkdir()
    (folder/"AAA.csv").write_text("date,close,adj_close,volume\n2026-12-01,10,5,4\n2026-12-02,11,5.5,0\n2026-12-03,12,6,\n2026-12-04,14,7,9\n")
    (folder/"AAA.json").write_text('{"partial_session":"2026-12-04"}')
    rows=market_data.load_prices("AAA",tmp_path)["history"]
    assert [r["turnover"] for r in rows]==[40,0,None,None]
    bars=fm.yahoo_bars(tmp_path,"AAA","2026-12-01","2026-12-04")
    assert [b[0] for b in bars.values()]==[40,0]


def _member(symbol,code):
    return dict(ticker=symbol,name=symbol,cik="",code=code,sector=code.lower())


def _terms():
    names={"R":None,"R.A":"R","R.B":"R","R.C":"R","R.D":"R","S":None,"S.X":"S"}
    return {c:dict(code=c,parent=p,name_ko=c+" 이름",path=(p+" › " if p else "")+c) for c,p in names.items()}


def test_thin_detail_sectors_pool_into_the_nearest_parent_with_enough_stocks():
    members={}
    for i in range(12):
        members["A%d"%i]=_member("A%d"%i,"R.A")
    for symbol,code in (("B1","R.B"),("B2","R.B"),("B3","R.B"),("C1","R.C"),("D1","R.D"),("D2","R.D")):
        members[symbol]=_member(symbol,code)
    members["U1"]=_member("U1",fm.UNKNOWN)
    out=fm.consolidate(members,_terms())
    # A detail sector with at least ten stocks stops at its own level.
    assert {out["A%d"%i]["code"] for i in range(12)}=={"R.A"} and out["A0"]["detail_code"]=="R.A"
    # Six thinner detail stocks reach the five needed for their parent, which is labelled as the remainder.
    assert {out[s]["code"] for s in ("B1","B2","B3","C1","D1","D2")}=={"R"}
    assert out["B1"]["sector"]=="R 이름 · 그 외 세부" and out["B1"]["detail_code"]=="R.B"
    assert out["U1"]["code"]==fm.UNKNOWN


def test_single_stock_sectors_and_pools_below_the_parent_minimum_are_dropped():
    members={s:_member(s,c) for s,c in (("S1","S.X"),("R1","R.B"),("R2","R.C"),("R3","R.D"),("R4","R.D"),("R5","R.A"))}
    out=fm.consolidate(members,_terms())
    assert out["S1"]["code"]==fm.UNKNOWN and out["S1"]["sector"]=="미분류"
    assert {out[s]["code"] for s in ("R1","R2","R3","R4","R5")}=={"R"}
    assert out["R5"]["sector"]=="R 이름"
    members.pop("R5")
    assert {fm.consolidate(members,_terms())[s]["code"] for s in members}=={fm.UNKNOWN}


def test_ranking_rows_carry_the_group_path():
    members={"A":dict(ticker="A",name="A",code="R",sector="R 이름",path="R 이름")}
    bars={"A":{"old":[1,1,1],"new":[2,1,1]}}
    g=fm.rank_sectors(members,bars,dict(current=["new"],base=["old"],intraday=False))
    assert g["R"]["path"]=="R 이름"
