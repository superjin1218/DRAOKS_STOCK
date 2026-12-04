import csv
from datetime import date

import pytest

from tools import build_shell_roles as shell


SEARCH = [
    'Fresh IPO Inc. (the “Company”) is a newly organized blank check company.',
    'As of September 30, 2026, the Company had not commenced any operations.',
    'Since our public offering, our activities have focused on identifying a target company for a business combination.',
]


@pytest.mark.parametrize("text", [
    "Our success depends on our directors until we have completed our initial business combination.",
    "Payment will be due 30 days from the date the Company consummated its initial business combination.",
    "The Company will redeem all outstanding public shares on June 4, 2027 if a transaction has not closed.",
    "The Company will redeem all outstanding public shares on June 4, 2027.",
    "On February 5, 2026, we agreed to defer the fee until the Company completed its initial business combination.",
    "On September 29, 2025, SSEA entered into a letter of intent with Forever.",
])
def test_conditional_closing_and_third_party_deals_do_not_change_status(text):
    assert shell.adverse([text]) is None


@pytest.mark.parametrize(("text","state"), [
    ("On November 20, 2026, the Company consummated its initial business combination with Target Inc.","combination_completed"),
    ("The Business Combination closed on November 20, 2026.","combination_completed"),
    ("The board elected to liquidate the Company and return the funds to public shareholders.","liquidation"),
    ("On September 2, 2026, the Company entered into a definitive merger agreement with ABC Corp.","combination_agreed"),
    ("In November 2026, the Company entered into a non-binding letter of intent with a prospective target.","letter_of_intent"),
    ("The Merger Agreement with HZJL was terminated on October 30, 2026.","agreement_terminated_review"),
])
def test_actual_transactions_are_separated(text,state):
    result=shell.adverse([text])
    assert result and result[0]==state and result[1] in text


def test_issuer_proofs_are_distinct_from_partners_and_future_industries():
    assert set(shell.state_quotes(SEARCH))=={"identity","operations","search"}
    assert "identity" not in shell.state_quotes(["A potential customer is a blank check company."])
    replacement="All activity from inception through September 30, 2026 relates to the Company’s formation and the initial public offering."
    assert shell.state_quotes([replacement])["operations"]==replacement
    assert "search" not in shell.state_quotes(["However, if our estimate of the costs of identifying a target business changes, we may need other financing."])


def test_unavailable_followup_excludes_search_and_existing_redemption_is_separate(monkeypatch):
    base=dict(filed="2026-11-15",acc="primary",form="10-Q",items=set(),url="https://www.sec.gov/primary")
    later=dict(filed="2026-11-20",acc="event",form="8-K",items={"8.01"},url="https://www.sec.gov/event")
    history=[later,base]
    texts={"primary":SEARCH}
    monkeypatch.setattr(shell,"submission",lambda cik,cache:history)
    monkeypatch.setattr(shell,"blocks",lambda cache,e,fetch:texts.get(e["acc"],[]))
    def review(existing=()):
        return shell.review(dict(ticker="XYZ",cik="123",checked="2026-12-02",name="Fresh IPO Inc."),None,existing,date(2026,12,3),False)
    assert review()["status"]=="later_filing_pending"
    texts["event"]=["The underwriters exercised their over-allotment option in full."]
    assert review()["status"]=="search"
    assert review({"123"})["status"]=="redemption_class"
    texts["event"]=["On November 19, 2026, the company consummated its initial business combination with Target."]
    closed=review({"123"})
    assert (closed["status"],closed["event_date"],closed["event_source"])==("combination_completed","2026-11-20",later["url"])
    later["items"]={"5.06","2.01"}
    later["filed"]="2025-10-18"
    texts["event"]=[]
    assert review()["status"]=="shell_status_changed"


def test_bundled_search_roles_are_supported_and_disjoint_from_redemption_class():
    def read(filename):
        with (shell.ROOT/"data"/filename).open(encoding="utf-8-sig",newline="") as f:
            return list(csv.DictReader(f))
    roles=read("shell_roles.csv")
    audit={r["cik"]:r for r in read("shell_review.csv")}
    assert roles and {r["cik"] for r in roles}=={k for k,a in audit.items() if a["status"]=="search"}
    assert all(r["code"]=="FIN.VEH.SEARCH" and r["scope"]=="company" for r in roles)
    for r in roles:
        a=audit[r["cik"]]
        assert a["identity_quote"] and a["operations_quote"] and a["search_quote"]==r["quote"]
        assert a["open_documents"]=="0" and a["redemption_verified"]=="0"
        assert r["source"]==a["source"] and r["source"].startswith("https://www.sec.gov/Archives/edgar/data/"+r["cik"]+"/")


def test_redemption_denominator_uses_public_exit_date_and_keeps_prior_eligible_period(tmp_path):
    def save(file,header,rows):
        with (tmp_path/file).open("w",encoding="utf-8",newline="") as f:
            w=csv.writer(f)
            w.writerow(header.split())
            w.writerows(rows)
    issuers=[("1","CLOSE"),("2","LIQ"),("3","AGREE"),("4","UNRELATED")]
    save("universe.csv","cik ticker",issuers)
    statements=[(c,t,"2026-11-16","2026-09-30",100) for c,t in issuers]
    save("spac_redemptions.csv","cik ticker filed period redeemable_common_musd",statements)
    save("shell_exits.csv","cik status event_date event_source",[
        ("1","combination_completed","2026-11-20","https://www.sec.gov/Archives/edgar/data/1/doc.htm")])
    save("shell_review.csv","cik status event_date event_source",[
        ("2","liquidation","2026-11-22","https://www.sec.gov/Archives/edgar/data/2/doc.htm"),
        ("3","combination_agreed","2026-11-19","https://www.sec.gov/Archives/edgar/data/3/doc.htm"),
        ("4","liquidation","2026-11-18","https://www.sec.gov/Archives/edgar/data/2/other-issuer.htm")])
    with shell.open_store(tmp_path) as db:
        db.executemany("INSERT INTO issuers(cik,ticker,sic) VALUES (?,?,'6770')",issuers)
    cohort=shell.spac_peers.eligible
    assert not cohort(tmp_path,"2026-11-15")
    assert set(cohort(tmp_path,"2026-11-19"))=={"CLOSE","LIQ","AGREE","UNRELATED"}
    assert set(cohort(tmp_path,"2026-11-20"))=={"LIQ","AGREE","UNRELATED"}
    assert set(cohort(tmp_path,"2026-11-22"))=={"AGREE","UNRELATED"}
