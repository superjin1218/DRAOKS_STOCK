from datetime import date,datetime,timezone

import pytest

from market_data import _csv,_write_csv
from tools import collect_listing_closes as closes


def stamp(day):
    return int(datetime.fromisoformat(day+"T14:30:00+00:00").timestamp())


def test_uses_completed_sessions_exact_share_class_and_observed_positive_prices():
    sessions={"2026-11-27","2026-11-30","2026-12-01","2026-12-02"}
    result={"BRK-B":dict(symbol="BRK-B",timestamp=[stamp(d) for d in
            ("2026-11-27","2026-11-28","2026-11-30","2026-12-01","2026-12-02","2026-12-03")],
            close=[1,2,float("inf"),0,4,9])}
    assert closes.observations("BRK.B",result,sessions,"2026-11-30")==([("2026-12-02",4)],"observed")
    assert closes.observations("BRK.A",result,sessions)[1]=="provider_omitted"
    result["BRK-B"]["symbol"]="BRK-A"
    assert closes.observations("BRK.B",result,sessions)[1]=="provider_omitted"


def test_backfill_skips_full_histories_resumes_and_does_not_invent_an_untraded_issue(tmp_path,monkeypatch):
    data=tmp_path/"data"
    _write_csv(data/"universe.csv",("ticker","exchange"),[dict(ticker=t,exchange="NYSE") for t in ("FULL","BRK.B","NEW")])
    _write_csv(data/"prices"/"FULL.csv",("date","close"),[dict(date="2025-08-14",close=9)])
    _write_csv(data/"listing_symbol_changes.csv",("ticker","effective"),[dict(ticker="NEW",effective="2025-08-15")])
    monkeypatch.setattr(closes,"completed_session",lambda:date(2025,8,14))
    monkeypatch.setattr(closes,"refresh_listing_halts",lambda data:[])
    monkeypatch.setattr(closes.time,"sleep",lambda _:None)
    seen=[]
    def download(session,symbols):
        seen.append(symbols)
        return {s:dict(symbol=s,timestamp=[stamp("2025-08-14")],close=[3]) for s in symbols}
    monkeypatch.setattr(closes,"download",download)
    result=closes.collect(data)
    assert seen==[["BRK-B"]] and result=={"individual":1,"spark":1,"awaiting_first_completed_session":1}
    assert _csv(data/"listing_closes"/"BRK.B.csv")==[{"date":"2025-08-14","close":"3"}]
    assert not (data/"listing_closes"/"NEW.csv").exists()
    closes.collect(data)
    assert all("BRK-B" not in symbols and "FULL" not in symbols for symbols in seen[1:])
    monkeypatch.setenv("YAHOO_AUTHORIZED","0")
    assert closes.collect(data)=={}


def test_provider_retry_after_is_honored_without_requesting_another_symbol(monkeypatch):
    from unittest.mock import Mock
    limited=Mock(status_code=429,headers={"Retry-After":"8"})
    response=Mock(status_code=200)
    response.json.return_value={"CCL":{"symbol":"CCL"}}
    client=Mock()
    client.get.side_effect=[limited,response]
    waits=[]
    monkeypatch.setattr(closes.time,"sleep",waits.append)
    assert closes.download(client,["CCL"])=={"CCL":{"symbol":"CCL"}}
    assert waits==[8] and len(client.get.call_args_list)==2
    assert all(call.kwargs["params"]["symbols"]=="CCL" for call in client.get.call_args_list)


def test_primary_halt_start_early_close_resumption_and_complete_feed_removal():
    head='<rss xmlns:h="http://www.nasdaqtrader.com/"><channel><description>NASDAQ Trade Halts</description>'
    when='<pubDate>Fri, 28 Nov 2025 16:00:00 GMT</pubDate>'
    item=('<item><h:IssueSymbol>ABC</h:IssueSymbol><h:HaltDate>11/26/2025</h:HaltDate>'
          '<h:HaltTime>19:50:00</h:HaltTime><h:ReasonCode>T12</h:ReasonCode>'
          '<h:ResumptionDate>11/28/2025</h:ResumptionDate><h:ResumptionTradeTime>13:30:00</h:ResumptionTradeTime></item>')
    feed=head+when+'<h:numItems>1</h:numItems>'+item+'</channel></rss>'
    roster=[dict(ticker="ABC",cik="42",exchange="NYSE")]
    before=datetime(2025,11,28,16,tzinfo=timezone.utc)
    r=closes.parse_halts(feed,roster,now=before)[0]
    assert r["active"]=="1" and r["first_halted_session"]=="2025-11-28" and r["first_resumed_session"]=="2025-12-01"
    assert closes.parse_halts(feed,roster,now=before.replace(hour=19))[0]["active"]=="0"
    empty=head+when.replace("16:00","18:00")+'<h:numItems>0</h:numItems></channel></rss>'
    absent=closes.parse_halts(empty,roster,[r],now=before)[0]
    assert absent["active"]=="0" and absent["last_seen"]==r["as_of"] and absent["resume_date"]==r["resume_date"]
    with pytest.raises(ValueError):
        closes.parse_halts(empty.replace(">0<",">1<"),roster,[r],now=before)
