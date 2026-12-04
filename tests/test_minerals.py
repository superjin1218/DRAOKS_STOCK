import csv
from pathlib import Path

import minerals
from tools.build_mineral_roles import review_coverage
from market_data import _write_csv


DATA=Path(__file__).resolve().parents[1]/"data"


def read(name):
    with (DATA/name).open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))


def test_commodity_roles_do_not_cross_buyers_byproducts_or_process_stages():
    claim="Aranzazu is our underground copper mine that produces gold and silver as a by-product."
    assert minerals.evidence(claim,"GOLD","BY") and minerals.evidence(claim,"SILVER","BY")
    assert not minerals.evidence(claim,"COPPER","BY")
    conc="The Company produces gold doré as well as copper, silver, lead and zinc concentrates."
    assert not minerals.evidence(conc,"GOLD","CONC")
    assert all(minerals.evidence(conc,k,"CONC") for k in ("COPPER","SILVER","LEAD","ZINC"))
    assert not minerals.evidence("We purchase uranium from our suppliers for conversion and use in our reactors.","URANIUM","MINE")
    assert not minerals.evidence("The Company holds a 10% royalty on a gold mine where our partners conduct exploration.","GOLD","EXP")
    assert not minerals.evidence("The Snow Lake Lithium Project does not have the scale to make it an attractive exploration project for our business.","LI","EXP")
    exit_text="We made a strategic decision to pivot our primary focus away from lithium exploration and toward uranium projects."
    assert minerals.exited_exploration(exit_text)=={"LI"}
    assert not minerals.evidence(exit_text,"LI","EXP")


def test_each_exported_role_has_a_valid_source_and_reconciled_stage():
    defs={r["code"]:r for r in minerals.taxonomy()}
    assert all(r["parent"]=="MAT.MIN" or r["parent"] in defs for r in defs.values())
    for r in read("mineral_roles.csv")+read("mineral_external_roles.csv"):
        metal,stage=r["code"].removeprefix("MAT.MIN.").rsplit(".",1)
        assert r["code"] in defs and r["stage"]==minerals.stage_spec(metal,stage)[0]
        assert r["scope"] in {"project","company","segment"} and r["source"].startswith("https://")
        assert "??" not in r["detail"] and len(r["quote"])>=5


def test_real_issuer_pilots_separate_rights_reserves_and_operating_businesses():
    by={}
    for r in read("mineral_verified.csv"):by.setdefault(r["ticker"],set()).add(r["code"].removeprefix("MAT.MIN."))
    assert {"RARE.HEAVY.PILOTSEP","RARE.LIGHT.PILOTSEP","RARE.MAG"}<=by["USAR"]
    assert by["RGLD"]=={"GOLD.ROY","SILVER.ROY","COPPER.ROY"}
    assert {"AL.ALUMINA","AL.BAUX","AL.REF"}<=by["CENX"]
    assert "IRON.MINE" in by["ATCX"] and "IRON.MINE" not in by["STLD"]
    assert by["TMC"]=={f"{m}.DEV" for m in ["NICKEL","COBALT","COPPER","MANG"]}
    assert {"BORON.DEV","LI.DEV"}<=by["IONR"]
    assert "TUNGSTEN.MINE" in by["ALM"]
    assert "TITANIUM.FAB" in by["IPX"] and "VANADIUM.MINE" in by["LGO"]
    lime=next(r for r in read("mineral_roles.csv") if r["ticker"]=="USLM" and r["code"].endswith(".FAB"))
    assert "소성" in lime["stage"] and "압연" not in lime["stage"] and "kilns" in lime["quote"]
    nasdaq={r["cik"] for r in read("universe.csv")}
    assert not ({r["cik"] for r in read("mineral_external_roles.csv")} & nasdaq)


def test_coverage_distinguishes_no_filing_from_insufficient_evidence(tmp_path):
    _write_csv(tmp_path/"universe.csv",["cik","ticker"],[dict(cik=str(i),ticker="T"+str(i)) for i in range(4)])
    src="https://www.sec.gov/example"
    review_coverage(tmp_path,[{"cik":"0"}],{"0":({src:"2026-01-02"},None),"1":({src:"2026-01-02"},None),"2":({},None)})
    with (tmp_path/"mineral_coverage.csv").open(encoding="utf-8-sig") as f:rs=list(csv.DictReader(f))
    assert [r["state"] for r in rs]==["verified","inconclusive","awaiting_source","outside_screen"]
    assert rs[1]["documents"]=="1" and rs[1]["source"]==src
