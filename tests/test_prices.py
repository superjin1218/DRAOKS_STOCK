import threading
import time
from email.utils import formatdate

import pytest
import requests

import market_data as market
from price_queue import PriceQueue, retry_seconds


def bar(day, close):
    return {"date":day,"close":close,"adj_close":close,"volume":100}


def test_incremental_update_and_split_rebuild(tmp_path,monkeypatch):
    periods=[]
    batches=[
        ([bar("2023-12-29",12),bar("2024-01-02",16)],{}),
        ([bar("2024-01-02",16),bar("2024-01-03",18)],{}),
        ([bar("2024-01-03",9),bar("2024-01-04",9)],{"2024-01-04":2}),
        ([bar("2023-12-29",6),bar("2024-01-02",8),bar("2024-01-03",9),bar("2024-01-04",9)],{"2024-01-04":2})
    ]
    def chart(ticker, period):
        periods.append(period)
        rows,splits=batches.pop(0)
        return rows,{"status":"Yahoo 조회","splits":splits}
    monkeypatch.delenv("YAHOO_AUTHORIZED",raising=False)
    monkeypatch.setattr(market,"_yahoo_chart",chart)
    for expected in (2,3,4):
        prices=market.refresh_prices("ABC",tmp_path)
        assert len(prices["history"])==expected
    assert [p.get("range") for p in periods]==["10y",None,None,"10y"]
    assert [p["close"] for p in prices["history"]]==[6,8,9,9]
    assert prices["splits"]=={"2024-01-04":2}
    assert prices["split_data_from"]=="2023-12-29"


def test_interrupted_split_metadata_commit(tmp_path,monkeypatch):
    original=market._write_json
    def interrupt(path,value):
        if path.suffix==".json":
            raise OSError("interrupted")
        original(path,value)
    meta={"status":"Yahoo 조회","splits":{"2024-01-02":2},"split_data_from":"2024-01-02"}
    with monkeypatch.context() as patch:
        patch.setattr(market,"_write_json",interrupt)
        with pytest.raises(OSError):
            market._store_prices("ABC",[bar("2024-01-02",9)],meta,tmp_path,full=True)
    result=market.load_prices("ABC",tmp_path)
    assert result["quote"]["price"]==9 and result["splits"]==meta["splits"]


def test_verified_close_replaces_providers_partial_same_day_quote(tmp_path):
    closes=[bar("2026-11-30",145),bar("2026-12-01",146),bar("2026-12-02",144),bar("2026-12-03",137)]
    meta={"partial_session":"2026-12-03","quote":{"price":137,"date":"2026-12-03T10:50:01-05:00"}}
    market._store_prices("ABC",closes,meta,tmp_path,full=True)
    source="https://api.nasdaq.com/api/quote/ABC/historical"
    file=tmp_path/"listing_closes"/"ABC.csv"
    market._write_csv(file,list(closes[0])+["source"],[*closes[:-1],{**bar("2026-12-03",142),"source":source}])
    import os
    stamp=(tmp_path/"prices"/"ABC.csv").stat().st_mtime+1
    os.utime(file,(stamp,stamp))
    prices=market.load_prices("ABC",tmp_path)
    assert prices["partial_session"]=="" and prices["history"][-1]["close"]==142
    assert prices["quote"]["price"]==142 and prices["quote"]["source"]==source


def test_exchange_close_overrides_rounded_vendor_bar_and_keeps_its_source(tmp_path):
    day="2026-12-02"
    source="https://api.nasdaq.com/api/quote/ABC/historical"
    (tmp_path/"universe.csv").write_text("ticker,cik\nABC,1\n",encoding="utf8")
    (tmp_path/"verified_listing_closes.csv").write_text(
        f"ticker,cik,date,close,volume,source\nABC,1,{day},0.0855,3198021,{source}\n",encoding="utf8")
    market._store_prices("ABC",[bar(day,.09)],{"quote":{"price":.09,"date":day+"T16:00:00-05:00"}},tmp_path,full=True)
    prices=market.load_prices("ABC",tmp_path)
    assert (prices["quote"]["price"],prices["quote"]["source"])==(.0855,source)
    assert prices["history"][-1]["volume"]==3198021


def test_rate_limit_is_shared_and_does_not_drop_cached_price(tmp_path):
    market.import_prices("ABC",b"Date,Close\n2024-01-02,12",tmp_path)
    q=PriceQueue(tmp_path)
    now=time.time()
    q.pending["XYZ"]=now
    response=requests.Response()
    response.status_code=429
    error=requests.HTTPError(response=response)
    for seconds in (60,300,900,900):
        q._finish("ABC",error,now)
        assert q.blocked_until==now+seconds
        assert q.info("ABC")["state"]==q.info("XYZ")["state"]=="retry"
    response.headers["Retry-After"]="1800"
    q._finish("XYZ",error,now)
    assert q.blocked_until==now+1800
    assert retry_seconds(formatdate(int(now)+400,usegmt=True),60,int(now))==400
    assert market.load_prices("ABC",tmp_path)["quote"]["price"]==12


def test_nonblocking_worker_deduplicates_and_publishes(tmp_path,monkeypatch):
    monkeypatch.setattr("consensus.fetch",lambda _url:"<html><body></body></html>")
    started,release=threading.Event(),threading.Event()
    calls=[]
    def refresh(symbol,data):
        calls.append(symbol)
        started.set()
        assert release.wait(3)
        market.import_prices(symbol,b"Date,Close\n2024-01-02,12",data)
    monkeypatch.delenv("YAHOO_AUTHORIZED",raising=False)
    monkeypatch.setattr(market,"refresh_prices",refresh)
    q=PriceQueue(tmp_path)
    q.start()
    try:
        q.request("ABC")
        assert started.wait(2)
        q.request("ABC",force=True)
        assert q.info("ABC")["state"]=="loading"
        release.set()
        deadline=time.monotonic()+3
        while q.info("ABC").get("state") and time.monotonic()<deadline:
            time.sleep(.01)
        q.request("ABC")
        assert not q.info("ABC") and calls==["ABC"]
        assert market.load_prices("ABC",tmp_path)["quote"]["price"]==12
    finally:
        release.set()
        q.close()


def test_worker_resumes_all_tickers_after_yahoo_cooldown(tmp_path,monkeypatch):
    monkeypatch.setattr("consensus.fetch",lambda _url:"<html><body></body></html>")
    calls=[]
    def refresh(symbol,data):
        calls.append((symbol,time.monotonic()))
        if len(calls)==1:
            response=requests.Response()
            response.status_code=429
            response.headers["Retry-After"]="1"
            raise requests.HTTPError(response=response)
        market.import_prices(symbol,b"Date,Close\n2024-01-03,16",data)
    monkeypatch.delenv("YAHOO_AUTHORIZED",raising=False)
    monkeypatch.setattr(market,"refresh_prices",refresh)
    market.import_prices("ABC",b"Date,Close\n2024-01-02,12",tmp_path)
    q=PriceQueue(tmp_path)
    q.start()
    try:
        q.request("ABC")
        deadline=time.monotonic()+4
        while q.info("ABC").get("state")!="retry" and time.monotonic()<deadline:
            time.sleep(.01)
        q.request("XYZ",force=True)
        assert q.info("XYZ")["state"]=="retry"
        assert market.load_prices("ABC",tmp_path)["quote"]["price"]==12
        while (q.info("ABC") or q.info("XYZ")) and time.monotonic()<deadline:
            time.sleep(.01)
        assert not q.info("ABC") and not q.info("XYZ")
        assert len(calls)==3 and calls[1][1]-calls[0][1]>=.99
        assert all(market.load_prices(t,tmp_path)["quote"]["price"]==16 for t in ("ABC","XYZ"))
    finally:
        q.close()
