from pathlib import Path

import guidance
import market_data


DATE="2026-11-18"
SOURCE="https://www.sec.gov/Archives/edgar/data/1/000000000126000001/ex99-1.htm"


def parse(html,**options):
    return {(row["period"],row["metric"]):row for row in guidance.parse_release(html,DATE,SOURCE,["Acme"],**options)}


def test_period_headings_scope_basis_and_53_week_comparisons():
    rows=parse("""
      <p>For the fiscal second quarter 2027, we expect:</p>
      <p>• Total revenue in the range of $3.530 billion to $3.550 billion, representing growth of 37%.</p>
      <p>• Diluted non-GAAP net income per share in the range of $1.01 to $1.03, using 837 million shares.</p>
      <p>The company introduces the following fiscal 2027 guidance for the full year.
         The 53-week year adds a week in the fourth quarter of fiscal 2027.</p>
      <ul><li>Consolidated net revenues to decline by approximately 1% year over year, including approximately $700 million from the extra week.</li>
      <li>North America comparable sales growth of approximately 4.0%.</li>
      <li>Non-GAAP consolidated operating margin of 13.5% to 14.0%;</li>
      <li>Non-GAAP earnings per share of $3.15 to $3.25, including slightly more than ten cents from the extra week; and</li></ul>
      <h2>Historical highlights</h2><li>GAAP earnings per share of $99.00</li>""")
    assert set(rows)=={("FY2027 Q2","revenue"),("FY2027 Q2","eps"),("FY2027","revenue_growth"),("FY2027","operating_margin"),("FY2027","eps")}
    assert rows["FY2027 Q2","revenue"]["low"]==3.53e9
    assert rows["FY2027","revenue_growth"]["low"]==-1
    assert rows["FY2027","revenue_growth"]["period_note"]=="53주 회계연도"
    assert rows["FY2027","operating_margin"]["high"]==14
    assert rows["FY2027","eps"]["low"]==3.15 and rows["FY2027","eps"]["basis"]=="non-GAAP"


def test_table_headers_match_column_positions_and_exclude_prior_and_recurring_revenue():
    table="""
    <table><tr><th colspan=2></th><th colspan=2>Q4 FY27 Guidance</th><th colspan=2>Q4 FY27 Prior Guidance</th><th colspan=2>Full Year FY27 Guidance</th></tr>
    <tr><td colspan=2>Total revenue</td><td colspan=2>$1,638.1 - $1,644.1 million</td><td colspan=2>$900 - $901 million</td><td colspan=2>$6,078.1 - $6,084.1 million</td></tr>
    <tr><td colspan=2>Annual recurring revenue</td><td colspan=2>$10 million</td><td colspan=2></td><td colspan=2>$12 million</td></tr>
    <tr><td colspan=2>Non-GAAP income from operations</td><td colspan=2></td><td colspan=2>$3 million</td><td colspan=2>$1,540.9 - $1,544.3 million</td></tr>
    <tr><td colspan=2>Non-GAAP net income per share attributable to Acme common stockholders, diluted</td><td colspan=2>$0.36</td><td colspan=2></td><td colspan=2>$1.28</td></tr>
    <tr><td colspan=2>Net income attributable to outside investors</td><td colspan=2>$4 million</td><td colspan=2></td><td colspan=2>$11 million</td></tr></table>"""
    rows=parse("<h2>Financial Outlook</h2>"+table)
    assert len(rows)==5 and ("FY2027 Q4","operating_income") not in rows
    assert rows["FY2027","operating_income"]["high"]==1544.3e6
    assert rows["FY2027 Q4","revenue"]["low"]==1638.1e6
    assert rows["FY2027","eps"]["high"]==1.28
    assert not parse("<h2>Financial Outlook</h2><p>North America Segment Outlook</p>"+table)
    assert not parse("<h2>Fiscal Year Results</h2>"+table)


def test_current_growth_vs_previous_and_ambiguous_currency_or_bounds():
    html="""<h2>2026 Financial Framework</h2><div>Revenue: The Company now expects total revenue growth of 15% to 25% in 2026, exceeding its previous outlook of up to 10%.</div>
    <h2>For the fiscal year 2027, we expect:</h2><li>Operating loss of $4 to $7 million.</li>
    <li>GAAP earnings per share of more than $3.00.</li><li>Total revenue of $3 billion plus a variable acquisition premium.</li>"""
    rows=parse(html,fiscal_year_end="1231")
    assert len(rows)==2
    assert (rows["FY2026","revenue_growth"]["low"],rows["FY2026","revenue_growth"]["high"])==(15,25)
    assert (rows["FY2027","operating_income"]["low"],rows["FY2027","operating_income"]["high"])==(-7e6,-4e6)
    assert not parse(html,fiscal_year_end="0630",report_currency="EUR")


def test_prior_zero_review_is_reparsed_once(tmp_path):
    folder=Path(tmp_path);primary=SOURCE.rsplit("/",1)[0]+"/filing.htm"
    sub=dict(tickers=["ACME"],name="Acme Inc",fiscalYearEnd="1231",filings={"recent":{
        "form":["8-K"],"filingDate":[DATE],"reportDate":[DATE],"accessionNumber":["0000000001-26-000001"],
        "primaryDocument":["filing.htm"],"items":["2.02"],"primaryDocDescription":["Results"]}})
    market_data._write_json(folder/"guidance.json",{"rows":[],"reviewed":{"0000000001-26-000001":{"matches":0}}})
    (folder/"fundamentals.csv").write_text("date,currency\n2026-09-30,USD\n")
    docs={primary:'<a href="https://elsewhere.test/99.1.htm">99.1</a><a href="ex99-1.htm">99.1</a>',
          SOURCE:"<p>For the fiscal year 2027, we expect:</p><li>GAAP earnings per share of $3.00.</li>"}
    guidance.refresh(1,sub,folder,docs.__getitem__)
    assert guidance.read("NONE",folder)[0]["low"]==3.0
    guidance.refresh(1,sub,folder,lambda url: (_ for _ in ()).throw(AssertionError(url)))


def test_cited_scope_revisions_and_withdrawal(tmp_path):
    folder=tmp_path/"1"
    folder.mkdir()
    examples=[
        ("2026-02-01","For fiscal year 2026, the company expects revenue of $6 to $8 million."),
        ("2026-03-01","For fiscal year 2026, the company expects revenue of $7 to $9 million."),
        ("2026-04-01","We withdraw our fiscal year 2026 revenue guidance."),
        ("2026-04-02","For fiscal year 2026, we expect our Mobility Segment revenue of $2 to $3 million."),
        ("2026-04-03","Analysts expect fiscal year 2026 revenue of $19 million."),
    ]
    for day,line in examples:
        guidance.record_document(tmp_path,"1",day,SOURCE+"?"+day,[line],currency="USD")
    h=guidance.history("NONE",folder,"2026-05-01")
    assert h["reviewed_documents"]==5
    assert len(h["rows"])==4
    assert h["rows"][0]["scope"]=="Mobility segment" and h["rows"][0]["low"]==2e6
    assert h["rows"][1]["action"]=="withdrawn" and h["rows"][1]["quote"]==examples[2][1]
    assert h["rows"][2]["action"]=="raised" and h["rows"][2]["previous_low"]==6e6
    assert [r["scope"] for r in guidance.read("NONE",folder)]==["Mobility segment"]


def test_multiple_accessions_all_linked_exhibits_and_archive(tmp_path):
    prefix="https://www.sec.gov/Archives/edgar/data/1/"
    def filing(acc,day):
        return {"form":["8-K/A"],"filingDate":[day],"reportDate":[day],"accessionNumber":[acc],
                "primaryDocument":["filing.htm"],"items":["7.01"],"primaryDocDescription":["Guidance"]}
    a="0000000001-26-000001";b="0000000001-25-000001"
    archived="CIK0000000001-submissions-001.json"
    sub={"filings":{"recent":filing(a,"2026-11-18"),"files":[dict(name=archived,filingFrom="2024-01-01",filingTo="2025-07-01")]}}
    import json
    docs={"https://data.sec.gov/submissions/"+archived:json.dumps(filing(b,"2025-04-03"))}
    for acc,year in [(a,2027),(b,2026)]:
        base=prefix+acc.replace("-","")+"/"
        docs[base+"filing.htm"]='<a href="ex99-1.htm">99.1</a> <a href="ex99-2.htm">99.2</a>'
        docs[base+"ex99-1.htm"]="<p>Shareholder update</p>"
        docs[base+"ex99-2.htm"]=f"<p>For the fiscal year {year}, we expect:</p><li>GAAP earnings per share of $3.00.</li>"
    (tmp_path/"fundamentals.csv").write_text("date,currency\n2026-09-30,USD\n")
    guidance.refresh(1,sub,tmp_path,docs.__getitem__)
    stored=json.loads((tmp_path/"guidance.json").read_bytes())
    assert set(stored["reviewed"])=={a,b}
    assert all(len(r["documents"])==3 for r in stored["reviewed"].values())
    assert {r["period"] for r in stored["rows"]}=={"FY2026","FY2027"}


def test_financial_results_do_not_open_a_guidance_section_and_cash_runway_has_no_amount():
    blocks=["Acme announced financial results for the third quarter of 2026 and provided an updated outlook for the full year.",
            "Record third quarter revenue of $17 million.",
            "For the fourth quarter of 2026, the company expects:",
            "Revenue of $19 to $20 million.",
            "Third Quarter 2026 Results","Revenue of $16 million.",
            "The Company expects that its cash will be sufficient to fund projected operating expenses into 2030."]
    events=guidance.passage_events(blocks,DATE,SOURCE,"USD")
    assert [(r["metric"],r["low"]) for r in events]==[("revenue",19e6),("cash_runway",None)]
    assert events[0]["context_quote"]==blocks[2] and events[1]["period"]=="into 2030"


def test_compare_actual_only_for_same_scope_and_after_guidance():
    import forecast
    common=dict(metric="revenue",period="FY2025 Q4",fiscal_year=2025,scope="company",basis="company",unit="currency",currency="USD",low=7,high=9,announced="2025-12-23")
    events=[common.copy(),dict(common,scope="Mobility segment"),dict(common,basis="non-GAAP"),dict(common,announced="2026-02-23")]
    q=dict(year=2025,fiscal_quarter=4,revenue=10,currency="USD",metric_sources={"revenue":SOURCE},metric_dates={"revenue":"2026-02-01"})
    forecast.compare_guidance(events,[],[q])
    assert events[0]["actual"]["status"]=="상단 초과"
    assert all("actual" not in r for r in events[1:])


def test_cruise_guidance_uses_yield_growth_and_not_prior_comparison():
    line="For the fourth quarter of 2026, the company expects net yields (in constant currency) up approximately 1.7 percent compared to 2025 record levels."
    rows=guidance.passage_events([line],DATE,SOURCE)
    val=next(guidance.events_in_window(rows,"2024-01-01",DATE))
    assert (val["metric"],val["low"],val["unit"],val["basis"])==("net_yield_growth",1.7,"percent","고정환율")
