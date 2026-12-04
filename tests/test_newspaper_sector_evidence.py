"""A24 sees each issuer's own approved source and cannot reuse prior/future claims."""
import pytest

from newspaper_editor import _packet
from report_methods import build_model


@pytest.mark.parametrize("ticker,name,profile,published,url,quote,claim", [
    ("HBAN","Huntington Bancshares Incorporated","banks","2026-10-22",
     "https://ir.huntington.com/regulatory-sec-filings/all-sec-filings/content/0000049196-26-000084/hban20260930_8kex991.htm",
     "NIM of 3.25% was up 4 basis points","3분기 순이자마진은 전분기보다 4bp 오른 3.25%였다."),
    ("DDOG","Datadog, Inc.","saas","2026-11-04",
     "https://investors.datadoghq.com/news-releases/news-release-details/datadog-announces-third-quarter-2026-financial-results/",
     "$290 million in operating cash flow, and $251 million in free cash flow",
     "3분기 영업현금흐름은 2억9,000만 달러, 잉여현금흐름은 2억5,100만 달러였다."),
])
def test_sector_cards_require_issuer_approval_quote_and_time(ticker,name,profile,published,url,quote,claim):
    item={"ticker":ticker,"name":name}
    source=dict(id=ticker+"-release",url=url,published=published,title=name+" 3Q26",section="Highlights",text=quote)
    late=dict(source,id="late",url=url+"#later",published="2026-11-20",text="Later quarter result.")
    evidence=dict(company=item,as_of="2026-11-19",cutoff="2026-11-19T16:00:00-05:00",
                  sources=[source,late],business="",facts=[],filings=[])
    approved=dict(source_id=source["id"],quote=quote,claim=claim,verified=True)
    unapproved=dict(approved,claim="UNAPPROVED",verified=False)
    later=dict(approved,source_id="late",quote=late["text"],claim="AFTERCLOSE")
    invented=dict(approved,quote="The issuer claims a guarantee.",claim="NOSOURCE")
    model=build_model(item,evidence)
    assert model["profile"]==profile
    packet,_,refs,_=_packet(item,evidence,{"A06":{"findings":[approved,unapproved,later,invented]}},
                            model,model["checks"],[])
    assert packet["F1"]["text"]==claim and packet["F1"]["sources"]==[url]
    assert "F2" not in packet and set(refs)=={url}
    assert "L" in packet
