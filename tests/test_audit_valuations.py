from tools.audit_valuations import independent_income, observations
from market_data import _write_csv, attach_per_review


def test_review_follows_the_same_issuer_period_currency_and_value(tmp_path):
    review=dict(ticker='ABC',cik='10',day='2025-03-03',start='2024-01-01',end='2024-12-31',
                filed='2025-02-21',current=1,currency='USD',income=10,reference=12,method='basic EPS',sources='one | two')
    _write_csv(tmp_path/'per_review_flags.csv',list(review),[review])
    row=dict(price_date=review['day'],per_start=review['start'],per_fundamentals_date=review['end'],
             per_fundamentals_filed=review['filed'],currency='USD',per_denominator=10)
    restated=dict(row,per_denominator=12)
    later=dict(row,price_date='2025-03-04')
    attach_per_review([row,restated],'ABC','11',tmp_path)
    assert 'per_review' not in row
    attach_per_review([row,restated,later],'ABC','00010',tmp_path)
    assert row['per_review']['reference']==12 and row['per_review']['sources']==['one','two']
    assert 'per_review' not in restated
    assert later['per_review']==row['per_review']


def test_eps_and_shares_must_come_from_same_filing():
    base=dict(start="2024-01-01",end="2024-12-31",filed="2025-02-01",form="10-K",accn="0000000123-25-000001")
    eps=dict(base,val=2.10)
    shares=dict(base,val=3_000_000)
    payload={"cik":123,"facts":{"us-gaap":{
        "EarningsPerShareBasic":{"units":{"USD/shares":[eps]}},
        "WeightedAverageNumberOfSharesOutstandingBasic":{"units":{"shares":[dict(shares,accn="other")]}}}}}
    assert not observations(payload,"USD")
    payload["facts"]["us-gaap"]["WeightedAverageNumberOfSharesOutstandingBasic"]["units"]["shares"]=[shares]
    periods=observations(payload,"USD")
    assert independent_income(periods,base["end"],base["start"],"2025-02-01") is None
    assert independent_income(periods,base["end"],base["start"],"2025-02-02")[0][1][1]==6_300_000


def test_fourth_quarter_residual_starts_on_the_requested_boundary():
    def evidence(v):return [("2025-11-01",v,0,"보통주 귀속 순이익 원표","sec")]
    periods={("2024-01-01","2024-12-31"):evidence(100),("2024-01-01","2024-09-30"):evidence(75),
             ("2025-01-01","2025-03-31"):evidence(11),("2025-04-01","2025-06-30"):evidence(20),
             ("2025-07-01","2025-09-30"):evidence(10)}
    proof=independent_income(periods,"2025-09-30","2024-10-01","2025-11-02")
    assert sum(sign*p[1] for sign,p in proof)==66
    assert independent_income(periods,"2025-09-30","2024-10-02","2025-11-02") is None
