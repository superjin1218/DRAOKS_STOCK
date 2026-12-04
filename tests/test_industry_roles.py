import csv
from pathlib import Path

import industry_roles as roles
from tools.screen_compute_roles import offerings
from tools.collect_specialist_series import gpu_prices
import indicators


def test_compute_roles_follow_seller_facility_gpu_and_contract_stages():
    data=Path(__file__).resolve().parents[1]/"data"
    grouped=roles.by_issuer(data)
    codes=lambda cik:{r["code"] for r in grouped[cik]}
    assert roles.HPC+".COLO" in codes("1819989") and roles.HPC+".GPU" not in codes("1819989")
    assert {roles.relation(r) for r in grouped["1819989"] if r["code"].endswith(".COLO")}=={"direct","contracted"}
    for cik in ("1513845","1769628"):
        assert {roles.HPC+".GPU",roles.HPC+".GPU.RESERVED",roles.HPC+".GPU.ONDEMAND"}<=codes(cik)
    companies=list(csv.DictReader((data/"universe.csv").open(encoding="utf-8-sig")))
    peers=roles.comparable_rows(data,"1513845",{},companies)
    assert any(r["ticker"]=="CRWV" and r["relation"]=="same_business_role" for r in peers)
    assert any(r["ticker"]=="CIFR" and r["relation"]=="adjacent_business_role" and not r["include_in_distribution"] for r in peers)
    assert not ({"CHRN"} & {r["ticker"] for r in roles.comparable_rows(data,"1144879",{},companies)})
    for peer in peers:
        if peer["ticker"] in {"BTBT","APLD"}:
            assert not peer["include_in_distribution"] and not peer["include_in_screened_distribution"]
    assert "GPU" in offerings(["We offer dedicated GPU cloud services to enterprise customers."])
    assert not offerings(["Our customers provide GPU cloud services.","We may offer GPU cloud services in the future.","We sell chips for GPU cloud services."])


def test_hpc_and_ore_primary_series_and_gpu_instance_units():
    data=Path(__file__).resolve().parents[1]/"data"
    assert "gpucloud" in {r[0] for r in indicators.exposure_groups("NBIS",data)}
    assert "hpchost" in {r[0] for r in indicators.exposure_groups("CIFR",data)}
    for family,first in (("RARE.HEAVY","dyoxide"),("GOLD","gold"),("COPPER","copper"),("AL","al"),("PHOS","phosrock"),("SCANDIUM","scandium")):
        group=indicators.exposure_groups("TEST",data,[dict(code="MAT.MIN."+family+".MINE",label="광산",source="test")])[0]
        assert indicators.PROFILES[group[0]]["series"].split()[0]==first
    markup='<div class="table-grid"><h3 class="table-model-name">NVIDIA HGX H100</h3>8 GPU Count On-Demand Price: $64.56 / Hour Spot Price: $22.24 / Hour</div>'
    result={r[0]:r[3] for r in gpu_prices(markup,"https://www.coreweave.com/pricing")}
    assert result=={"h100rent":64.56,"h100spot":22.24}
    assert not list(gpu_prices(markup.replace("8 GPU Count","1 GPU Count"),"https://www.coreweave.com/pricing"))
