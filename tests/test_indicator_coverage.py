import csv
from pathlib import Path

import pytest

import indicators as ind
from tools.collect_indicators import implied_vol


def test_all_profiles_and_active_listings_have_twenty_distinct_indicators():
    assert set(ind.PREFIXES.values()) | {k for k,_ in ind.RULES} <= ind.PROFILES.keys()
    assert all(c["theme"] in ind.CHANNELS and c["provider"] in ind.PROVIDERS for c in ind.CATALOG.values())
    groups={k:set(v["series"].split()) for k,v in ind.PROFILES.items()}
    assert all(20<=len(v)<=50 and v<=ind.CATALOG.keys() for v in groups.values())
    with (ind.REFERENCE/"universe.csv").open(encoding="utf-8-sig",newline="") as f:
        for company in csv.DictReader(f):
            matched=ind.exposure_groups(company["ticker"],ind.REFERENCE,name=company["name"])
            assert len(set().union(*(groups[k] for k,_,_ in matched)))>=20,company["ticker"]
    sample=ind.company_links("AAPL",Path("unavailable"),businesses=[{"code":"TECH.DEV"},{"code":"SOFT"}],latest={})
    assert 20<=len(sample["indicators"])<=50 and len({r["business"] for r in sample["indicators"]})>=2
    assert ind.exposure_groups("MU",ind.REFERENCE)[0][0]!=ind.exposure_groups("AXTI",ind.REFERENCE)[0][0]


def test_expiry_and_right_survive_storage_and_calendar_spread(tmp_path):
    day="2025-12-01"
    obs=[ind.observation("cl",day,v,contract=c,expiry=e) for c,v,e in (
        ("CLF26",75,"2025-12-19"),("CLG26",73,"2026-01-20"))]
    obs.append(ind.observation("vxopt",day,2.5,contract="VXP",expiry="2025-12-17",right="put",strike=16))
    ind.write_series(tmp_path,obs)
    assert ind.indicator_detail(tmp_path,"cl")["calendar_spread"]["value"]==2
    assert ind.indicator_detail(tmp_path,"vxopt")["contracts"][0]["right"]=="put"
    assert implied_vol(100,100,7.9655674554,1,"call",0)==pytest.approx(20)
