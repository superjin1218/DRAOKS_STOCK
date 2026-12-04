import sqlite3

import pytest

from collector import Collection
from market_data import _csv
from price_queue import PriceQueue


def test_expand_existing_catalog_and_keep_snapshot_in_sync(tmp_path, monkeypatch):
    data=tmp_path/"data"
    data.mkdir()
    path=data/"universe.csv"
    path.write_text("ticker,name,cik,kind\nQURE,uniQure,1590560,보통주\n",encoding="utf8")
    db=tmp_path/"catalog.sqlite3"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE securities(ticker TEXT PRIMARY KEY,name TEXT,cik TEXT,kind TEXT,active INTEGER)")
        conn.execute("INSERT INTO securities VALUES ('QURE','uniQure','1590560','보통주',1)")
    catalog=Collection(data,db)
    catalog.initialize()
    old=catalog.find("QURE")
    assert old["exchange"]=="Nasdaq"
    rows=[old,dict(ticker="CCL",name="Carnival Corporation Ltd.",cik="815097",kind="보통주",exchange="NYSE"),
          dict(ticker="UUUU",name="Energy Fuels",cik="1385849",kind="보통주",exchange="NYSE American"),
          dict(ticker="ASBH",name="American Savings Bank",cik="",kind="보통주",exchange="NYSE")]
    for t in ("BRK.A","BRK.B"):
        rows.append(dict(ticker=t,name="Berkshire Hathaway",cik="1067983",kind="보통주",exchange="NYSE"))
    catalog.replace_catalog(rows,publish=True)
    for r in rows:
        assert catalog.search(r["ticker"])["items"][0]==catalog.find(r["ticker"])
    assert catalog.search("BRK-B")["items"][0]==catalog.find("brk.b")==catalog.find("BRK-B")
    assert catalog.search("카니발")["items"][0]["ticker"]=="CCL"
    assert catalog.search("Berkshire Hathaway")["total"]==2
    assert catalog.find("ASBH")["cik"]==""
    assert set(r["ticker"] for r in _csv(path))=={r["ticker"] for r in rows}
    with catalog.connection() as conn:
        assert conn.execute("SELECT count(*) FROM jobs WHERE issuer='1067983'").fetchone()[0]==2
    previous=path.read_bytes()
    def fail_write(*args):
        raise OSError("disk error")
    monkeypatch.setattr("market_data._atomic",fail_write)
    with pytest.raises(OSError):
        catalog.replace_catalog(rows[:-1],publish=True)
    assert path.read_bytes()==previous and catalog.find("BRK.B")
    monkeypatch.undo()
    catalog.replace_catalog(rows[:-1],publish=True)
    catalog.initialize()
    assert not catalog.find("BRK.B") and catalog.find("BRK.A")


def test_price_sweep_prioritizes_stocks_without_history(tmp_path):
    prices=tmp_path/"prices"
    prices.mkdir()
    (prices/"QURE.csv").write_text("date,close\n2026-12-02,24.42\n")
    q=PriceQueue(tmp_path)
    q.universe=lambda:[{"ticker":s} for s in ["QURE","CCL","UUUU"]]
    q.pending["UUUU"]=1
    now=(prices/"QURE.csv").stat().st_mtime
    assert q._next_background(now)=="CCL"
    assert q._next_background(now) is None


def test_listing_quote_can_display_without_a_dated_close(tmp_path):
    import market_data as market
    rows = [{"symbol":"BRK/B", "lastsale":"$1,234.56", "url":"/market-activity/stocks/brk/b"},
            {"symbol":"EMPTY", "lastsale":"N/A"}, {"symbol":"ETF", "lastsale":"$1.00"}]
    observed = "2026-12-03T02:00:00+00:00"
    market.store_screener_quotes(rows, {"BRK.B","EMPTY"}, tmp_path, observed)
    result = market.load_prices("BRK.B", tmp_path)
    assert result["listing_quote"]["price"] == 1234.56
    assert result["listing_quote"]["observed_at"] == observed
    assert result["quote"] is None and not result["history"]
    assert market.load_prices("EMPTY",tmp_path)["listing_quote"] is None
    assert market.load_prices("ETF",tmp_path)["listing_quote"] is None


def test_dated_closes_precede_listing_quote_and_yield_to_full_history(tmp_path):
    import market_data as market
    closes=tmp_path/"listing_closes"
    closes.mkdir()
    (closes/"CCL.csv").write_text("date,close\n2026-12-01,29\n2026-12-02,30\n")
    result=market.load_prices("CCL",tmp_path)
    assert result["quote"]["price"]==30 and result["quote"]["date"]=="2026-12-02"
    assert not result["price_basis_verified"] and result["history"][-1]["volume"] is None
    (tmp_path/"prices").mkdir()
    (tmp_path/"prices/CCL.csv").write_text("date,close,adj_close,volume\n2026-12-02,30.01,29.12,8000\n")
    full=market.load_prices("CCL",tmp_path)
    assert full["quote"]["price"]==30.01 and full["history"][-1]["volume"]==8000


def test_symbol_change_separates_prior_close_and_searches_current_listing(tmp_path):
    import market_data as market
    (tmp_path/"universe.csv").write_text("ticker,name,cik,kind,exchange\nNEW,Bank,123,stock,NYSE\n")
    (tmp_path/"listing_symbol_changes.csv").write_text("ticker,former_ticker,cik,effective\nNEW,OLD,123,2026-12-03\n")
    prices=tmp_path/"prices"
    prices.mkdir()
    (prices/"NEW.csv").write_text("date,close,volume\n2026-12-02,7,0\n")
    (prices/"OLD.csv").write_text("date,close,volume\n2026-12-02,7,20000\n")
    first_day=market.load_prices("NEW",tmp_path)
    assert first_day["history"]==[] and first_day["quote"] is None
    assert (first_day["former_quote"]["ticker"],first_day["former_quote"]["price"])==("OLD",7)
    catalog=Collection(tmp_path,tmp_path/"catalog.sqlite3")
    catalog.initialize()
    assert catalog.search("old")["items"][0]["ticker"]==catalog.find("OLD")["ticker"]=="NEW"
    (prices/"NEW.csv").write_text("date,close,volume\n2026-12-03,9,12000\n")
    assert market.load_prices("NEW",tmp_path)["quote"]["price"]==9


def test_halt_keeps_vendor_reference_out_of_trade_history(tmp_path):
    import market_data as market
    (tmp_path/"universe.csv").write_text("ticker,name,cik,kind,exchange\nSVA,Sinovac,123,stock,Nasdaq\n")
    registry=tmp_path/"listing_halts.csv"
    header="ticker,cik,active,halt_date,first_halted_session,resume_date,resume_time\n"
    registry.write_text(header+"SVA,123,1,2019-02-22,2019-02-25,,\n")
    (tmp_path/"listing_halt_last_trades.csv").write_text("ticker,cik,halt_date,trade_date,price,price_type\nSVA,123,2019-02-22,2019-02-22,6.47,exchange_last_sale\n")
    prices=tmp_path/"prices"
    prices.mkdir()
    (prices/"SVA.csv").write_text("date,close,volume\n2026-11-20,6.47,0\n")
    paused=market.load_prices("SVA",tmp_path)
    assert not paused["history"] and not paused["quote"] and paused["halt_reference"]["price"]==6.47
    assert paused["halt_trade"]["trade_date"]=="2019-02-22"
    registry.write_text(header+"SVA,123,0,2019-02-22,2019-02-25,2019-02-26,09:30:00\n")
    assert market.load_prices("SVA",tmp_path)["trading_halt"] is None

