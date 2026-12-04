from datetime import date

import market_data as m


def test_costco_retail_fiscal_quarters(monkeypatch):
    class SnapshotDate(date):
        @classmethod
        def today(cls):
            return cls(2026,12,3)

    monkeypatch.setattr(m,"date",SnapshotDate)
    facts=m._csv(m.BASE/"909832"/"facts.csv")
    known=m._Facts(facts,"2026-12-03","USD")
    # September 2023 had a 17-week fourth quarter. August 2026 had 16 weeks.
    assert known.flow["revenue"]["2023-09-03"][0] == 78_939_000_000
    assert known.flow["revenue"]["2026-08-30"][0] == 95_723_000_000
    assert known.ttm("revenue","2026-08-30") == 303_154_000_000
    # Q4 must also work when the issuer supplies only annual and 36-week YTD.
    cumulative=[r for r in facts if not (r["start"]=="2026-05-11" and r["end"]=="2026-08-30")]
    assert m._Facts(cumulative,"2026-12-03","USD").flow["revenue"]["2026-08-30"][0] == 95_723_000_000
    dates=sorted(d for d in known.flow["revenue"] if "2016-12-03" <= d <= "2026-12-03")
    assert len(dates)==39 and dates[-1]=="2026-08-30"
    history=[dict(date=(date.fromisoformat(d)-m.timedelta(days=2)).isoformat(),close=10) for d in dates]
    ds=m.load_company("COST","909832",m.BASE,prices={"history":history})["fundamentals"]
    assert [r["date"] for r in ds] == dates
    assert all(all(r[k] is not None for k in ("per","pbr","psr")) for r in ds)


def test_unrelated_long_stubs_and_half_years_are_not_quarters():
    def fact(start,end):
        return dict(start=start,end=end,metric="revenue",filed="2024-08-01",
                    value=100,currency="USD",source="reported",priority=0)
    known=m._Facts([fact("2023-01-01","2023-04-22"),fact("2024-01-01","2024-06-30")],
                   "2024-08-01","USD")
    assert not known.flow["revenue"]
