import pytest

import market_data as market


@pytest.mark.parametrize("income,status",[(-12,"적자"),(0,"순이익 0"),(12,"주식 종류별 발행수·가격 기준 미확인")])
def test_ttm_earnings_can_be_checked_without_a_verified_market_cap(income,status):
    facts=[dict(metric="income",start="2024-01-01",end="2024-12-31",filed="2025-02-11",
                value=income,priority=0,source="SEC",currency="USD")]
    prices={"history":[{"date":"2025-03-03","close":20}]}
    snapshot=market.valuation_on(facts,prices,{},"2025-03-03")
    assert snapshot["per_denominator"]==income and snapshot["per_status"]==status
    assert snapshot["market_cap"] is None and snapshot["per"] is None
    assert snapshot["per_fundamentals_filed"]=="2025-02-11"


def test_latest_reported_half_year_replaces_previous_annual_at_the_close():
    def sales(s,e,amount,filed):
        return dict(metric="revenue",start=s,end=e,value=amount,currency="USD",source=filed,priority=0,filed=filed)
    prior=sales("2024-01-01","2024-06-30",40,"2024-08-01")
    annual=sales("2024-01-01","2024-12-31",120,"2025-02-01")
    half=sales("2025-01-01","2025-06-30",55,"2025-08-01")
    prices={"history":[{"date":"2025-08-01","close":12},{"date":"2025-08-04","close":12}]}
    rows=[prior,annual,half,dict(prior,filed=half["filed"],source=half["source"])]
    at=lambda day:market.valuation_on(rows,prices,{},day)
    assert at("2025-08-01")["fundamentals_date"]=="2024-12-31"
    after=at("2025-08-04")
    assert (after["fundamentals_date"],after["psr_denominator"])==("2025-06-30",135)
    assert after["psr_method"]=="annual_ytd_bridge"
    # An issuer can disclose interim parent profit without publishing comparable sales.
    interim_income=dict(half,metric="income",priority=1)
    after=market.valuation_on([annual,interim_income],prices,{},"2025-08-04")
    assert after["fundamentals_date"]=="2025-06-30" and after["per"] is None


def test_split_adjustment_requires_a_known_price_basis_before_the_split():
    rows=[dict(metric="shares",start="",end="2024-01-10",filed="2024-01-15",value=100,
               currency="shares",source="SEC",priority=0)]
    meta={"valuation_ticker":"ABC","ordinary_single_class":True}
    prices={"history":[{"date":"2024-02-01","close":10},{"date":"2024-03-04","close":12}],
            "splits":{"2024-03-01":2},"price_basis_verified":False}
    before=market.valuation_on(rows,prices,meta,"2024-02-01")
    assert before["market_cap"] is None and "분할" in before["valuation_status"]
    after=market.valuation_on(rows,prices,meta,"2024-03-04")
    assert after["market_cap"]==2400 and after["per"] is None


def test_latest_peng_uses_public_full_year_and_keeps_quarter_end_history():
    prices={"history":[{"date":"2026-08-28","close":49.51},{"date":"2026-12-02","close":45.21},
                       {"date":"2026-12-03","close":46.13}],"partial_session":"2026-12-03"}
    company=market.load_company("PENG","1616533",market.BASE,prices)
    current=company["current_valuation"]
    assert current["price_date"]=="2026-12-02"
    assert current["per_start"]=="2025-08-30"
    assert current["per_fundamentals_date"]=="2026-08-28"
    assert current["per_method"]=="reported_annual"
    assert current["per_denominator"]==151_088_000
    assert current["per_quarter_sum"]==2_006_000+30_825_000+37_208_000+81_267_000
    assert round(current["per_quarter_sum_multiple"],2)==18.00
    assert current["market_cap"]==pytest.approx(60_241_423*45.21)
    assert current["per"]==pytest.approx(60_241_423*45.21/151_088_000)
    assert current["psr_denominator"]==1_731_468_000
    assert current["pbr_denominator"]==520_742_000 and not current["pbr_status"]
    historical=next(q for q in company["fundamentals"] if q["date"]=="2026-08-28")
    assert historical["fundamentals_date"]=="2026-05-29"
    assert historical["price_date"]=="2026-08-28" and historical["per"]!=current["per"]
    assert all(q["date"]!="2026-12-02" for q in company["fundamentals"])


def test_axt_four_quarters_on_two_publication_dates():
    prices={"history":[{"date":"2026-09-30","close":77.41},{"date":"2026-12-02","close":38.48}]}
    company=market.load_company("AXTI","1051627",market.BASE,prices)
    historical=next(q for q in company["fundamentals"] if q["date"]=="2026-09-30")
    assert historical["per_denominator"]==(-1_950_000-3_593_000-1_664_000+11_084_000)
    assert round(historical["per"],2)==1309.27
    current=company["current_valuation"]
    assert current["per_denominator"]==(-3_593_000-1_664_000+11_084_000+25_679_000)
    assert current["per"]==pytest.approx(65_722_351*38.48/current["per_denominator"])
    assert current["per_fundamentals_date"]=="2026-09-30"
    assert current["per_fundamentals_filed"]<current["price_date"]


def test_tssi_fourth_quarter_uses_reported_quarter_loss():
    from financial_snapshot import valuation_facts
    rows,_=valuation_facts('1320760',market.BASE)
    facts=market._Facts(rows,'2022-09-29','USD')
    assert facts.flow['cash_income']['2021-12-31'][0]==-264_000
    assert facts.trailing_common_income('2022-06-30')==322_000


def test_old_share_count_and_book_balance_expire_after_accounting_successor():
    from book_value import BookValues
    balance=dict(metric='verified_common_equity',start='',end='2025-03-31',filed='2025-04-20',
                 value=360,currency='USD',priority=0,source='predecessor',valid_before='2025-05-15')
    shares=dict(balance,metric='shares',value=70,currency='shares')
    new_income=dict(metric='income',start='2025-01-01',end='2025-03-31',filed='2025-05-15',
                    value=12,currency='USD',priority=0,source='successor')
    quotes={'history':[{'date':'2025-05-14','close':20},{'date':'2025-05-16','close':20}]}
    meta={'ordinary_single_class':True,'valuation_ticker':'ABC'}
    assert market.valuation_on([shares,balance,new_income],quotes,meta,'2025-05-14')['market_cap']==1400
    assert market.valuation_on([shares,balance,new_income],quotes,meta,'2025-05-16')['market_cap'] is None
    book=BookValues([balance],'USD')
    assert book.at('2025-05-14','2025-03-31')[0]==360 and book.at('2025-05-16','2025-03-31')[0] is None


def test_current_uses_results_filed_after_last_close_and_flags_unparsed_filing(tmp_path,monkeypatch):
    import financial_snapshot

    def facts(end, year, filed, income, sales):
        return [dict(metric=metric,start=year+"-01-01",end=end,filed=filed,value=value,
                     currency="USD",priority=0,source="https://www.sec.gov/"+filed)
                for metric,value in {"income":income,"revenue":sales}.items()]

    rows=facts("2025-12-31","2025","2026-02-03",10,100)+facts("2025-12-31","2025","2026-02-05",30,150)
    rows.append(dict(metric="shares",start="",end="2026-02-02",filed="2026-02-03",value=100,
                     currency="shares",priority=0,source="SEC"))
    prices={"history":[{"date":"2026-02-04","close":12}], "sessions":{"through":"2026-02-05"}}
    metadata={"ordinary_single_class":True}
    prior=market.valuation_on(rows,prices,metadata,"2026-02-04")
    latest=market.latest_valuation(rows,prices,metadata,"1",tmp_path,cutoff="2026-02-05")
    assert (prior["per"],prior["psr"])==(120,12)
    assert (latest["per"],latest["psr"])==(40,8)
    assert latest["price_date"]=="2026-02-04" and latest["per_fundamentals_filed"]=="2026-02-05"
    monkeypatch.setattr(financial_snapshot,"latest_periodic_filing",lambda *_:
                       {"period":"2026-03-31","filed":"2026-04-25","url":"SEC"})
    pending=market.latest_valuation(rows,prices,metadata,"1",tmp_path,cutoff="2026-04-25")
    assert pending["per"] is None and pending["psr"] is None
    assert pending["fundamentals_date"]=="2026-03-31" and "원표" in pending["psr_status"]
