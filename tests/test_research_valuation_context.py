from unittest.mock import patch

from fastapi.testclient import TestClient

import research
from app import create_app
from peer_valuation import on_session


def packet():
    return dict(ticker="OWN",prices={"source":"https://example.com/stock","history":[1]},
                current_valuation=dict(price_date="2026-12-02",per=31.,per_fundamentals_date="2026-09-30",
                    per_fundamentals_filed="2026-11-04",per_fundamentals_source="https://example.com/new",
                    pbr=4.,pbr_fundamentals_date="2025-12-31",pbr_fundamentals_filed="2026-02-12",
                    pbr_fundamentals_source="https://example.com/book"),
                fundamentals=[dict(date="2025-09-30",price_date="2025-09-29",fundamentals_date="2025-06-30",
                              fundamentals_source="https://example.com/old",per=16.,pbr=2.5,currency="USD",revenue=123)],
                forecast={"consensus":[dict(year=2027,forward_per=21.,price_date="2026-12-02",
                              source="https://example.com/estimate",asof="2026-11-27",provider="Example")]},
                industry_research={"peer_comparison":{"rows":[dict(ticker="PEERX",name="Peer",market="Test",
                    metrics={"per":50.},metric_dates={"per":"2026-12-02"},metric_fundamentals_dates={"per":"2026-08-31"},
                    metric_sources={"per":"https://example.com/competitor"})]}})


def local(question,context):
    return research._local_answer(question,{"summary":""},[],[],False,research._compact(context))


def test_chat_selects_current_historical_or_forward_per_without_switching_denominators():
    context=packet()
    current,sources=local("현재 P/E와 PBR은?",context)
    assert "31.00배" in current and "2026-12-02" in current and "2026-09-30" in current
    assert "4.00배" in current and "2025-12-31" in current
    assert {s["url"] for s in sources}=={"https://example.com/new","https://example.com/book","https://example.com/stock"}
    past,_=local("2025년 3분기 말 PER",context)
    assert "16.00배" in past and "2025-09-29" in past and "31.00배" not in past
    context["requested_valuation"]=dict(price_date="2025-08-27",per=19.,per_fundamentals_date="2025-06-30")
    day,_=local("2025년 8월 27일 PER",context)
    assert "19.00배" in day and "2025-08-27" in day and "분기 말" not in day
    forward,_=local("선행 P/E 전망",context)
    assert "21.00" in forward and "2026-12-02" in forward and "31.00" not in forward
    historical_forward,_=local("2026-10-01 당시 선행 PER 전망",context)
    assert "21.00" not in historical_forward and "없습니다" in historical_forward
    both,_=local("후행 PER와 선행 PER",context)
    assert "31.00" in both and "21.00" in both
    context.pop("current_valuation")
    missing,_=local("현재 PER",context)
    assert "확보하지 못" in missing and "16.00" not in missing


def test_named_peer_cannot_receive_primary_issuer_price_or_prediction():
    context=packet()
    answer,sources=local("PEERX PER은?",context)
    assert "PEERX PER 50.00배" in answer and "2026-08-31" in answer and "31.00" not in answer
    assert sources[0]["url"]=="https://example.com/competitor"
    withheld,_=local("PEERX 선행 P/E",context)
    assert "확인할 수 없" in withheld and "21.00" not in withheld
    context["requested_tickers"]=["OTHER"]
    assert "31.00" not in local("OTHER PER",context)[0]
    assert research.valuation_tickers("OWN과 OTHER의 USD 기준 TTM P/E",lambda x:True)==["OWN","OTHER"]
    prior=[{"role":"user","content":"PEERX의 2025-08-27 PER은?"}]
    follow=research.valuation_followup("그날 PBR은?",prior)
    assert "PEERX" in follow and research.valuation_query_day(follow)=="2025-08-27"
    assert "2025-08-27" not in research.valuation_followup("그럼 현재 PBR은?",prior)


def test_mismatched_peer_cik_cannot_use_previous_session_or_other_issuer(tmp_path):
    (tmp_path/"prices").mkdir()
    (tmp_path/"prices"/"OWN.csv").write_text("date,close\n2026-12-02,50\n")
    (tmp_path/"universe.csv").write_text("ticker,cik\nOWN,123\n")
    obs=dict(metrics={"per":9},metric_dates={"per":"2026-12-02"},metric_sources={"per":"other"})
    on_session(obs,tmp_path,"OWN","456","2026-12-02")
    assert "불일치" in obs["valuation_status"] and "per" not in obs["metrics"]


def test_cached_company_route_preserves_current_packet_separately_from_quarters(tmp_path):
    data=tmp_path/"data"
    data.mkdir()
    (data/"universe.csv").write_text("ticker,name,cik,kind\nOWN,Example,123,보통주\n",encoding="utf8")
    app=create_app(data,tmp_path/"runtime",workers=False)
    context=packet()
    with TestClient(app,base_url="http://127.0.0.1") as client, \
         patch("market_data.load_company",return_value=context):
        company=client.get("/api/company/OWN?cached=true").json()
        assert company["current_valuation"]==context["current_valuation"] and company["fundamentals"][0]["per"]==16.


def test_report_requires_exact_cutoff_session_and_public_denominator():
    from report_editor import build_spec
    from report_methods import build_model
    ctx=packet()
    item=dict(ticker="OWN",name="Example")
    ev=dict(as_of="2026-12-02",cutoff="2026-12-02T16:00:00-05:00",sources=[],facts=[],
            valuation_as_of={**ctx["current_valuation"],"price_source":ctx["prices"]["source"]},
            prices=[dict(date="2026-12-02",close=50)])
    def summary():
        model=build_model(item,ev)
        return build_spec(item,ev,{},model,model["checks"],[])["pages"][0]
    assert "31.00배" in str(summary()["rows"]) and "2026-09-30" in str(summary()["rows"])
    ev["valuation_as_of"]["per_fundamentals_filed"]="2026-12-03"
    assert "31.00배" not in str(summary()["rows"])
    ev["valuation_as_of"].update(price_date="2026-12-01",per_fundamentals_filed="2026-11-04")
    assert "31.00배" not in str(summary()["rows"])
