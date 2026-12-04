import csv
import gzip
import json
from pathlib import Path

import filing_research
import clinical_markets
import industry_analysis as industry
import peer_screen
import segment_markets
import spac_peers
import research
from peer_passages import _extract
from tools import filing_exhibits


def write_csv(path,rows):
    with path.open("w",encoding="utf-8",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def test_named_peer_resolves_a_listed_companys_filing_alias(tmp_path):
    write_csv(tmp_path/"universe.csv",[dict(ticker="TAK",cik="1395064",name="Takeda Pharmaceutical Company Limited")])
    graph=[dict(name="Takeda",code="HEALTH",type="direct",url="https://www.sec.gov/filing")]
    row,=industry._peer_rows(tmp_path,"EXM",{},[],{},graph)
    assert row["ticker"]=="TAK" and row["relation"]=="issuer_named"


def test_offerings_and_named_competitors_require_evidence_on_both_sides(tmp_path):
    data=tmp_path/"data"
    data.mkdir()
    cache=tmp_path/".cache"/"filing-research"/"texts"
    cache.mkdir(parents=True)
    tickers=["VONE","VTWO","VTHREE","VFOUR","NOPE"]
    names=["Vector Medical","Halcyon Medical","Zephyr Innovations","Argon Technologies","Plains Services"]
    symbols=[dict(cik=str(i),ticker=t,name=n) for i,(t,n) in enumerate(zip(tickers,names),1)]
    write_csv(data/"universe.csv",symbols)
    write_csv(data/"industry_metrics.csv",[dict(ticker=t,operating_margin=8.1) for t in tickers])
    for s in symbols:
        blocks=["We manufacture transcatheter mitral valve implants for endovascular cardiac procedures."]
        if s["ticker"]=="VONE":
            blocks.append("Our primary competitors include Halcyon Medical and Zephyr Innovations in transcatheter devices.")
        if s["ticker"]=="NOPE":
            blocks=["We provide general financial services and consulting to a broad range of enterprise customers."]
        acc=s["cik"].zfill(10)+"-26-000001"
        raw=dict(sic="3842",sicDescription="Medical devices",filings=dict(recent=dict(
          form=["10-K"],filingDate=["2026-04-01"],reportDate=["2025-12-31"],items=[""],primaryDocument=["annual.htm"],accessionNumber=[acc])))
        filing_research.register_filings(data,s,raw)
        filing_research.inspect_filing(data,dict(**s,accession=acc,form="10-K"),blocks)
        (cache/(acc+".json.gz")).write_bytes(gzip.compress(json.dumps(blocks).encode()))
    coverage=peer_screen.build(data)
    assert coverage["screened_three_with_metrics"]==4
    matches=peer_screen.candidates(data,"1")
    assert {r["other_ticker"] for r in matches}=={"VTWO","VTHREE","VFOUR"}
    named=[r for r in matches if r["scope"]=="issuer_named"]
    assert {r["other_ticker"] for r in named}=={"VTWO","VTHREE"}
    assert all(r["url"]!=r["other_url"] and r["quote"] and r["other_quote"] for r in matches)
    assert not peer_screen.candidates(data,"5")
    assert peer_screen.build(data)==coverage


def test_therapeutic_evidence_is_issuer_specific_dated_and_stage_specific(tmp_path):
    data=tmp_path/"data"
    data.mkdir()
    cache=tmp_path/".cache"/"filing-research"/"texts"
    cache.mkdir(parents=True)
    signals=["We are conducting a Phase 2 study of our lead candidate for patients with non-small cell lung cancer.",
             "We initiated a Phase II study of our therapeutic candidate for the treatment of NSCLC.",
             "We initiated a Phase III study of our therapeutic candidate for the treatment of NSCLC.",
             "We initiated a Phase II study of our therapeutic candidate for the treatment of small cell lung cancer."]
    symbols=[dict(cik=str(i),ticker="C"+str(i),name="Therapeutic "+str(i)) for i in range(1,5)]
    write_csv(data/"universe.csv",symbols)
    for s,signal in zip(symbols,signals):
        acc=s["cik"].zfill(10)+"-26-000001"
        fields=dict(form=["10-K"],filingDate=["2026-02-01"],reportDate=["2025-12-31"],items=[""],
                    primaryDocument=["report.htm"],accessionNumber=[acc])
        filing_research.register_filings(data,s,dict(sic="2834",sicDescription="Pharmaceutical",filings=dict(recent=fields)))
        filing_research.inspect_filing(data,dict(**s,accession=acc,form="10-K"),[signal])
        (cache/(acc+".json.gz")).write_bytes(gzip.compress(json.dumps([signal]).encode()))
    assert peer_screen.build(data)["matched_clinical_edges"]==2
    assert [r["other_ticker"] for r in peer_screen.candidates(data,"1")]==["C2"]
    ignored,ended=clinical_markets.extract([
        "Our Phase 3 program for the treatment of multiple myeloma has been discontinued.",
        "In 2014, we completed a Phase 2 program for patients with obesity.",
        "We plan to initiate a Phase 2 program for patients with migraine.",
        "We provide clinical research services on behalf of our clients in Parkinson's disease.",
        "We completed the sale of our subsidiary, whose approved product is for the treatment of melanoma."],2026)
    assert not ignored and ended=={"HEALTH.DRUG.ONC.MM"}
    graph=tmp_path/"db.sqlite"
    research.init(graph)
    terms={r["code"]:r for r in research.taxonomy_rows(graph,data)}
    assert "SIC.2834" in terms
    item=industry.businesses(data,"C1","1",industry.filing_review(data,"C1","1"),terms)
    program=next(r for r in item if r["code"]=="HEALTH.DRUG.ONC.NSCLC")
    assert program["reported_stage"]=="Phase 2" and program["weight"] is None and program["source"].startswith("https://www.sec.gov/")


def test_registered_forms_and_evidence_roles(tmp_path):
    fields=dict(form=["8-K","10-Q","10-K","8-K"],filingDate=["2026-06-20","2026-05-10","2026-03-01","2026-02-25"],
        reportDate=["2026-06-19","2026-03-31","2025-12-31","2026-02-22"],items=["2.02","","","2.01"],
        primaryDocument=["event.htm","quarter.htm","annual.htm","old.htm"],
        accessionNumber=["0000000001-26-"+str(n).zfill(6) for n in (4,3,2,1)])
    filing_research.register_filings(tmp_path,dict(cik="1",ticker="TEST",name="Test"),dict(filings=dict(recent=fields)))
    blocks=["Item 1. Business","We manufacture indium phosphide substrates and sell our wafers to optoelectronics customers.",
            "Item 1A. Risk Factors","We depend on a single supplier of raw materials and prolonged disruption could adversely affect our manufacturing operations.",
            "Our board authorized a repurchase of shares of our common stock up to $20 million.",
            "Revenue is recognized when title to the product transfers to the customer.",
            "The average daily time charter equivalent rate rose 12 percent during the year."]
    filing_research.inspect_filing(tmp_path,dict(cik="1",form="10-K",accession=fields["accessionNumber"][2]),blocks)
    review=industry.filing_review(tmp_path,"TEST","1")
    assert review["coverage"]["indexed"]==3 and review["coverage"]["annual"]==1
    assert review["status"]=="partial"
    assert {"business_description","risk","kpi","accounting","shareholder_return"}<={r["category"] for r in review["items"]}
    assert all(r["url"].startswith("https://www.sec.gov/Archives/edgar/data/1/") for r in review["items"])
    assert not _extract(["Our ability to develop products is subject to changing clinical regulations."],peer_screen.PRODUCT)[0]


def test_search_requests_share_one_persistent_filing_queue(tmp_path):
    filing_research.prioritize(tmp_path,"not-a-CIK")
    filing_research.prioritize(tmp_path,"0001")
    filing_research.prioritize(tmp_path,"1")
    with filing_research.open_store(tmp_path) as db:
        queue=list(db.execute("SELECT cik,requested,processed FROM filing_priority"))
        assert len(queue)==1 and queue[0][0]=="1" and queue[0][2]==0
        db.execute("UPDATE filing_priority SET processed=requested")
    filing_research.prioritize(tmp_path,"1")
    with filing_research.open_store(tmp_path) as db:
        assert tuple(db.execute("SELECT requested,processed FROM filing_priority").fetchone())==(queue[0][1],queue[0][1])


def test_disclosed_revenue_weights_need_a_tied_period_and_matching_issuer():
    source="https://www.sec.gov/Archives/edgar/data/320193/000032019326000100/annual.htm"
    rows=[dict(name=n,pct=w,period="2026-01-01 ~ 2026-03-31 (분기)",source=source)
          for n,w in (("iPhone",51),("Mac",12),("Other",37))]
    weights={r["code"]:r for r in segment_markets.mapped("320193",rows)}
    assert weights["TECH.DEV.PHONE"]["weight"]==51 and weights["TECH.DEV.PC"]["url"]==source
    assert all(r["date"]=="2026-03-31" for r in weights.values())
    assert not segment_markets.mapped("999",rows) and not segment_markets.mapped("320193",rows[:2])
    assert not segment_markets.mapped("320193",[dict(rows[0],name="Product",pct=100)])


def test_spac_peers_use_same_quarter_issuer_and_size_and_redemption_row():
    quote=("Class A ordinary shares subject to possible redemption, $0.0001 par value; 24,850,000 and no shares "
           "at redemption value of $10.12 and $0 per share as of June 30, 2026 and December 31, 2025, respectively 251,572,228 —")
    item=spac_peers.statement_row([quote],"2026-06-30")
    assert item and item[:2]==(251.572228,10.12)
    assert not spac_peers.statement_row([quote],"2025-12-31")
    assert not spac_peers.statement_row([quote.replace("251,572,228","61,000,000")],"2026-06-30")
    assert not spac_peers.statement_row([quote.replace("ordinary shares","preferred stock")],"2026-06-30")
    assert spac_peers.label_price(quote,"2026-06-30")==10.12
    peers={s:dict(ticker=s,cik=str(i),period=period,redeemable_common_musd=val) for i,(s,period,val) in
           enumerate([("SELF","2026-06-30",100),("MATCH","2026-06-30",110),("HUGE","2026-06-30",1500),
                      ("OLD","2026-03-31",105),("CLASS","2026-06-30",101)])}
    peers["CLASS"]["cik"]=peers["SELF"]["cik"]
    assert [r["ticker"] for r in spac_peers.candidates("SELF",peers)]==["MATCH"]
    older={s:dict(ticker=s,cik=s,period="2026-03-31",redeemable_common_musd=100) for s in ("SELF","A","B","C")}
    subject,comps=spac_peers.comparison("SELF",{"2026-06-30":peers,"2026-03-31":older})
    assert subject["period"]=="2026-03-31" and {r["ticker"] for r in comps}=={"A","B","C"}


def test_explicit_competitor_lists_keep_filing_bullets_and_stop_at_other_topics():
    _,named=_extract(["We face significant competition from:","• Argon Corporation","• Zephyr Inc.",
        "We also conduct business with Vendor Holdings."],peer_screen.PRODUCT)
    assert len(named)==1 and "Zephyr Inc." in named[0][1] and "Argon Corporation" in named[0][1]
    assert "Vendor" not in named[0][1]


def test_customers_suppliers_and_inputs_are_not_the_issuers_business():
    check=filing_research.confirms_product
    assert check("TECH.DEV.PHONE","The Company designs, manufactures and markets smartphones, personal computers, tablets, wearables and accessories.")
    assert not check("TECH.DEV.PHONE","We produce custom sensors for smartphones and wearable devices.")
    assert not check("HEALTH.CRO","We rely on contract research organizations to conduct clinical trials for our candidates.")
    assert not check("SEMI.FAB.DRAM","We depend on an external supply base for dynamic random-access memory components.")
    assert not check("CONS.RETAIL.GROC","We sell packaged goods to our customers through a variety of supermarkets.")
    assert not check("TECH.DEV.PHONE","We also provide this information via our website and smartphone application.")
    assert not check("TECH.DEV.PHONE","Our products are embedded in discretionary consumer and industrial devices such as smartphones, tablets and notebooks.")
    assert not check("TECH.DEV.PHONE","We offer display drivers for small and medium-sized displays in smartphone and tablet applications.")
    assert not check("REAL.REIT.DC.COLO","The Company delivers both self-mining operations and colocation services to enterprise customers.")
    assert not peer_screen._phrases("We provide social security insurance including pension insurance and medical insurance for our employees.")
    assert not peer_screen._phrases("We provide a social insurance and housing welfare payment program as required by law.")


def test_same_session_ratios_and_separate_operating_dates():
    def obs(symbol,day,per,margin,allow=True):
        return dict(ticker=symbol,metrics=dict(per=per,operating_margin=margin),metric_dates=dict(per=day,operating_margin=day),include_in_distribution=allow)
    results={r["metric"]:r for r in industry.distribution([obs("A","2026-09-30",12,8),obs("B","2026-09-29",150,4),
                     obs("C","2026-09-30",90,70,False)],obs("I","2026-09-30",18,7))}
    assert results["per"]["n"]==1 and results["per"]["premium_pct"]==50
    assert results["operating_margin"]["n"]==2 and results["operating_margin"]["median"]==6


def test_pricing_comparison_on_non_fiscal_day_uses_only_disclosed_denominators(tmp_path):
    from peer_valuation import on_session
    folder=tmp_path/"987"
    folder.mkdir()
    (tmp_path/"prices").mkdir()
    write_csv(tmp_path/"universe.csv",[dict(ticker="TEST",name="Test",cik="987",kind="보통주")])
    write_csv(tmp_path/"prices"/"TEST.csv",[dict(date="2026-03-09",close=16)])
    (folder/"metadata.json").write_text(json.dumps({"ordinary_single_class":True}))
    def fact(key,start,end,filed,v,unit="USD"):
        return dict(metric=key,start=start,end=end,filed=filed,value=v,priority=0,currency=unit,source="https://www.sec.gov/example/"+filed)
    write_csv(folder/"facts.csv",[fact("income","2025-01-01","2025-12-31","2026-02-19",8),
        fact("revenue","2025-01-01","2025-12-31","2026-02-19",40),fact("shares","","2026-02-15","2026-02-19",5,"shares"),
        fact("income","2025-01-01","2025-12-31","2026-03-09",80)])
    obs=dict(metrics={},metric_dates={},metric_sources={})
    on_session(obs,tmp_path,"TEST","987","2026-03-09")
    assert obs["metrics"]["per"]==10 and obs["metrics"]["psr"]==2
    assert obs["metric_dates"]["per"]=="2026-03-09" and obs["metric_fundamentals_dates"]["per"]=="2025-12-31"
    assert obs["metric_sources"]["per"].endswith("/2026-02-19")
    on_session(obs,tmp_path,"TEST","987","2026-03-10")
    assert "per" not in obs["metrics"]


def test_compound_substrate_is_not_silicon_and_named_micron_rivals(tmp_path):
    db=tmp_path/"folio.db"
    research.init(db)
    with research._connection(db) as conn:
        terms=industry._terms(conn)
    markets=industry.businesses(tmp_path,"AXTI","1051627",{"items":[]},terms)
    assert all("실리콘" not in r["path"] for r in markets)
    assert "실리콘" in terms["SEMI.MAT.WAFER.SI"]["path"]
    cases=industry.pilots()
    assert "AXTI" not in {r[0] for r in cases["MU"]["rows"]}
    assert "MU" not in {r[0] for r in cases["AXTI"]["rows"]}
    assert len([r for r in cases["AXTI"]["rows"] if r[4]=="segment"])>=3
    assert "002428.SZ" in {r[0] for r in cases["AXTI"]["rows"]}
    assert all(len(r[6])>20 for c in cases.values() for r in c["rows"])


def test_sourced_fdic_and_broad_sic(tmp_path):
    db=tmp_path/"folio.db"
    research.init(db)
    write_csv(tmp_path/"fdic_bank_review.csv",[dict(ticker="BANK",name="Example Bank",cert="193",period="2026-09-30",
              assets_usd_thousands="120",source="https://api.fdic.gov/banks/financials",identity_source="https://banks.data.fdic.gov/bankfind-suite/bankfind/details/193")])
    result=industry.company(db,"BANK","",tmp_path)
    assert result["businesses"][0]["code"]=="FIN.BANK.REG"
    assert result["filing_review"]["items"][0]["value"]=="120,000 USD"
    assert result["peer_comparison"]["coverage"]["direct"]==0


def test_regulatory_bank_comparison_uses_audited_loan_mix_and_bank_entity(tmp_path):
    db=tmp_path/"folio.db"
    research.init(db)
    bank=dict(ticker="B1",cik="",name="Listed Bank",cert="10",bank="Listed Bank",state="MA",scope="listed_bank",
              period="2026-09-30",deposit_assets="83",regulated_roa="1.1",regulated_roe="13",net_interest_margin_fdic="3.5",
              LNCI=".3",LNRENRES=".4",LNRERES=".2",LNREMULT=".02",LNRECONS=".04",LNAG=".01",
              source="https://api.fdic.gov/banks/financials?filters=CERT:10",identity_source="https://api.fdic.gov/banks/institutions?filters=CERT:10")
    other=dict(bank,ticker="B2",name="Listed Parent",bank="Deposit Bank",cert="20",scope="single_insured_subsidiary",
                source="https://api.fdic.gov/banks/financials?filters=CERT:20")
    write_csv(tmp_path/"fdic_profiles.csv",[bank,other])
    write_csv(tmp_path/"fdic_peers.csv",[dict(ticker="B1",peer="B2",lead="상업 부동산",weight=40,peer_weight=43)])
    result=industry.company(db,"B1","",tmp_path)
    assert all(m["weight"] is None for m in result["businesses"])
    assert {m["code"] for m in result["businesses"]}=={"FIN.BANK.REG.CI","FIN.BANK.REG.CRE"}
    row=result["peer_comparison"]["rows"][0]
    assert row["include_in_screened_distribution"] and not row["include_in_distribution"]
    assert "Deposit Bank" in row["metric_notes"]["regulated_roa"] and row["metric_dates"]["regulated_roa"]==bank["period"]
    assert row["other_url"]!=row["url"]


def test_exhibit_is_restricted_to_same_accession_and_cites_the_actual_document(tmp_path):
    from tools.collect_research_filings import _blocks,write
    rec=dict(cik="1",ticker="T",accession="0000000001-26-000001",form="6-K",items="",url="https://www.sec.gov/Archives/edgar/data/1/000000000126000001/form6k.htm")
    with filing_research.open_store(tmp_path) as db:
        db.execute("INSERT INTO filings VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",("1",rec["accession"],"6-K","2026-10-30","2026-09-30",rec["url"],"","",2,1,"reviewed",4))
    primary=b'<table><tr><td>Exhibit 99.1 Financial Results</td><td><a href="actual-ex99.htm">Exhibit</a></td></tr><tr><td>Exhibit 99.2</td><td><a href="https://example.com/fake.htm">Press release</a></td></tr></table>'
    text="The daily time charter equivalent rate increased 20 percent in the third quarter as the cost of vessel operations declined."
    body=("<html>"+''.join(f"<p>{text} - Appendix {i}</p>" for i in range(5))+"</html>").encode()
    url=rec["url"].rsplit("/",1)[0]+"/actual-ex99.htm"
    def retrieve(link):
        assert link==url
        return body
    filing_exhibits.collect(tmp_path,tmp_path,rec,["Announcement of quarterly financial results."],primary,retrieve,_blocks,write)
    review=industry.filing_review(tmp_path,"T","1")
    assert review["coverage"]["exhibits_reviewed"]==1
    assert review["items"][0]["url"]==url
    assert review["filings"][0]["url"]==rec["url"]
