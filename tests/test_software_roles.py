import csv
import gzip
import json
import re
from pathlib import Path

import pytest

from tools import build_software_roles as sw


def labels(sentence, ticker="ACME"):
    return {r[0]:r[1:] for r in sw.screen(sentence,ticker,sw.seller_name(ticker,"Acme Corporation"))}


@pytest.mark.parametrize("sentence",[
    "Our customers offer endpoint protection solutions to enterprises worldwide.",
    "We use endpoint protection solutions to secure our internal systems and devices.",
    "We offer integrations with endpoint protection solutions supplied by independent vendors.",
    "We do not provide endpoint protection solutions to enterprise customers.",
    "We signed an agreement to acquire a provider of endpoint protection solutions.",
    "We provide tools for our customers to build their own endpoint protection solutions.",
    "We sell subscriptions to third-party products including Photoshop and Lightroom.",
    "We offer magnetic heads used in hard disk drives for industrial storage.",
    "We provide tax preparation services to families and small businesses.",
    "We provide short-term loans to eligible TurboTax customers.",
    "We offer a benefits program and provide training materials in our global learning management system.",
    "Our primary competitors for electronic signature solutions include large software vendors.",
    "We provide software resources to cybersecurity and identity and access management practitioners.",
    "We offer PC components for our customers to integrate into a customer device, including smartwatches.",
    "Our on-demand learning management system offers activities to help employees map their career journey.",
    "We are a leading e-commerce platform for residential real estate transactions.",
    "We provide cloud infrastructure and a database-as-a-service for customer applications.",
    "We offer a variety of materials for use in laser printers and scanners.",
    "The Company may develop and sell solutions using a vendor's point-of-sale software.",
    "We are a customer of a web development platform for our internal marketing team.",
])
def test_no_role_for_customers_resellers_or_internal_tools(sentence):
    assert not labels(sentence)


def test_product_stage_pricing_and_publisher():
    commercial=labels("We provide endpoint protection solutions to enterprises under a subscription agreement.")
    assert commercial["SOFT.SEC.END"][0]=="제품·서비스 제공"
    assert commercial["SOFT.SEC.END"][2]=="구독 과금"
    project=labels("We are developing a contact center platform for large enterprise customers.")
    assert project["SOFT.APP.CRM.SERVICE"][0]=="제품 개발"
    assert project["SOFT.APP.CRM.SERVICE"][2]==""
    assert "TECH.DEV.PHONE" in labels("iPhone® is the Company’s line of smartphones based on its iOS operating system.","AAPL")
    assert not labels("iPhone® is the Company’s line of smartphones based on its iOS operating system.","XYZ")


def document(tmp_path, name, date, form, statements):
    data=tmp_path/(name+".json.gz")
    data.write_bytes(gzip.compress(json.dumps(statements).encode()))
    return {"filed":date,"form":form,"url":"https://www.sec.gov/Archives/"+name},data


def test_subsequent_divestiture_removes_only_disposed_product(tmp_path):
    issuer={"name":"Acme Corporation","ticker":"ACME","cik":"0000001000"}
    annual=document(tmp_path,"annual","2025-02-04","10-K",[
        "We provide endpoint protection solutions for enterprise customers on an annual subscription.",
        "We are developing a contact center platform for our commercial clients.",
        "We operate a customer support platform for our clients worldwide.",
    ])
    interim=document(tmp_path,"interim","2025-08-03","10-Q",[
        "We completed the sale of our endpoint protection solutions business in the second quarter.",
    ])
    rows,status=sw.review(issuer,annual[0],[annual],[interim])
    assert status[0]=="verified"
    assert {r["code"] for r in rows}=={"SOFT.APP.CRM.SERVICE"}
    assert rows[0]["scope"]=="segment"
    assert (rows[0]["date"],rows[0]["source"])==("2025-02-04",annual[0]["url"])
    pending=document(tmp_path,"project","2024-05-10","20-F",["We are developing a contact center platform for use within enterprise support teams."])
    projects,state=sw.review(issuer,pending[0],[pending],[])
    assert state[0]=="verified" and projects[0]["scope"]=="project"
    assert sw.review(issuer,None,[],[])[1][0]=="source_unavailable"


def test_index_never_hides_a_rule_in_representative_product_statements():
    samples=[
        "Enterprise messaging services and a video conferencing software platform",
        "an e-signature platform and ADC management",
        "a source-to-pay solution that integrates SQL Server",
        "Adobe Analytics, an app, delivers results alongside Acrobat Studio",
        "infrastructure-as-a-service and content delivery services",
        "two enterprise analytics software packages, including ad verification services",
        "security information and event management alongside electronic signature software",
    ]
    for line in samples:
        expected={rule.code for rule in sw.RULES if re.search(r"\b(?:"+rule.pattern+r")\b",line,re.I)}
        assert {r.code for r,_ in sw.matches(line)}==expected


def test_manually_verified_phrase_is_limited_to_its_issuer_and_earns_no_inferred_price(tmp_path):
    statement="Our Windchill® PLM application suite manages all aspects of the product development lifecycle."
    filing=document(tmp_path,"ptc","2026-11-09","10-K",[statement])
    row=sw.review({"name":"PTC Inc.","ticker":"PTC","cik":"0000000123"},filing[0],[filing],[])[0][0]
    assert (row["code"],row["quote"],row["source"])==("SOFT.APP.ERP.PLM",statement,filing[0]["url"])
    assert "구독" not in row["detail"]
    assert not sw.review({"name":"Acme Inc.","ticker":"ACME","cik":"0000000012"},filing[0],[filing],[])[0]


def read(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))


def test_bundled_disclosures_link_to_roles_and_existing_taxonomy():
    data=Path(__file__).resolve().parents[1]/"data"
    roles=read(data/"software_roles.csv")
    review=read(data/"software_review.csv")
    terms={r["code"] for file in data.glob("*taxonomy.csv") for r in read(file)}
    assert set(r["parent"] for r in read(data/"software_taxonomy.csv"))<=terms
    assert set(r["code"] for r in roles)<=terms
    adobe={r["code"] for r in roles if r["ticker"]=="ADBE"}
    assert {"SOFT.APP.PROD.PDF","SOFT.APP.CREATE.RASTER","SOFT.APP.CREATE.VIDEO","SOFT.APP.CREATE.ASSET"}<=adobe
    assert {r["state"] for r in review}<={"verified","reviewed_unresolved","source_unavailable"}
    assert {r["cik"] for r in roles}=={r["cik"] for r in review if r["state"]=="verified"}
    assert all(r["source"].startswith("https://www.sec.gov/Archives/") and r["date"] and r["quote"] for r in roles)
