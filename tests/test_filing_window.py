import gzip
import io
import json
from contextlib import closing
from datetime import date
from zipfile import ZipFile

import pytest

from filing_window import NAME, bounds, company_filings, company_window, connection, initialize, window_totals
from tools import collect_filing_window as worker


def columns(filings):
    return dict(zip(("accessionNumber","filingDate","form","primaryDocument","reportDate"),
                    map(list,zip(*filings))))


def test_inventory_includes_historical_pages_and_amendments_without_recount(tmp_path):
    start,end=bounds(date(2026,12,4))
    assert bounds(date(2024,2,29))[0]=="2021-02-28"
    assert company_window(tmp_path,"1")["inventory_status"]=="pending"
    first="0000000001-26-000003"
    second="0000000001-24-000002"
    old="0000000001-22-000001"
    page="CIK0000000001-submissions-001.json"
    raw=dict(cik=1,filings=dict(recent=columns([(first,end,"4/A","xslF345X05/owner.xml","")]),
        files=[dict(name=page,filingFrom="2022-01-01",filingTo="2024-12-31")]))
    buf=io.BytesIO()
    with ZipFile(buf,"w") as archive:
        archive.writestr("CIK0000000001.json",json.dumps(raw))
        archive.writestr(page,json.dumps(columns([(second,"2024-01-16","F-1","offering.htm",""),
                                                (old,"2022-08-11","20-F","annual.htm","")])))
    with ZipFile(buf) as archive, closing(connection(tmp_path/NAME)) as db:
        initialize(db)
        info=dict(cik="1",ticker="ABC")
        for _ in range(2):
            worker.index_issuer(db,tmp_path,archive,3,info,start,end)
        db.commit()
    pack=company_window(tmp_path,"0001",asof=end)
    assert pack["inventory_status"]=="indexed" and pack["listed"]==2
    assert pack["bodies_reviewed"]==0 and pack["filings_reviewed"]==0
    assert pack["filings"][0]["url"].endswith("/owner.xml")
    (tmp_path/"universe.csv").write_text("ticker,cik\nABC.A,1\nABC.B,1\n",encoding="utf-8")
    assert company_window(tmp_path,"abc-b",asof=end)["listed"]==2
    assert company_filings(tmp_path,"1",offset=1,limit=1,asof=end)["rows"][0]["accession"]==second
    assert window_totals(tmp_path,asof=end)["listed"]==2


def test_unavailable_historical_page_preserves_known_rows_and_pending_reason(tmp_path,monkeypatch):
    first="0000000001-26-000003"
    previous="0000000001-24-000002"
    page="CIK0000000001-submissions-001.json"
    raw=dict(cik=1,filings=dict(recent=columns([(first,"2026-11-01","8-K","one.htm","")]),
        files=[dict(name=page,filingFrom="2020-01-01",filingTo="2025-12-30")]))
    folder=tmp_path/"submissions";folder.mkdir()
    (folder/"1.json.gz").write_bytes(gzip.compress(json.dumps(raw).encode()))
    def unavailable(_):raise OSError("source timeout")
    monkeypatch.setattr(worker,"get",unavailable)
    with closing(connection(tmp_path/NAME)) as db:
        initialize(db)
        db.execute(worker.UPSERT,("1",previous,"2024-05-01","10-K","","https://example.org/known",0))
        worker.index_issuer(db,tmp_path,None,0,dict(cik="1",ticker="ABC"),"2023-12-01","2026-12-01")
        db.commit()
    pack=company_window(tmp_path,"1",asof="2026-12-01")
    assert pack["inventory_status"]=="partial" and "timeout" in pack["note"] and pack["listed"]==2


def submission(acc):
    def part(kind,name,body):
        return (f"<DOCUMENT>\n<TYPE>{kind}\n<FILENAME>{name}\n<TEXT>\n"+body+
                "\n</TEXT>\n</DOCUMENT>\n")
    return (f"<SEC-DOCUMENT>{acc}.txt\n<SEC-HEADER>\nPUBLIC DOCUMENT COUNT:\t3\n</SEC-HEADER>\n"+
            part("8-K","results.htm","<p>Our two largest customers accounted for 42 percent of annual sales.</p>")+
            part("EX-10.1","supply.htm","<p>On May 1 we entered into a supply agreement with Buyer for $50 million.</p>")+
            part("GRAPHIC","logo.jpg","xx")+"\n</SEC-DOCUMENT>").encode()


def test_all_exhibits_checked_and_evidence_bound_to_source(tmp_path,monkeypatch):
    import guidance,sector_watch
    routed=[]
    monkeypatch.setattr(guidance,"record_document",lambda *a,**kw:routed.append(a[3]))
    monkeypatch.setattr(sector_watch,"extract_document",lambda *a:None)
    acc="0000000001-26-000003"
    day="2026-12-01"
    (tmp_path/"texts").mkdir()
    with closing(connection(tmp_path/NAME)) as db:
        initialize(db)
        db.execute("INSERT INTO issuers VALUES('1','ABC','indexed','2026-12-02','','','x')")
        db.execute(worker.UPSERT,("1",acc,day,"8-K","","https://www.sec.gov/Archives/edgar/data/1/results.htm",1))
        rec=dict(db.execute("SELECT * FROM filings").fetchone())
        with pytest.raises(ValueError):
            worker.document_parts(submission(acc).replace(b"COUNT:\t3",b"COUNT:\t4"),rec)
        for _ in range(2):
            worker.inspect_remote(db,tmp_path,tmp_path,rec,fetch=lambda _:submission(acc))
    pack=company_window(tmp_path,"1",asof=day)
    assert pack["manifests_reviewed"]==pack["bodies_reviewed"]==pack["filings_reviewed"]==1
    assert pack["exhibits_reviewed"]==pack["exhibits_listed"]==1
    assert set(r.split("/")[-1] for r in routed)=={"results.htm","supply.htm"}
    assert any(row["topic"]=="customers" and row["source"].endswith("supply.htm") for row in pack["evidence"])
    assert any(row["field"]=="customer_name" and row["value"]=="Buyer" for row in pack["terms"])
    assert pack["filings"][0]["attachments"][0]["url"].endswith("/supply.htm")
    assert company_window(tmp_path,"1",asof="2026-11-30")["listed"]==0


def test_terms_keep_contracts_and_denominators_in_their_own_sentence():
    from filing_terms import extract
    statements=[
        "Our warrants are exercisable for 2 million common shares, with 8 million common shares outstanding immediately before exercise.",
        "We plan to expand production capacity by 30,000 wafers per month at our new plant.",
        "We entered into a supply agreement with BuyerCo for a term of 5 years.",
        "The supply agreement may be terminated if contractual thresholds are not met.",
    ]
    fields={key:value for topic,key,loc,label,value,quote in extract(statements)}
    assert fields["full_exercise_dilution"].startswith("20.00%")
    assert fields["added_capacity"]=="30,000 wafers per month" and "capacity_at_completion" not in fields
    assert fields["contract_term"]=="5 years" and "contract_change" not in fields
    separate=["These warrants are exercisable for 2 million common shares.",
              "The Company reported 8 million common shares outstanding immediately before exercise."]
    assert not any(key=="full_exercise_dilution" for _,key,*_ in extract(separate))
    exercised="In August 2026, all outstanding Pre-Funded Warrants were exercised by the holder, and the Company issued 526,314 ordinary shares."
    settled={key:value for _,key,_,_,value,_ in extract([exercised])}
    assert settled["shares_issued_on_exercise"]=="526,314" and "all outstanding" in settled["outstanding_balance"]


def test_structured_ownership_matches_registered_issuer_accession_and_date(tmp_path):
    import sqlite3
    from tools.index_filing_receipts import refresh
    start,end=bounds()
    acc="0000000001-26-000003"
    with sqlite3.connect(tmp_path/"insider_activity.sqlite3") as source:
        source.execute("CREATE TABLE forms(accession,filed,source)")
        source.execute("INSERT INTO forms VALUES (?,?,?)",(acc,end,
            f"https://www.sec.gov/Archives/edgar/data/1/{acc.replace('-','')}/{acc}-index.htm"))
    with closing(connection(tmp_path/NAME)) as db:
        initialize(db)
        for cik in ("1","2"):
            db.execute("INSERT INTO issuers VALUES(?,?, 'indexed', '', '', '', '')",(cik,cik))
            db.execute(worker.UPSERT,(cik,acc,end,"4","","",2))
        db.commit()
        refresh(db,tmp_path)
        refresh(db,tmp_path)
    assert company_window(tmp_path,"1")["structured_ownership"]==1
    assert company_window(tmp_path,"2")["structured_ownership"]==0
    assert window_totals(tmp_path)["bodies_reviewed"]==0


def test_daily_feed_recovers_primary_and_contract_without_per_filing_http(tmp_path,monkeypatch):
    import tarfile
    import guidance,sector_watch
    from tools.restore_filing_feeds import restore
    from tools.collect_research_filings import retry_seconds
    from email.utils import formatdate
    import time
    assert retry_seconds("95")==95
    assert 57<=retry_seconds(formatdate(time.time()+60,usegmt=True))<=60
    monkeypatch.setattr(guidance,"record_document",lambda *args,**kwargs:None)
    monkeypatch.setattr(sector_watch,"extract_document",lambda *args:None)
    acc="0000000001-26-000003"
    day="2026-12-01"
    raw=submission(acc).split(b"</SEC-HEADER>\n",1)[1].replace(b"</SEC-DOCUMENT>",b"</SUBMISSION>")
    raw=(f"<SUBMISSION>\n<ACCESSION-NUMBER>{acc}\n<PUBLIC-DOCUMENT-COUNT>3\n".encode()+raw).replace(b"\n",b"\r")
    raw=raw.replace(b"<SUBMISSION>\r",b"<SUBMISSION>\n",1)
    archive=tmp_path/"one.tar.gz"
    with tarfile.open(archive,"w:gz") as out:
        info=tarfile.TarInfo("./"+acc+".nc");info.size=len(raw)
        out.addfile(info,io.BytesIO(raw))
    (tmp_path/"texts").mkdir()
    with closing(connection(tmp_path/NAME)) as db:
        initialize(db)
        db.execute("INSERT INTO issuers VALUES('1','ABC','indexed','','','','')")
        db.execute(worker.UPSERT,("1",acc,day,"8-K","","https://www.sec.gov/example.htm",1))
        db.commit()
        assert restore(db,tmp_path,tmp_path,day,archive)==(1,1)
        assert restore(db,tmp_path,tmp_path,day,archive)==(0,0)
    assert company_window(tmp_path,"1",asof=day)["filings_reviewed"]==1
