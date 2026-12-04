from datetime import date
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3

import pytest

from tools import build_healthcare_roles as health

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/"data"


@pytest.fixture(scope="module")
def vocab():
    return health.Vocabulary(DATA)


def test_owned_asset_phase_indication_and_multiple_medical_products(vocab):
    texts=["We are conducting a Phase 2 study of AB-123 for the treatment of cystic fibrosis.",
           "The Company offers clear aligners and intraoral scanners to dental clinics.",
           "We have approved medicines for cystic fibrosis and sickle cell disease."]
    found,*_=health.classify(texts,vocab,2026)
    assert found["HEALTH.DRUG.RARE.SCD"][1]=="허가·승인 공시"
    assert found["HEALTH.DRUG.RARE.CF"][1] in {"Phase 2 공시","허가·승인 공시"}
    for code in ("HEALTH.DEV.DENT.ALIGN","HEALTH.DEV.DENT.SCAN"):
        assert found[code][1:3]==("판매·공급 공시",texts[1])


def test_partner_risk_comparison_and_veterinary_statements_are_not_owned_human_products(vocab):
    texts=["The classification of our mRNA product candidates as gene therapies could adversely impact our ability to develop our products.",
           "Our siRNA therapeutic was developed and commercialized by our collaborator.",
           "Our competitors offer continuous glucose monitoring systems to patients with diabetes.",
           "Our investigational product is studied in animal models for the treatment of cystic fibrosis.",
           "Our investigational product is in a Phase 2 trial for the treatment of cystic fibrosis in combination with an FDA-approved medicine."]
    found,*_=health.classify(texts,vocab,2026)
    assert set(found)=={"HEALTH.DRUG.RARE.CF"} and found["HEALTH.DRUG.RARE.CF"][1]=="Phase 2 공시"


def test_customer_supply_comparator_and_comorbidity_do_not_define_the_business(vocab):
    samples=["Our product candidates require processing steps that are more complex than those required for most small molecule drugs.",
             "We also offer an enzymatic alternative using our manufacturing platform for sequential synthesis of siRNA therapeutics.",
             "In our discussion of changes in sales, growth refers to purchases of our products by healthcare providers, dialysis centers and pharmacies.",
             "We are developing trial candidate TX-450 for the prevention of allograft rejection in patients with T1D and renal dysfunction from chronic kidney disease."]
    found,*_=health.classify(samples,vocab,2026)
    assert set(found)=={"HEALTH.DRUG.RENAL.TRANSPLANT"}


def test_explicit_device_sales_do_not_become_a_drug_indication(vocab):
    found,*_=health.classify(["We market Flexitouch Plus and Nimbl systems as at-home therapies for the treatment of lymphedema and chronic venous insufficiency."],vocab,2026)
    assert set(found)=={"HEALTH.DEV.CV.COMPRESS"} and found["HEALTH.DEV.CV.COMPRESS"][1]=="판매·공급 공시"


def test_a_customer_or_trial_contractor_is_not_the_issuer(vocab):
    texts=["These distributors in turn sell our products to their customers, which include clinics, dialysis centers and pharmacies.",
           "We announced that our contract research organization informed us that the trial reached the predefined event count.",
           "We have entered into a manufacturing agreement with Company XYZ, a contract development and manufacturing organization.",
           "We provide home health and hospice services through 172 agencies."]
    found,*_=health.classify(texts,vocab,2026)
    assert set(found)=={"HEALTH.CARE.HOME"}


def test_later_disclosure_can_end_only_one_named_program(tmp_path,vocab,monkeypatch):
    def file(seq,blocks):
        accession="0000000100-26-00000"+str(seq)
        (tmp_path/(accession+".json.gz")).write_bytes(gzip.compress(json.dumps(blocks).encode()))
        return dict(accession=accession,form="10-Q",url="https://www.sec.gov/Archives/edgar/data/100/"+str(seq)+"/f.htm",filed=date.today().isoformat())
    newer=file(2,["In November, we discontinued development of AB-123 due to portfolio prioritization."])
    older=file(1,["We are conducting a Phase 2 trial of AB-123 for the treatment of cystic fibrosis.",
                  "We are conducting a Phase 1 trial of CD-222 for the treatment of sickle cell disease."])
    monkeypatch.setattr(health,"cached_vocabulary",lambda data:vocab)
    _,(roles,reviewed,stopped)=health.scan_issuer(("100",[newer,older],tmp_path,DATA))
    assert [r["code"] for r in roles]==["HEALTH.DRUG.RARE.SCD"] and roles[0]["scope"]=="project" and len(reviewed)==2
    assert not stopped


def test_published_role_evidence_reproduces_from_exact_sec_document():
    roles=health.read(DATA/"healthcare_roles.csv");audit=health.read(DATA/"healthcare_review.csv")
    assert roles and list(roles[0])==health.ROLE_FIELDS and list(audit[0])==health.REVIEW_FIELDS
    roster={(s["cik"],s["ticker"]) for s in health.read(DATA/"universe.csv")}
    verified={(r["cik"],r["ticker"]) for r in audit if r["state"]=="verified"}
    assert verified=={(r["cik"],r["ticker"]) for r in roles} and verified<=roster
    assert len({(r["cik"],r["ticker"],r["code"]) for r in roles})==len(roles)
    vocab=health.Vocabulary(DATA)
    terms={r["code"] for p in ("taxonomy.csv","product_taxonomy.csv","healthcare_taxonomy.csv") for r in health.read(DATA/p)}
    terms.update("HEALTH.DRUG."+r["code"] for r in health.read(DATA/"therapeutic_indications.csv"))
    assert all(r["parent"] in terms for r in health.read(DATA/"healthcare_taxonomy.csv"))
    from urllib.parse import urlsplit
    cache=DATA.parent/".cache"/"filing-research"/"texts"
    if not (DATA/"filing_research.sqlite3").is_file() or not cache.is_dir():pytest.skip("Raw EDGAR collection not installed")
    with sqlite3.connect((DATA/"filing_research.sqlite3").resolve().as_uri()+"?mode=ro",uri=True) as db:
        docs={r[0]:r[1:] for r in db.execute("SELECT accession,cik,filed,url FROM filings")}
    groups={}
    for r in roles:
        assert r["code"] in vocab.meta and r["code"] in terms and r["scope"] in {"segment","project"}
        assert health.publishable(r["code"],r["quote"],vocab)
        url=urlsplit(r["source"]);parts=url.path.split("/")
        assert url.scheme=="https" and url.hostname=="www.sec.gov" and parts[4]==r["cik"] and len(parts[5])==18
        compact=parts[5];acc=compact[:10]+"-"+compact[10:12]+"-"+compact[12:]
        cik,filed,main=docs[acc]
        assert (cik,filed)==(r["cik"],r["date"])
        suffix="" if main==r["source"] else ".exhibit."+hashlib.sha256(r["source"].encode()).hexdigest()[:14]
        groups.setdefault(cache/(acc+suffix+".json.gz"),[]).append(r["quote"])
    for path,quotes in groups.items():
        blocks=json.loads(gzip.decompress(path.read_bytes()))
        for q in quotes:assert any(q in block for block in blocks)


def test_external_devices_match_listed_issuer_and_verified_product_scope():
    import re
    import unicodedata
    from lxml import html
    rows=health.read(DATA/"healthcare_external_roles.csv")+[
        r for r in health.read(DATA/"filing_verified_roles.csv") if r["code"].startswith("HEALTH.DEV.")]
    exchange={(r["ticker"],r["cik"]):r["exchange"] for r in health.read(DATA/"exchange_peer_metrics.csv")}
    exchange.update({(r["ticker"],r["cik"]):r["exchange"] for r in health.read(DATA/"universe.csv")})
    assert rows
    normalize=lambda s:re.sub(r"\s+","",unicodedata.normalize("NFKC",s).replace("’","'"))
    sources={}
    for r in rows:
        assert exchange[r["ticker"],r["cik"]]=="NYSE" and r["scope"]=="segment"
        assert r["source"].startswith("https://www.sec.gov/Archives/edgar/data/"+r["cik"]+"/")
        assert date.fromisoformat(r["date"])<=date.today()
        path=DATA.parent/".cache"/"healthcare-external"/r["source"].rsplit("/",1)[1]
        if path.is_file():
            if path not in sources:sources[path]=normalize(" ".join(html.fromstring(path.read_bytes(),parser=html.HTMLParser(encoding="utf-8")).itertext()))
            assert normalize(r["quote"]) in sources[path],r["quote"]
