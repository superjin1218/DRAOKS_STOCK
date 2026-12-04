import json

import pytest

import market_data as market


NAS = ("Symbol|Security Name|Test Issue|ETF|NextShares\n"
       "RS|Rights Equipment - Common Stock|N|N|N\n"
       "BD|Example Capital - Closed End Fund|N|N|N\n"
       "CEF|Example Fund - Closed End Fund|N|N|N\n"
       "ADW|Company - Class C-1 ADS (ADW)|N|N|N\n"
       "File Creation Time: 1203202606:00||||\n")
OTHER = ("ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Round Lot Size|Test Issue|NASDAQ Symbol\n"
         "CCL|Carnival Corporation Ltd. Common Shares|N|CCL|N|100|N|CCL\n"
         "BRK.B|Berkshire Hathaway Inc. New Common Stock|N|BRK.B|N|40|N|BRK.B\n"
         "TSM|Taiwan Semiconductor Manufacturing Company Ltd.|N|TSM|N|20|N|TSM\n"
         "PF|Preferred Bank Common Stock|N|PF|N|100|N|PF\n"
         "UUUU|Energy Fuels Inc Ordinary Shares (Canada)|A|UUUU|N|100|N|UUUU\n"
         "NEW|New Company Incorporated|A|NEW|N|100|N|NEW\n"
         "DCF|Fund Manager Incorporated Common Stock|N|DCF|N|100|N|DCF\n"
         "TEST|Example Inc.|N|TEST|N|100|Y|TEST\n"
         "ETF|Example Trust|N|ETF|Y|100|N|ETF\n"
         "OT|Other Venue Common Stock|P|OT|N|100|N|OT\n"
         "X$A|Example Depositary Shares|N|XpA|N|100|N|X-A\n"
         "X.W|Warrants of Example Inc.|N|X.WS|N|100|N|X+\n"
         "TVE|Tennessee Valley Authority|N|TVE|N|100|N|TVE\n"
         "GJT|Synthetic Fixed-Income Securities, Inc. Floating Rate Structured Repackaged Asset-Backed Trust Securities Certificates, Series 2006-3|N|GJT|N|100|N|GJT\n"
         "File Creation Time: 1203202606:00|||||||\n")


def test_lists_all_three_venues_without_identity_or_type_confusion(tmp_path,monkeypatch):
    cache=tmp_path/"data"
    cache.mkdir()
    (cache/"universe.csv").write_text(
        "ticker,name,cik,kind,exchange\nUUUU,Energy Fuels Inc,3,stock,NYSE American\n"
        "NEW,New Unrelated Corporation,9,stock,NYSE American\n",encoding="utf-8")
    (cache/"bdc_issuers.csv").write_text("cik\n7\n",encoding="utf-8")
    payloads={market.NASDAQ:NAS.encode(),market.OTHER_LISTED:OTHER.encode(),
              market.MAP:json.dumps({"data":[[1,"Carnival","CCL","NYSE"],[2,"Berkshire","BRK-B","NYSE"],
                                           [7,"Example Capital","BD","Nasdaq"],[8,"Conflict","NEW","AMEX"],
                                           [4,"Different issuer","NEW","NYSE"]]}).encode()}
    monkeypatch.setattr(market,"_get",payloads.__getitem__)
    monkeypatch.setattr(market,"_fund_register",lambda *args: set())
    names={"TSM":"TAIWAN SEMICONDUCTOR SPON ADS EACH REP 5 ORD","TVE":"TVA PREF STK 1/5/2029 USD25"}
    monkeypatch.setattr(market,"_nyse_instruments",lambda kind: names if kind=="EQUITY" else {"DCF":"Fund"})
    audit=[]
    rows={r["ticker"]:r for r in market.fetch_universe(cache,audit=audit)}
    assert set(rows)=={"RS","BD","CCL","BRK.B","TSM","PF","UUUU","NEW"}
    assert rows["RS"]["name"]=="Rights Equipment" and rows["PF"]["name"]=="Preferred Bank"
    assert rows["BRK.B"]["name"]=="Berkshire Hathaway Inc." and rows["BRK.B"]["cik"]=="2"
    assert rows["TSM"]["kind"]=="ADR"
    assert rows["UUUU"]["exchange"]=="NYSE American" and rows["UUUU"]["cik"]=="3"
    assert rows["NEW"]["exchange"]=="NYSE American" and not rows["NEW"]["cik"]
    assert len(audit)==18 and sum(row["decision"]=="included" for row in audit)==len(rows)
    for invalid in (OTHER.rsplit("File Creation Time:",1)[0],OTHER.replace("12032026","12022026"),
                    OTHER.replace("|A|","|N|"),OTHER.replace("CCL|Carnival","RS|Carnival").replace("|CCL|","|RS|")):
        payloads[market.OTHER_LISTED]=invalid.encode()
        with pytest.raises(ValueError):
            market.fetch_universe(cache)


def test_company_refresh_validates_both_payloads_and_the_exact_share_class(tmp_path,monkeypatch):
    sub = {"cik":"0001067983","tickers":["BRK-A","BRK-B"]}
    correct = {"cik":1067983}
    def reached_validated_facts(*args):
        raise StopIteration
    monkeypatch.setattr(market,"extract_facts",reached_validated_facts)
    for ticker in ("BRK.A","BRK.B"):
        with pytest.raises(StopIteration):
            market._prepare_company(ticker,"1067983",correct,sub,tmp_path/"1067983")
    for ticker,facts,submitted in (("BRK.C",correct,sub),("BRKB",correct,sub),
                                   ("BRK.A",{"cik":123},sub),("BRK.A",{},sub),
                                   ("BRK.B",correct,dict(sub,cik="9"))):
        with pytest.raises(ValueError):
            market._prepare_company(ticker,"1067983",facts,submitted,tmp_path/"1067983")
    (tmp_path/"listing_symbol_changes.csv").write_text("ticker,former_ticker,cik\nNEW,OLD,4\n")
    assert market.sec_submission_matches({"cik":4,"tickers":["OLD"]},"NEW","4",tmp_path)
    assert not market.sec_submission_matches({"cik":7,"tickers":["OLD"]},"NEW","7",tmp_path)
    assert not market.sec_submission_matches({"cik":4,"tickers":["OLDW"]},"NEW","4",tmp_path)


def test_missing_companyfacts_keeps_history_and_still_checks_filings(tmp_path,monkeypatch):
    import guidance
    import requests

    sub={"cik":"123","name":"Bank","tickers":["BANK"],"filings":{"recent":{"form":[]}}}
    response=requests.Response()
    response.status_code=404
    def fetch(url):
        if "/companyfacts/" in url:
            raise requests.HTTPError(response=response)
        return json.dumps(sub).encode()
    folder=tmp_path/"123"
    folder.mkdir()
    history=folder/"fundamentals.csv"
    history.write_text("date,revenue\n2025-09-30,112\n")
    seen=[]
    monkeypatch.setattr(market,"_get",fetch)
    monkeypatch.setattr(guidance,"refresh",lambda *args:None)
    monkeypatch.setattr(market,"_refresh_class_shares",lambda *args:None)
    monkeypatch.setattr(market,"_refresh_listing_cover",lambda *args,**kwargs:None)
    monkeypatch.setattr(market,"_documents",lambda cik,sub,folder,meta:seen.append(cik))
    monkeypatch.setattr(market,"load_company",lambda *args:{})
    market.sync_company("BANK","Bank","123",tmp_path)
    assert seen==["123"] and history.read_text()=="date,revenue\n2025-09-30,112\n"
    response.status_code=503
    with pytest.raises(requests.HTTPError):
        market.sync_company("BANK","Bank","123",tmp_path)
    assert seen==["123"]
