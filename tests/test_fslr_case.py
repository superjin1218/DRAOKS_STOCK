from math import isclose

from fslr_case import CUTOFF, case_comparison, case_evidence, case_model, case_pages, case_tables


def test_fslr_cutoff_and_source_coverage():
    assert case_evidence("2026-11-18") == case_model("2026-11-20") == {}
    assert case_pages("2026-11-18") == [] and case_comparison("2026-11-20") == {}
    evidence = case_evidence(CUTOFF)
    sources = {s["id"]: s for s in evidence["sources"]}
    assert all(s["published"] <= CUTOFF and s["url"].startswith("https://") for s in sources.values())
    assert all(f["source"] in sources and f["unit"] and f["period"] and f["locator"] for f in evidence["facts"].values())
    assert all(f["kind"] == "회사 가이던스" for k,f in evidence["facts"].items() if k.startswith("q4_"))
    assert len(case_pages(CUTOFF)) == 14
    per_page = case_pages(CUTOFF)[11]
    assert "15.195달러" in per_page["headline"] and "0.37센트/W" in per_page["body"][1]
    assert "세전 기여이익" in per_page["body"][1]
    assert [len(table["rows"]) for table in case_tables(CUTOFF)] == [11]*3
    for page in case_pages(CUTOFF) + case_tables(CUTOFF) + [case_comparison(CUTOFF)]:
        assert page["sources"] and all(len(row)==len(page["columns"]) for row in page["rows"])


def test_scenario_ties_to_filing_and_cash():
    model = case_model(CUTOFF)
    assert all(model["checks"].values())
    assert round(model["sector_kpis"]["contract_usd_w"]*100,2) == 30.68
    assert isclose(model["sector_kpis"]["simple_fcf_m"], -837.376)
    assert isclose(model["sector_kpis"]["op_ex_cost_grants_m"], -91.865)
    for case,p in model["scenarios"].items():
        qs, years = p["quarters"], p["years"]
        assert len(qs)==8 and [r["year"] for r in years] == [2026,2027,2028]
        assert isclose(years[0]["operating_income"]-1341.797, qs[0]["operating_income"])
        assert isclose(years[1]["operating_income"],sum(q["operating_income"] for q in qs[1:5]))
        assert sum(q["principal"] for q in qs) == 107.668
        assert isclose(model["valuation"][case],years[1]["eps"] * p["assumptions"]["pe"])
        assert all(isclose(a["ending_cash"],b["opening_cash"]) for a,b in zip(qs,qs[1:]))
        assert all(isclose(row["assets"],row["liabilities"]+row["equity"]) for row in qs+years)
    stress = model["collection_stress"]["first_shortage"]
    assert stress["period"]=="2027Q4" and round(stress["funding_gap"])==257
