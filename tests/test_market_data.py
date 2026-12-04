import pytest

import market_data as m


def test_atomic_snapshot_retries_windows_reader_lock(tmp_path,monkeypatch):
    path=tmp_path/"snapshot.csv"
    path.write_bytes(b"old")
    replace=m.os.replace
    attempts=[]
    def replace_after_read(src,dest):
        assert path.read_bytes()==b"old"
        attempts.append(src)
        if len(attempts)==1:
            error=PermissionError("snapshot is open")
            error.winerror=32
            raise error
        replace(src,dest)
    monkeypatch.setattr(m.os,"replace",replace_after_read)
    m._atomic(path,b"new")
    assert path.read_bytes()==b"new" and len(attempts)==2
    assert list(tmp_path.iterdir())==[path]


def test_security_filter_uses_instrument_description_only():
    src = "Symbol|Security Name|Test Issue|ETF|NextShares\n"
    for ticker,kind in (("LRCX","Common Stock"),("ARM","American Depositary Shares"),
                        ("ASML","New York Registry Shares"),("GOOG","Class C Capital Stock"),
                        ("AWW","Warrant to purchase Common Stock"),("PR","Preferred Stock"),
                        ("F","Closed End Fund")):
        src += f"{ticker}|Rights Equipment - {kind}|N|N|N\n"
    src+="QQQ|Example - Common Shares|N|Y|N\n"
    assert [r["ticker"] for r in m.parse_universe(src,{})]==["LRCX","ARM","ASML","GOOG"]


def test_quarter_and_point_in_time():
    def fact(metric,start,end,filed,value):
        return dict(metric=metric,start=start,end=end,filed=filed,value=value,currency="USD",source="SEC",priority=0)
    rows=[]
    for start,end,filed in (("2023-01-01","2023-03-31","2023-05-01"),
                            ("2023-04-01","2023-06-30","2023-08-01"),
                            ("2023-07-01","2023-09-30","2023-11-01"),
                            ("2024-01-01","2024-03-31","2024-05-01")):
        rows+= [fact("revenue",start,end,filed,10),fact("income",start,end,filed,2)]
    for metric,ytd,annual in [("revenue",30,40),("income",6,8)]:
        rows += [fact(metric,"2023-01-01","2023-09-30","2023-11-01",ytd),
                 fact(metric,"2023-01-01","2023-12-31","2024-02-01",annual)]
    rows.append(dict(fact("shares","","2023-12-31","2024-02-01",5),currency="shares"))
    # Post-quarter restatement is visible in reported charts but cannot change March valuation.
    rows.append(fact("revenue","2023-07-01","2023-09-30","2024-05-01",20))
    prices=dict(history=[dict(date="2024-03-28",close=16)])
    out=m.financial_rows(rows,prices,{"ordinary_single_class":True})
    assert next(r["revenue"] for r in out if r["date"]=="2023-12-31")==10
    assert out[-1]["psr"]==2 and out[-1]["per"]==10
    assert m.financial_rows(rows,prices,{"ordinary_single_class":False})[-1]["per"] is None
    eu_rows=[dict(r,currency="EUR") if r["currency"]=="USD" else r for r in rows]
    eu_prices=dict(prices,eur_usd={"2024-03-28":1.25})
    basis={"currency":"EUR","valid_from":"2020-01-01","ordinary_shares_per_quote":2}
    assert m.financial_rows(eu_rows,eu_prices,{"valuation_basis":basis})[-1]["per"]==4


def test_price_import_validation_and_cache(tmp_path,monkeypatch):
    data=b"Date,Open,High,Low,Close,Adj Close,Volume\n2024-03-26,5,5,4,5,4.5,100\n2024-03-28,6,6,5,6,5.5,120\n"
    v=m.import_prices("T",data,tmp_path)
    assert v["quote"]["change"]==1 and v["quote"]["change_pct"]==pytest.approx(20)
    with pytest.raises(ValueError):
        m.import_prices("T",data+b"2024-03-29,0,0,0,-1,0,0",tmp_path)
    with pytest.raises(ValueError):
        m.load_prices("../T",tmp_path)
    monkeypatch.setenv("YAHOO_AUTHORIZED","0")
    assert m.refresh_prices("T",tmp_path)==v


def test_segments_require_one_axis_and_reconciled_totals():
    def context(id,member=None,axis="us-gaap:StatementBusinessSegmentsAxis"):
        dim=f'<xbrldi:explicitMember dimension="{axis}">{member}</xbrldi:explicitMember>' if member else ""
        return f'<xbrli:context id="{id}"><xbrli:startDate>2026-01-01</xbrli:startDate><xbrli:endDate>2026-03-31</xbrli:endDate>{dim}</xbrli:context>'
    def revenue(id,v):
        return f'<ix:nonFraction contextRef="{id}" name="us-gaap:Revenues" unitRef="USD" scale="6">{v}</ix:nonFraction>'
    doc=context("all")+context("a","x:GraphicsMember")+context("b","x:ComputeMember")+context("g","x:AsiaMember","srt:GeographicAreaAxis")
    doc+=revenue("all",100)+revenue("a",30)+revenue("b",70)+revenue("g",100)
    f={"url":"https://www.sec.gov","report":"2026-03-31"}
    assert [r["pct"] for r in m.parse_segments(doc,f)]==[70,30]
    assert not m.parse_segments(doc.replace('>70<','>60<'),f)


def test_pre_revenue_operating_loss_remains_visible():
    rows=[dict(metric="operating_income",start="2025-01-01",end="2025-03-31",filed="2025-05-01",
               value=-500,currency="USD",source="SEC",priority=0)]
    out=m.financial_rows(rows,{}, {})[0]
    assert out["operating_income"]==-500 and out["revenue"] is None and out["operating_margin"] is None


def test_form4_filter_and_corrected_trade():
    def tx(code,qty):
        return f'<nonDerivativeTransaction><securityTitle><value>Common Stock</value></securityTitle><transactionDate><value>2025-01-01</value></transactionDate><transactionCoding><transactionCode>{code}</transactionCode></transactionCoding><transactionAmounts><transactionShares><value>{qty}</value></transactionShares><transactionPricePerShare><value>2</value></transactionPricePerShare></transactionAmounts></nonDerivativeTransaction>'
    prefix="<ownershipDocument><reportingOwner><reportingOwnerId><rptOwnerName>Person</rptOwnerName><rptOwnerCik>1</rptOwnerCik></reportingOwnerId></reportingOwner>"
    f={"url":"https://www.sec.gov","date":"2025-01-04","form":"4"}
    original=m.parse_form4((prefix+tx("S",1)+tx("F",9)+"</ownershipDocument>").encode(),f)
    amended=m.parse_form4((prefix+"<dateOfOriginalSubmission>2025-01-04</dateOfOriginalSubmission>"+tx("S",3)+"</ownershipDocument>").encode(),dict(f,form="4/A",date="2025-01-08"))
    rows,pending=m._combine_insiders([original,amended],"2024-01-01")
    assert not pending and len(rows)==1 and rows[0]["amount"]==6
