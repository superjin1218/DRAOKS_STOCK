import gzip
import hashlib
import json
import sqlite3

from tools.screen_semiconductor_roles import ROOT,location,rows,screen,validate


def test_semiconductor_roles_join_listing_filing_and_taxonomy():
    base=ROOT/"data"
    review=validate(base,ROOT/".cache"/"filing-research"/"texts")
    assert review["rows"]>=55 and review["issuers"]>=21
    assert review["new_taxonomy"]>=25
    assert location("https://example.org/Archives/edgar/data/6951/000162828026056699/example.htm") is None
    assert location("https://www.sec.gov/Archives/edgar/data/6951/invalid/report.htm") is None


def test_competitive_process_overlap_does_not_merge_components_services_or_projects():
    data=rows(ROOT/"data"/"semiconductor_roles.csv")
    def commercial(code):
        return {r["ticker"] for r in data if r["code"]==code and r["scope"]!="project"}
    assert {"LRCX","AMAT","ACMR"}<=commercial("SEMI.EQ.FE.DEP.PECVD")
    assert {"COHU","FORM"}<=commercial("SEMI.EQ.BE.TEST.PROBE")
    assert {"AMKR","IMOS"}<=commercial("SEMI.OSAT.TEST.SORT")
    assert commercial("SEMI.OSAT.TEST.SORT").isdisjoint(commercial("SEMI.EQ.BE.TEST.PROBE"))
    assert {"AEHR","TRT"}<=commercial("SEMI.EQ.BE.TEST.BURN")
    assert {"ICHR","UCTT"}<=commercial("SEMI.EQ.SUBSYS.FLUID")
    assert {"MKSI","AEIS"}<=commercial("SEMI.EQ.SUBSYS.POWER")
    assert {"ASML","VECO"}<=commercial("SEMI.EQ.BE.LITH")
    assert "VECO" not in commercial("SEMI.EQ.FE.LITH.EUV")
    assert "KLIC" in commercial("SEMI.EQ.BE.BOND.TCB")
    project=next(r for r in data if r["ticker"]=="AMAT" and r["code"]=="SEMI.EQ.BE.BOND.HYB")
    assert project["scope"]=="project" and "co-developed" in project["quote"]
    assert "CVV" not in commercial("SEMI.EQ.FE.DEP.CVD")


def test_full_roster_screen_distinguishes_index_from_text_and_evidence_from_keyword(tmp_path):
    data=tmp_path/"data";data.mkdir()
    (data/"universe.csv").write_text("ticker,cik\nABC,1\nXYZ,2\nNOSEC,\n")
    db=sqlite3.connect(data/"filing_research.sqlite3")
    db.execute("CREATE TABLE filings(cik TEXT,accession TEXT,filed TEXT,form TEXT,url TEXT,active INTEGER)")
    acc="0000000001-26-000001";base="https://www.sec.gov/Archives/edgar/data/1/000000000126000001/"
    db.executemany("INSERT INTO filings VALUES (?,?,?,?,?,1)",[("1",acc,"2026-03-01","10-K",base+"abc.htm"),
                   ("2","0000000002-26-000001","2026-03-01","10-K",base+"other.htm")])
    db.commit();db.close()
    cache=tmp_path/"texts";cache.mkdir()
    def write(name,content):
        (cache/name).write_bytes(gzip.compress(json.dumps(content).encode()))
    exhibit=base+"ex991.htm";key=hashlib.sha256(exhibit.encode()).hexdigest()[:14]
    write(acc+".json.gz",["We buy wafer probe cards from a supplier."])
    write(acc+".exhibits.json.gz",[{"url":exhibit}]);write(acc+".exhibit."+key+".json.gz",["Supplier of semiconductor probe cards."])
    output=tmp_path/"candidates.csv";report=screen(data,cache,output)
    assert (report["listings"],report["indexed_issuers"],report["screened_issuers"])==(3,2,1)
    assert report["screened_filings"]==report["screened_exhibits"]==report["term_match_issuers"]==1
    candidates=rows(output)
    assert {r["source"] for r in candidates}=={exhibit,base+"abc.htm"}
    assert all("scope" not in r and "code" not in r for r in candidates)


def test_technology_producer_customer_and_stage_are_distinguished():
    data=ROOT/"data"
    roles=rows(data/"semiconductor_roles.csv")
    by={t:{r["code"] for r in roles if r["ticker"]==t} for t in {r["ticker"] for r in roles}}
    assert {"SEMI.DES.IP.NOC","SEMI.DES.EDA.INTEG"}<=by["AIP"]
    assert "SEMI.DES.IP.NOC" in by["ARM"] and "SEMI.DES.SWITCH.PCIE" not in by["AIP"]
    for t in ("ALAB","AVGO","MRVL","MCHP"):assert "SEMI.DES.SWITCH.PCIE" in by[t]
    assert {"SEMI.FAB.DRAM.HBM","SEMI.FAB.DRAM","SEMI.FAB.NAND"}<=by["SKHY"] & by["MU"]
    assert {"SEMI.MAT.WAFER.INP","SEMI.MAT.WAFER.GAAS","SEMI.MAT.WAFER.GE"}<=by["AXTI"]
    assert not by["MU"] & by["AXTI"]
    assert {"SEMI.DES.ANALOG.AMPL","SEMI.DES.ANALOG.CONV"}<=by["ADI"] & by["TXN"]
    assert by["POET"]=={"TECH.NET.OPT.ENGINE"}
    assert "TECH.INFRA.HPCLEASE.INFERENCE" in by["CBRS"]
    assert "TECH.INFRA.AIINTEGRATION" in by["PENG"] and not any("HPCLEASE" in c for c in by["PENG"])
    listed_peers=rows(data/"filing_verified_roles.csv")+rows(data/"semiconductor_external_roles.csv")
    assert not any(r["code"].startswith("SEMI.MAT.WAFER") for r in listed_peers if r["ticker"]=="COHR")
    coverage=rows(data/"semiconductor_coverage.csv")
    assert sum(r["initial_broad"]=="1" for r in coverage)==48
    assert all(int(r["verified_roles"])>0 for r in coverage if r["initial_broad"]=="1")


def test_documented_product_beats_opponent_or_market_language():
    from tools.semiconductor_products import choose
    doc=dict(url="https://www.sec.gov/report",filed="2026-01-10",form="10-K")
    source="Our portfolio includes optical transceivers for cloud customers."
    rule={"pattern":"optical transceivers"}
    assert not choose([(doc,["Our competitors offer optical transceivers."])],rule)
    assert choose([(doc,["Our competitors offer optical transceivers.",source])],rule)==(doc,source)


def test_fab_consumables_and_process_delivery_modules_have_distinct_issuer_evidence():
    from tools.screen_semiconductor_roles import TERMS
    base=ROOT/"data"
    roles=rows(base/"semiconductor_roles.csv")
    by={s:{r["code"] for r in roles if r["ticker"]==s} for s in {"ENTG","ICHR","UCTT","MKSI","LITE","AMKR","KLIC","AEHR","FORM"}}
    assert {"SEMI.MAT.CMP.SLURRY","SEMI.MAT.CMP.PAD","SEMI.MAT.CMP.CLEAN","SEMI.MAT.CMP.BRUSH",
            "SEMI.HANDLE.WAFER","SEMI.HANDLE.RETICLE","SEMI.EQ.SUBSYS.FILTER.LIQ","SEMI.EQ.SUBSYS.FILTER.GAS"}<=by["ENTG"]
    assert not any(c.startswith(("SEMI.MAT.WAFER","SEMI.EQ.FE.CMP")) for c in by["ENTG"])
    assert "SEMI.EQ.SUBSYS.FLUID.LIQ" in by["ENTG"] & by["ICHR"] & by["UCTT"]
    assert "SEMI.EQ.SUBSYS.FLUID.GAS" in by["MKSI"] & by["ICHR"] & by["UCTT"]
    assert "SEMI.EQ.SUBSYS.FLUID.VALVE" in by["ENTG"] & by["ICHR"]
    assert "SEMI.OSAT.PACK.WIRE" in by["AMKR"] and "SEMI.EQ.BE.WIRE.WEDGE" in by["KLIC"]
    assert "SEMI.EQ.BE.WIRE.WEDGE" not in by["AMKR"] and "SEMI.OSAT.PACK.WIRE" not in by["KLIC"]
    assert {"SEMI.EQ.BE.TEST.BURN.WAFER","SEMI.EQ.BE.TEST.BURN.PKG"}<=by["AEHR"]
    assert "SEMI.EQ.BE.TEST.THERMAL" in by["FORM"]
    assert {"SEMI.FAB.PIC","SEMI.FAB.VCSEL","SEMI.FAB.PHOTO","TECH.NET.OPT"}<=by["LITE"]
    assert TERMS.search("Our customers purchase CMP polishing pads.")  # discovery only
    active={r["ticker"] for r in roles}
    assert {"CMC","CCMP"}.isdisjoint(active)
    onto=next(r for r in rows(base/"universe.csv") if r["ticker"]=="ONTO")
    assert (onto["exchange"],onto["cik"])==("NYSE","704532")
    assert {r["code"] for r in rows(base/"filing_verified_roles.csv") if r["ticker"]=="ONTO" and r["cik"]==onto["cik"]} >= {
        "SEMI.EQ.CONTROL.INSP.PKG","SEMI.EQ.CONTROL.MET.OPT"}
    assert not any(r["cik"]==onto["cik"] for r in rows(base/"semiconductor_external_roles.csv"))


def test_removed_listing_or_reused_symbol_does_not_republish_old_issuer(tmp_path):
    from market_data import _write_csv
    from tools.semiconductor_products import FIELDS,publish
    _write_csv(tmp_path/"universe.csv",["ticker","cik"],[{"ticker":"XYZ","cik":"199"}])
    retired=[{**dict.fromkeys(FIELDS,"old"),"ticker":t,"cik":"100"} for t in ("CCMP","XYZ")]
    _write_csv(tmp_path/"semiconductor_roles.csv",FIELDS,retired)
    with sqlite3.connect(tmp_path/"filing_research.sqlite3") as db:
        db.execute("CREATE TABLE issuers(ticker TEXT,sic TEXT)")
    assert publish(tmp_path,tmp_path)["roles"]==0
    assert rows(tmp_path/"semiconductor_roles.csv")==rows(tmp_path/"semiconductor_coverage.csv")==[]
