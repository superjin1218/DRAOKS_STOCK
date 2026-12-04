import copy

import pytest

from tools.verify_market_labels import consolidate,identity,normalized


def test_rivals_services_do_not_prove_the_issuer_supplies_them():
    service=term("SOFT.SERV.INTEGRATE","SOFT.SERV","IT system integration")
    rows=[dict(role(str(i),service["code"]),quote=q) for i,q in enumerate([
        "Our main competitors include global systems integration firms and software vendors.",
        "We provide systems integration services for banks."])]
    published,_=consolidate(rows,{}, {service["code"]:service})
    assert [r["quote"] for r in published]==[rows[1]["quote"]]


@pytest.mark.parametrize(("left","right"),[
    ("Wholesale distribution of alcoholic beverages","Alcoholic beverage wholesale distribution"),
    ("Contract manufacturing of private-label fruits and vegetables products","Private Label Fruit and Vegetable Product Contract Manufacturing"),
    ("Repair of industrial gearboxes","Industrial gearboxes repair"),
    ("Dietary supplements","Nutritional supplement"),
    ("Data centres","Data centers"),
    ("Whisky distribution","Whiskey distribution"),
])
def test_proven_word_order_spelling_and_number(left,right):
    assert normalized(left)==normalized(right)


@pytest.mark.parametrize(("left","right"),[
    ("Wine production","Wine distribution"),("Contract packing of fruit and vegetable products","Contract manufacturing of fruit and vegetable products"),
    ("Equipment for food production","Production of food equipment"),("Bank services for insurers","Insurance services for banks"),
    ("Industrial laser cleaning equipment","Industrial cleaning services"),("Bitcoin mining equipment","Crypto asset mining equipment"),
    ("LPG carrier operations","LNG carrier operations"),("Tanker shipping services","Oil tanker shipping"),
    ("Commercial real estate loan servicing","Commercial real estate lending"),
    ("Securities brokerage","Security services"),("Freight forwarding for carriers","Freight carrier services"),
])
def test_product_activity_counterparty_and_commodity_stay_distinct(left,right):
    assert normalized(left)!=normalized(right)


def term(code,parent,en,ko="공통 번역"):
    return dict(code=code,parent=parent,name_en=en,name_ko=ko)


def role(cik,code,quote="We supply this product."):
    return dict(cik=cik,ticker="T"+cik,code=code,stage="공급",detail="확인한 사업",date="2026-10-01",
                source="https://www.sec.gov/Archives/edgar/data/"+cik+"/source.htm",quote=quote,scope="company")


def test_equivalent_activity_uses_reviewed_specialist_and_keeps_each_raw_decision():
    t1=term("MEDIA.P000000000001","MEDIA","Online dating services")
    t2=term("MEDIA.P000000000002","MEDIA","Online dating platforms")
    other=term("MEDIA.P000000000003","MEDIA","Online dating software for platform operators")
    known=term("MEDIA.SOCIAL.DATING","MEDIA.SOCIAL","Online dating platforms")
    proposals={t["code"]:t for t in (t1,t2,other)}
    rows=[role(str(k),t["code"]) for k,t in enumerate((t1,t2,other),1)]
    # Two different approved scopes from the same filing retain separate provenance.
    rows.append({**rows[0],"scope":"segment"})
    untouched=copy.deepcopy(rows)
    raw_hashes=[identity(r,proposals[r["code"]]["name_ko"]) for r in rows]
    published,definitions=consolidate(rows,proposals,{known["code"]:known})
    assert sorted(r["ticker"] for r in published if r["code"]==known["code"])==["T1","T1","T2"]
    assert {d["code"] for d in definitions}=={other["code"]}
    assert rows==untouched and [identity(r,proposals[r["code"]]["name_ko"]) for r in rows]==raw_hashes
    assert consolidate(list(reversed(rows)),proposals,{known["code"]:known})[1]==definitions


def test_deposit_alias_preserves_distinct_branch_and_generic_credit_needs_actual_sales():
    tests=[("FIN.BANK","Bank deposit products"),("FIN.BANK","Bank deposit services"),
           ("SOFT","Bank deposit services"),("FIN","Emissions compliance credits"),("FIN","Emissions compliance credit sales")]
    ts=[term(p+".P"+str(i).zfill(12),p,en) for i,(p,en) in enumerate(tests)]
    terms={t["code"]:t for t in ts}
    rows=[role(str(i+1),t["code"]) for i,t in enumerate(ts)]
    def codes():
        return {r["cik"]:r["code"] for r in consolidate(rows,terms,{})[0]}
    res=codes()
    assert res["1"]==res["2"]!=res["3"] and res["4"]!=res["5"]
    rows[3]["quote"]="We sell these credits to other regulated entities for compliance."
    assert codes()["4"]==codes()["5"]


def test_ambiguously_named_specialist_leaves_remain_unassigned():
    p=term("FIN.P000000000001","FIN","Reinsurance underwriting")
    catalog={t["code"]:t for t in (term("FIN.INS.RE","FIN.INS","Reinsurance underwriting"),
                                    term("FIN.INS.RE.TREATY","FIN.INS.RE","Reinsurance underwriting"))}
    rows,used=consolidate([role("1",p["code"])],{p["code"]:p},catalog)
    assert rows[0]["code"]==p["code"] and used==[p]
