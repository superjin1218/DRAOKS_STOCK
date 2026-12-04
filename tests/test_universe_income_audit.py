import sqlite3
import zipfile

from tools.audit_universe_income import audit_facts,eps_changes,filing_index
from market_data import _reporting_currency


def obs(start, end, value, filed="2026-02-20", currency="USD", priority=0):
    return dict(metric="cash_income", start=start, end=end, value=str(value), filed=filed,
                source=f"https://www.sec.gov/{filed}/{end}", currency=currency, priority=str(priority),
                fiscal_year_end=end=="2025-12-31")


def test_exact_year_and_explicit_quarters_are_reconciled_separately():
    facts=[obs(start,end,amount) for start,end,amount in (
        ("2025-01-01","2025-03-31",1), ("2025-04-01","2025-06-30",2),
        ("2025-07-01","2025-09-30",3), ("2025-10-01","2025-12-31",4),
        ("2025-01-01","2025-12-31",11))]
    result=audit_facts(facts,"2026-03-02","2025-12-31")
    assert (result["재무판정"],result["산식"],result["분모일수"])==("양수","연간 공시 원액",365)
    assert result["명시4분기합계"]==10 and result["연간대비차이"]==1
    assert result["최근연속보통주분기수"]==4 and "0.5%" in result["확인사항"]


def test_stale_loss_remains_distinct_from_missing_and_same_day_filing():
    facts=[obs("2025-01-01","2025-12-31",-20),
           obs("2026-07-01","2026-09-30",5,filed="2026-12-02")]
    result=audit_facts(facts,"2026-12-02","2026-09-30")
    assert result["재무판정"]=="적자" and result["보통주순이익_TTM"]==-20
    assert result["재무기준일"]=="2025-12-31" and "재무 230일 초과" in result["확인사항"]
    assert "SEC 정기보고" in result["확인사항"]
    assert audit_facts(facts[1:],"2026-12-02","")["재무판정"]=="손익 원표 없음"


def test_standalone_halfyear_never_counts_as_two_quarters():
    result=audit_facts([obs("2025-01-01","2025-06-30",20,filed="2025-09-10")],"2026-01-12","")
    assert result["재무판정"]=="보통주 TTM 미확인" and result["재무기준일"]=="2025-06-30"
    assert result["최근연속보통주분기수"]==0
    assert "보통주순이익_TTM" not in result


def test_reporting_currency_follows_current_income_when_legacy_revenue_tag_ends():
    old={**obs("2017-01-01","2017-12-31",77,filed="2018-04-01",currency="EUR"),"metric":"revenue"}
    recent={**obs("2025-01-01","2025-12-31",500),"metric":"operating_income"}
    future={**obs("2026-01-01","2026-09-30",90,filed="2026-11-30",currency="CHF"),"metric":"revenue"}
    assert _reporting_currency([old,recent,future],"2026-07-01")=="USD"
    assert _reporting_currency([old,recent],"2019-07-01")=="EUR"


def test_periodic_and_6k_inventory_preserve_filing_date_and_evidence(tmp_path):
    with sqlite3.connect(tmp_path/"filing_research.sqlite3") as db:
        db.execute("CREATE TABLE filings(cik,form,period,filed,url)")
        db.executemany("INSERT INTO filings VALUES('1',?,?,?,?)",[
            ("20-F","2025-12-31","2026-04-30","annual"),
            ("6-K","2026-10-30","2026-11-10","event"),
            ("20-F/A","2025-12-31","2026-12-02","on-price-day"),
            ("10-Q","2026-12-31","2026-11-12","incorrect-period")])
    notes=filing_index(tmp_path,"2026-12-02")["1"]
    assert notes=={"financial":("2025-12-31","2026-04-30","annual"),"6K":("2026-11-10","event")}


def test_eps_delta_unions_note_block_and_issuer_files_across_share_classes(tmp_path):
    for archive,id_ in (("shareholder_eps.zip","123"),("shareholder_allocations.zip","234")):
        with zipfile.ZipFile(tmp_path/archive,"w") as z:
            z.writestr(id_+"/facts.csv","")
            z.writestr("manifest.json","{}")
    (tmp_path/"345").mkdir()
    (tmp_path/"345"/"shareholder_supplement.csv").write_text("",encoding="utf-8")
    (tmp_path/"universe.csv").write_text("ticker,cik\nAA,123\nAA.B,123\nBB,234\nCC,345\nDD,456\n",encoding="utf-8")
    assert eps_changes(tmp_path,tmp_path/"prior.csv","2000-01-01T00:00:00+00:00")=={"AA","AA.B","BB","CC"}
