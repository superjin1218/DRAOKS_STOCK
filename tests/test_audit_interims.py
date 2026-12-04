from tools.collect_audit_interims import Q4,SEC,argenx,chinese
from market_data import _Facts


def test_jd_keeps_rmb_current_quarter_and_common_income_after_noncontrolling_interests():
    cik="1549802";filed,acc,doc=Q4[cik];url=f"{SEC}{cik}/{acc}/{doc}"
    text=["JD.COM ANNOUNCES FOURTH QUARTER AND FULL YEAR 2025 RESULTS",
          "Unaudited Condensed Consolidated Statements of Operations","(In millions, except per share data)",
          "For the three months ended For the year ended",
          "December 31,2024 December 31,2025 December 31,2025 December 31,2024 December 31,2025 December 31,2025",
          "RMB RMB US$ RMB RMB US$","Total net revenues 2 4 1 14 22 3",
          "Net income attributable to non-controlling interests shareholders 1 4 2 2 5 1",
          "Net income/(loss) attributable to the Company’s ordinary shareholders 9,854 (2,713 ) (388 ) 41,359 19,631 2,807",
          "Non-GAAP net income/(loss) attributable to the Company’s ordinary shareholders 3 5 1 6 7 1"]
    parsed={r["metric"]:r for r in chinese(cik,text,filed,url)}
    assert parsed["cash_income"]["value"]==-2_713_000_000
    assert parsed["revenue"]["value"]==4_000_000
    assert sorted(parsed)==["cash_income","revenue"]
    assert parsed["cash_income"]["end"]=="2025-12-31" and parsed["cash_income"]["start"]=="2025-10-01"
    assert not chinese(cik,text,filed,url.replace(cik,"1737806"))
    text[5]="US$ US$ RMB US$ US$ RMB"
    assert not chinese(cik,text,filed,url)


def test_argenx_retains_parent_scope_and_uses_current_quarter():
    lines=["UNAUDITED CONDENSED CONSOLIDATED INTERIM STATEMENTS OF PROFIT OR LOSS",
           "Three Months EndedNine Months Ended","September 30,September 30,",
           "(in millions of $ except for per share data)2026202520262025",
           "Operating profit$486 $346 $1,372 $686","Owners of the parent$506 $344 $1,344 $759",
           "Weighted average number of shares used for basic profit per share62,735,385"]
    parsed=argenx(lines,"2026-10-22",SEC+"1697862/company.htm")
    assert [(r["metric"],r["value"],r["currency"]) for r in parsed]==[
        ("operating_income",486_000_000,"USD"),("income",506_000_000,"USD")]
    assert parsed[1]["priority"]==1 and parsed[0]["start"]=="2026-07-01"


def test_pdd_reported_ytd_and_audited_full_year_reconcile_revised_q4():
    cik="1737806"
    lines=["PDD Holdings Announces Third Quarter 2025 Unaudited Financial Results",
           "CONDENSED CONSOLIDATED STATEMENTS OF INCOME","(Amounts in thousands of RMB and US$)",
           "For the three months ended September 30, For the nine months ended September 30,",
           "2024 2025 2024 2025","RMB (Unaudited) RMB (Unaudited) US$ (Unaudited) RMB (Unaudited) RMB (Unaudited) US$ (Unaudited)",
           "Net income attributable to ordinary shareholders 24,980,694 29,328,184 4,119,706 84,987,875 74,823,470 10,510,391"]
    reported=chinese(cik,lines,"2025-11-18",SEC+cik+"/filing.htm")
    assert [r["value"] for r in reported]==[29_328_184_000,74_823_470_000]
    audited={**reported[1],"end":"2025-12-31","filed":"2026-04-29","value":97_842_539_000}
    after=_Facts(reported+[audited],"2026-04-29","CNY")
    before=_Facts(reported+[audited],"2026-04-28","CNY")
    assert after.flow["cash_income"]["2025-12-31"][0]==23_019_069_000
    assert "2025-12-31" not in before.flow["cash_income"]
