import csv
import io
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import ROOT, create_app
from collector import Collection


def test_research_workflow(tmp_path):
    data=tmp_path/"data"
    data.mkdir()
    (data/"universe.csv").write_text("ticker,name,cik,kind\nLRCX,Lam Research,707549,보통주\nGOOG,Alphabet,1652044,보통주\nGOOGL,Alphabet,1652044,보통주\n",encoding="utf-8")
    app=create_app(data,tmp_path/"runtime",workers=False)
    with patch("research.codex_status",return_value={"authenticated":False}), TestClient(app,base_url="http://127.0.0.1") as client:
        assert client.get("/api/health").json()["app"]=="drakos"
        assert "<title>DRAKOS</title>" in client.get("/").text
        assert client.get("/api/search",params={"q":"램리서치"}).json()["items"][0]["ticker"]=="LRCX"
        assert client.get("/api/search",params={"q":"Alphabet"}).json()["total"]==2
        listings=client.get("/api/research-coverage/listings.csv")
        exported=list(csv.DictReader(io.StringIO(listings.content.decode("utf-8-sig"))))
        assert [(r["ticker"],r["exchange"]) for r in exported]==[("GOOG","Nasdaq"),("GOOGL","Nasdaq"),("LRCX","Nasdaq")]
        assert client.get("/api/company/unknown").status_code==404
        initial=client.get("/api/company/LRCX").json()
        assert initial["research"]["peers"] and not initial["prices"]["quote"]
        profile=client.post("/api/company/LRCX/prices",content=b"Date,Close,Adj Close,Volume\n2026-01-02,100,99,10\n2026-01-05,115,114,20\n")
        assert profile.status_code==200, profile.text
        assert profile.json()["prices"]["quote"]["price"]==115
        assert client.post("/api/company/LRCX/prices",content=b"bad csv").status_code==422
        assert client.get("/api/company/LRCX?cached=1").json()["prices"]["quote"]["price"]==115
        reply=client.post("/api/company/LRCX/chat",json={"question":"습식 세정 경쟁사는?"}).json()
        assert reply["mode"]=="local" and reply["sources"]
        assert len(client.get("/api/company/LRCX/chat").json()["messages"])==2
        assert not client.get("/api/company/GOOG/chat").json()["messages"]
        terms=list(csv.DictReader(io.StringIO(client.get("/api/taxonomy.csv").content.decode("utf-8-sig"))))
        assert len(terms)==len(client.get("/api/taxonomy").json()["items"])
        assert client.post("/api/login",headers={"Origin":"https://example.org"}).status_code==403
        assert client.get("/api/status",headers={"Host":"external.test"}).status_code==403
        app.state.server=SimpleNamespace(should_exit=False)
        assert client.post("/api/shutdown",headers={"Origin":"https://example.org"}).status_code==403
        assert not app.state.server.should_exit
        assert client.post("/api/shutdown").json()["stopping"]
        assert app.state.server.should_exit
    queue=Collection(data,tmp_path/"runtime"/"folio.sqlite3")
    queue.initialize()
    assert queue._claim("financials")["ticker"]=="LRCX"
    with queue.connection() as db:
        assert db.execute("SELECT count(*) FROM jobs WHERE stage='financials'").fetchone()[0]==2
    queue.initialize()
    assert queue._claim("financials")["ticker"]=="LRCX"


def test_insider_snapshot_deduplicates_accessions():
    from insider_snapshot import supplement
    rows=supplement("707549",[],{},ROOT/"data")
    assert rows
    overlapping=[r for r in rows if r["source"]==rows[0]["source"]]
    meta={}
    joined=supplement("707549",overlapping,meta,ROOT/"data")
    assert len(rows)==len(joined)
    assert all(r["code"] in {"P","S"} for r in joined)
    assert meta["insiders_through"] <= meta["insiders_snapshot_asof"]
