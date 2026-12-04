from diligence_financials import apply_review,cash_flow,check_multiple,share_change


def test_ratio_requires_the_published_denominator_for_the_price_date():
    row=dict(price_date="2026-09-30",market_cap=5076022581.056274,per=1309.26556127322,
             per_denominator=3877000,currency="USD",per_fundamentals_date="2026-06-30",
             per_fundamentals_filed="2026-08-13",per_fundamentals_source="https://www.sec.gov/",
             per_start="2025-07-01")
    assert round(check_multiple(row,"per","2026-09-30")["value"],2)==1309.27
    assert check_multiple(row,"per","2026-12-02")["value"] is None
    assert check_multiple(dict(row,per_fundamentals_filed="2026-11-12"),"per","2026-09-30")["value"] is None
    assert check_multiple(dict(row,per_denominator=31506000),"per","2026-09-30")["value"] is None
    review=dict(asof="2026-09-30",metrics={"per":dict(check_multiple(row,"per","2026-09-30"),status="검산 보류")})
    replacement=dict(row,per_denominator=31506000)
    apply_review([row,replacement],review)
    assert row["per"] is None and replacement["per"] is not None


def test_cash_flow_requires_matching_currency_and_period_in_the_same_filing():
    observation=dict(start="2025-01-01",end="2025-12-31",filed="2026-02-01",form="10-K",accn="001-25-01")
    data={"cik":1,"facts":{"us-gaap":{
        "NetCashProvidedByUsedInOperatingActivities":{"units":{"USD":[dict(observation,val=30)]}},
        "PaymentsToAcquirePropertyPlantAndEquipment":{"units":{"USD":[dict(observation,val=17)]}}}}}
    assert cash_flow(data,"USD","2026-02-02","2023-01-01")["value"]==13
    data["facts"]["us-gaap"]["PaymentsToAcquirePropertyPlantAndEquipment"]["units"]["USD"][0]["start"]="2025-10-01"
    assert cash_flow(data,"USD","2026-02-02","2023-01-01")["value"] is None


def test_a_rounded_loss_proves_the_sign_only_within_the_known_period():
    from diligence_financials import loss_evidence,reconcile_per
    period=("2025-10-01","2026-09-30")
    def check(amount,margin,day):
        return loss_evidence({period:[("2026-11-04",amount,margin,"기본 EPS × 가중평균주식수","file")]},period[1],day)
    assert check(-4,5,"2026-12-02") is None
    assert check(-8,5,"2026-11-04") is None
    attested=check(-8,5,"2026-12-02")
    review=dict(metrics={"per":{"value":None}},audit={"loss":attested})
    reconcile_per(review)
    assert review["metrics"]["per"]["status"]=="산출 비적용" and review["metrics"]["per"]["source"]=="file"
    review=dict(metrics={k:{"value":10} for k in ("per","pbr","psr")},audit={"종가_대조":"가격 차이"})
    reconcile_per(review)
    assert all(r["value"] is None for r in review["metrics"].values())


def test_share_change_reports_nominal_counts_and_rejects_ambiguous_classes():
    def record(end,filed,val):
        return dict(end=end,filed=filed,val=val,accn="001-26-01")
    rows=[record("2025-09-01","2025-09-15",100),record("2026-09-01","2026-09-15",125)]
    payload={"cik":1,"facts":{"dei":{"EntityCommonStockSharesOutstanding":{"units":{"shares":rows}}}}}
    assert share_change(payload,"2026-10-01",True)["value"]==25
    assert share_change(payload,"2026-10-01",False)["value"] is None
    rows.append(record("2026-09-01","2026-09-15",17))
    assert share_change(payload,"2026-10-01",True)["value"] is None


def test_basic_eps_numerator_uses_the_table_label_and_issuer_context(tmp_path):
    from market_data import _csv
    from shareholder_eps import record_basic_computation
    doc=b"""<html><xbrli:context id="c"><xbrli:entity><xbrli:identifier>00014</xbrli:identifier></xbrli:entity>
    <xbrli:period><xbrli:startDate>2026-07-01</xbrli:startDate><xbrli:endDate>2026-09-30</xbrli:endDate></xbrli:period></xbrli:context>
    <xbrli:unit id="u"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit><table>
    <tr><td>Earnings for basic computations</td><td><ix:nonFraction name="us-gaap:UndistributedEarnings" contextRef="c" unitRef="u" scale="6">179</ix:nonFraction></td></tr>
    <tr><td>Earnings for diluted computations</td><td>182</td></tr><tr><td>Weighted average shares</td></tr></table></html>"""
    filing=dict(date="2026-10-23",url="https://www.sec.gov/Archives/edgar/data/14/filing.htm")
    assert record_basic_computation(doc,tmp_path,filing,"15")==0
    assert record_basic_computation(doc,tmp_path,filing,"14")==1
    assert float(_csv(tmp_path/"shareholder_eps.csv")[0]["value"])==179000000


def test_eps_note_excludes_interest_added_for_diluted_shares(tmp_path):
    from market_data import _csv
    from shareholder_eps import record_basic_computation
    header="""<xbrli:context id="c"><xbrli:entity><xbrli:identifier>14</xbrli:identifier></xbrli:entity>
    <xbrli:period><xbrli:startDate>2026-06-01</xbrli:startDate><xbrli:endDate>2026-08-31</xbrli:endDate></xbrli:period></xbrli:context>
    <xbrli:unit id="u"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>"""
    rows=[("Net income attributable to Issuer Ltd.","NetIncomeLoss",100),("Interest on convertible notes","InterestOnConvertibleDebtNetOfTax",5),
          ("Income for diluted earnings per share","NetIncomeLossAvailableToCommonStockholdersDiluted",105),
          ("Weighted-average shares","WeightedAverageNumberOfSharesOutstandingBasic",50),("Basic EPS","EarningsPerShareBasic",2)]
    def table(rows):
        return header+"<table>"+"".join(f'<tr><td>{label}</td><td><ix:nonFraction contextRef="c" unitRef="u" name="us-gaap:{tag}">{n}</ix:nonFraction></td></tr>' for label,tag,n in rows)+"</table>"
    filing=dict(date="2026-09-29",url="https://www.sec.gov/Archives/edgar/data/14/filing.htm")
    assert record_basic_computation(table([rows[0],*rows[2:]]),tmp_path,filing,"14")==0
    assert record_basic_computation(table(rows),tmp_path,filing,"14")==1
    assert float(_csv(tmp_path/"shareholder_eps.csv")[0]["value"])==100
