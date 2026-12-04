from datetime import date
from email.utils import formatdate
import time
import threading
from urllib.parse import urlsplit

import pytest
import requests

import consensus as c
import consensus_retry as retry
from market_data import _write_json


@pytest.mark.parametrize("http_status,header", [(429,"180"), (503,"date"), (429,None)])
def test_provider_embargo_survives_restart_and_respects_headers(tmp_path,monkeypatch,http_status,header):
    host=retry.HOSTS["spglobal"]
    monkeypatch.delitem(c._next,host,raising=False)
    now=int(time.time())
    monkeypatch.setattr(time,"time",lambda:now)
    reply=requests.Response()
    reply.status_code=http_status
    if header:reply.headers["Retry-After"]=formatdate(now+180,usegmt=True) if header=="date" else header
    seen=[]
    monkeypatch.setattr(requests,"get",lambda *a,**k:seen.append(a[0]) or reply)
    token=retry.DATA_DIR.set(tmp_path)
    try:
        with pytest.raises(retry.ProviderWait) as e:c.fetch("https://"+host+"/test")
        assert e.value.until==now+(180 if header else retry.FALLBACK_SECONDS)
        assert ("Retry-After" in e.value.basis)==bool(header)
        monkeypatch.delitem(c._hold,host,raising=False)
        with pytest.raises(retry.ProviderWait):c.fetch("https://"+host+"/other")
        assert len(seen)==1 and retry.gates(tmp_path)[host][0]==e.value.until
    finally:retry.DATA_DIR.reset(token)


def old_snapshot(tmp_path,symbol,stamp,**values):
    raw=dict(schema=c.SCHEMA,ticker=symbol,company_name="Example",checked=date.today().isoformat(),
             checked_epoch=stamp,status="error",sources={"factset":[],"yahoo":[]},errors={"spglobal":"429 Client Error: Too Many Requests"})
    raw.update(values)
    _write_json(tmp_path/"consensus"/(symbol+".json"),raw)
    return raw


def test_legacy_snapshot_and_csv_agree_queue_force_honors_newer_host_deadline(tmp_path):
    now=time.time()
    old_snapshot(tmp_path,"ABC",now-300)
    old_snapshot(tmp_path,"DEF",now-300,errors={"spglobal":"404 Not Found"})
    old_snapshot(tmp_path,"GHI",now-300,errors={"factset":"DNS lookup failed"})
    stamp=now+8000
    retry.embargo(tmp_path,retry.HOSTS["spglobal"],stamp,"Retry-After 8000")
    item=c.snapshot(tmp_path,"ABC")
    assert item["first_pass_complete"] and item["status"]=="retry" and item["retry_at"]==retry.utc(stamp)
    roster=[dict(ticker=t,cik="",name="Example") for t in ("ABC","DEF","GHI","XYZ")]
    a,b,d,p=c.audit(tmp_path,roster)
    assert (a["status"],b["status"],d["status"],p["status"])==("retry","no_coverage","error","pending")
    assert a["retry_at"]==item["retry_at"] and a["retry_sources"]=="spglobal" and not p["first_pass_complete"]
    queue=c.ConsensusQueue(tmp_path)
    assert queue.request("ABC","Example",True)["state"]=="retry" and not queue.urgent and queue.deferred["ABC"][0]==stamp


def test_retry_calls_only_the_unfinished_provider_and_keeps_ready_data(tmp_path,monkeypatch):
    now=time.time()
    source="https://finance.yahoo.com/quote/ABC/analysis/"
    value=c.row(date.today().year+1,"annual",None,"USD","Yahoo Finance",source)
    c.add(value,"eps",3.0,"EPS")
    raw=old_snapshot(tmp_path,"ABC",now-3700,sources={"factset":[],"yahoo":[value]},rows=[value],status="ready")
    assert c.snapshot(tmp_path,"ABC")["status"]=="ready" and c.due(raw)
    calls=[]
    monkeypatch.setattr(c,"fetch",lambda url:calls.append(urlsplit(url).hostname) or b"<html><h1>Example (ABC)</h1></html>")
    done=c.collect("ABC","Example",tmp_path)
    assert calls==[retry.HOSTS["spglobal"]] and not done["retry_sources"]
    assert done["status"]=="ready" and done["rows"][0]["eps"]==3 and done["sources"]["yahoo"]==[value]
    assert done["provider_states"]["spglobal"]["status"]=="no_coverage" and not done["errors"]


def test_another_ticker_skips_limited_provider_but_collects_available_hosts(tmp_path,monkeypatch):
    hold=time.time()+300
    retry.embargo(tmp_path,retry.HOSTS["spglobal"],hold,"HTTP 429 · Retry-After 300")
    calls=[]
    monkeypatch.setattr(c,"fetch",lambda url:calls.append(urlsplit(url).hostname) or b"<h1>Example (ABC)</h1>")
    item=c.collect("ABC","Example",tmp_path)
    assert set(calls)=={retry.HOSTS["factset"],retry.HOSTS["yahoo"]}
    assert item["status"]=="retry" and item["first_pass_complete"] and item["retry_at"]==retry.utc(hold)
    assert c.snapshot(tmp_path,"ABC")["provider_retries"]["spglobal"]["basis"]=="HTTP 429 · Retry-After 300"


def test_restarted_queue_wakes_at_persisted_deadline_without_frontend_polling(tmp_path,monkeypatch):
    old_snapshot(tmp_path,"ABC",time.time()-3700)
    until=time.time()+.45
    retry.embargo(tmp_path,retry.HOSTS["spglobal"],until,"Retry-After")
    event=threading.Event()
    calls=[]
    def fetch(url):
        calls.append((urlsplit(url).hostname,time.time()))
        event.set()
        return b"<html><h1>Example (ABC)</h1></html>"
    monkeypatch.setattr(c,"fetch",fetch)
    queue=c.ConsensusQueue(tmp_path)
    queue.start(lambda:[dict(ticker="ABC",name="Example")])
    try:assert event.wait(4)
    finally:
        queue.close()
        for thread in queue.threads:thread.join(2)
    assert len(calls)==1 and calls[0][0]==retry.HOSTS["spglobal"] and calls[0][1]>=until
    assert c.snapshot(tmp_path,"ABC")["status"]=="no_coverage"


def test_offline_migration_preserves_source_and_observation_date(tmp_path):
    from tools.migrate_consensus_retries import migrate
    from market_data import _read_json
    stamp=time.time()
    original=old_snapshot(tmp_path,"ABC",stamp)
    assert migrate(tmp_path)["changed"]==1
    assert not retry.gates(tmp_path)
    assert migrate(tmp_path,True)["status"]=={"retry":1}
    assert migrate(tmp_path,True)["changed"]==0
    assert retry.gates(tmp_path)[retry.HOSTS["spglobal"]][0]==stamp+retry.FALLBACK_SECONDS
    new=_read_json(tmp_path/"consensus"/"ABC.json")
    for k in ("sources","errors","checked_epoch","checked"):assert new[k]==original[k]
