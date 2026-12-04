import tempfile
from pathlib import Path
import unittest
import requests
import json
from unittest.mock import patch
import research
import codex_bridge


class GraphTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "local.sqlite"
        research.init(self.db)

    def test_lookup_is_scoped_by_market_and_ticker(self):
        with patch.object(research, "codex_status", return_value={"authenticated":False}):
            answer = research.chat(self.db, "LRCX", "램리서치", "0000707549", "습식 세정 경쟁사는?", {})
            self.assertIn("SEMES", answer["answer"])
            self.assertNotIn("Hitachi", answer["answer"])
            self.assertTrue(answer["sources"][0]["url"].startswith("https://www.sec.gov/"))
            follow = research.chat(self.db, "LRCX", "램리서치", 707549, "그럼 그 시장의 경쟁사는?", {})
            self.assertIn("SEMES", follow["answer"])
            self.assertNotIn("Hitachi", follow["answer"])
            self.assertEqual(len(research.history(self.db,"LRCX")), 4)
            self.assertEqual(research.history(self.db, "NVDA"), [])
            self.assertTrue(research.profile(self.db,"GOOG","0001652044")["classification"])
            pic = research.chat(self.db, "LRCX", "램리서치", 707549, "PECVD에서 경쟁사는?", {})
            self.assertNotIn("원자층 증착",pic["answer"])

    def test_taxonomy_tree_and_sources(self):
        terms = {r["code"]:r for r in research.taxonomy_rows(self.db)}
        self.assertTrue(all(not r["parent"] or r["parent"] in terms for r in terms.values()))
        rejected = {"url":"https://localhost/admin","quote":"a"*22}
        self.assertFalse(research._confirmed(rejected,"707549",lambda _:self.fail()))
        company = research.profile(self.db,"ASML",937966)
        self.assertTrue(all(row["code"].endswith(".DUV") for row in company["peers"]))

    def test_baseline_is_separate_from_deep_graph(self):
        rows = [dict(ticker="EXMP",cik="901",industry="Test segment",sector="Finance",
                     industry_ko="확인용 업종",sector_ko="금융",date="2024-02-02")]
        research.refresh_industries(self.db,rows)
        research.refresh_industries(self.db,[dict(rows[0],industry="Older",date="2024-01-01")])
        result = research.profile(self.db,"EXMP",901)
        self.assertEqual(result["coverage"],"broad")
        self.assertEqual(result["classification"][0]["name"], "확인용 업종")
        self.assertEqual(result["peers"],[])
        self.assertIn("Nasdaq",result["sources"][0]["title"])
        self.assertTrue(any(r["name_ko"]=="확인용 업종" for r in research.taxonomy_rows(self.db)))
        self.assertEqual(research.profile(self.db,"LRCX",707549)["coverage"],"deep")

    def test_seeded_inference_is_idempotent_and_has_two_sources(self):
        p = research.profile(self.db,"MSFT",789019)
        inferred = [r for r in p["peers"] if r["type"]=="inferred"]
        self.assertTrue(inferred)
        for edge in inferred:
            self.assertNotEqual(edge["url"],edge["other_url"])
            self.assertTrue(edge["other_quote"])
            self.assertIn(edge["other_url"],{s["url"] for s in p["sources"]})
        research.init(self.db)
        self.assertEqual(len(p["peers"]),len(research.profile(self.db,"MSFT",789019)["peers"]))

    def test_cross_border_sources_require_identity_and_independent_text(self):
        text = "The company sells wet wafer cleaning equipment."
        candidate = dict(other_url="https://www.semes.com/products/clean",
                         other_quote=text,name="SEMES")
        with patch.object(research, "_official_text",return_value=text.casefold()):
            self.assertTrue(research._confirmed(candidate,"707549",lambda _:self.fail(),True))
        self.assertEqual(research._official_text("https://unexpected.example/product","SEMES"),"")
        self.assertEqual(research._official_text("http://www.semes.com/product","SEMES"),"")
        with patch.object(research.socket,"getaddrinfo",return_value=[(2,1,6,"",("127.0.0.1",443))]):
            self.assertEqual(research._official_text("https://www.semes.com/products/clean","SEMES"),"")

    def test_validation_accepts_only_grounded_rows(self):
        url = "https://www.sec.gov/Archives/edgar/data/987/000000098726000001/a.htm"
        passage = "Our principal competitor in the etch tool market is Shinwa Devices GmbH."
        m = dict(code="SEMI.EQ.FE.ETCH",evidence="식각 장비 생산",quote=passage,url=url,date="2023-01-01")
        p = dict(m, name="Shinwa Devices GmbH", type="direct")
        generic="Our competitors sell indoor and outdoor lighting."
        supplier="Our competitors sell lighting; our suppliers include Shinwa Devices GmbH."
        candidates=[p,dict(p,name="Fictional"),dict(p,name="Outdoor Holding Company",quote=generic),
                    dict(p,name="Indoor Lighting Corporation",quote=generic.title()),dict(p,quote=supplier)]
        responses = [{"summary":"식각 시스템 제조", "markets":[m]}, {"peers":candidates},
                     {"markets":[0],"peers":list(range(len(candidates)))}]
        with patch.object(research, "codex_status",return_value={"authenticated":True,"model_verified":True}), \
             patch.object(research, "run_agent", side_effect=responses) as agent, \
             patch.object(research, "_sec_text",return_value="\n".join((passage,generic,supplier))):
            result = research.enrich(self.db, "EXAMPLE", "example","987")
        self.assertEqual([r["name"] for r in result["peers"]], ["Shinwa Devices GmbH"])
        self.assertIn("3곳 미만이면",agent.call_args_list[1].args[1])
        with research._connection(self.db) as db:
            self.assertEqual([(r["name"],r["quote"]) for r in db.execute("SELECT * FROM rg_peer WHERE issuer='987'")],
                             [("Shinwa Devices GmbH",passage)])
        self.assertEqual(result["classification"][0]["quote"], passage)

    def test_legacy_direct_edges_use_independent_source_for_profile_and_chat(self):
        url="https://www.sec.gov/Archives/edgar/data/987/000000098726000001/a.htm"
        code="SEMI.EQ.FE.ETCH"
        lines=["Our competitors provide indoor and outdoor lighting.", "Our major competitors are Daikin Industries, Ltd. and SEMES.",
               "Our competitors include special optics systems.", "Our customers include Daikin Industries, Ltd."]
        peers=[("Outdoor Holding Company",lines[0]),("Daikin Industries, Ltd.",lines[1]),("SEMES",lines[1]),
               ("Special Optics Systems, Inc.",lines[2].title()),("Market Holdings",""),("Shinwa Devices GmbH",
                 "Our competitors include Shinwa Devices GmbH.")]
        with research._connection(self.db) as db:
            db.execute("INSERT INTO rg_market VALUES (?,?,?,?,?,?)",("987",code,"식각",url,"2023-01-01",lines[1]))
            db.executemany("INSERT INTO rg_passage VALUES (?,?,?,?,?)",
                           [(url,s,"captured_filing","Competition","2023-01-01") for s in lines])
            db.executemany("INSERT INTO rg_peer VALUES (?,?,?,?,?,?,?,?,?,?)",
                           [("987",code,n,"direct","식각 경쟁",url,"2023-01-01",q,"","") for n,q in peers])
        expected={"Daikin Industries, Ltd.","SEMES"}
        self.assertEqual({p["name"] for p in research.profile(self.db,"EXM",987)["peers"]},expected)
        with patch.object(research,"codex_status",return_value={"authenticated":False}):
            answer=research.chat(self.db,"EXM","Example",987,"식각 경쟁사는?",{})["answer"]
        for n,q in peers:
            if n in expected:self.assertIn(n,answer)
            else:self.assertNotIn(n,answer)

    def test_named_passage_uses_issuer_spelling_and_competition_scope(self):
        from peer_passages import source_named_mention as check
        official="Hewlett Packard Enterprise Company"
        for quote in ("We compete with HPE in integrated systems.",
                      "Our competitors include Hewlett Packard Enterprise."):
            self.assertEqual(check(official,quote,quote),quote)
        for sentence in ("Our competitors do not include HPE.", "We no longer compete with HPE.",
                         "Our customers include HPE.", "We compete with vendors in outdoor lighting."):
            self.assertFalse(check(official,sentence,sentence,competition_section=True))
        self.assertFalse(check("Special Optics Systems, Inc.","Our competitors sell Special Optics Systems.",
                               "Our competitors sell special optics systems."))
        self.assertFalse(check("Outdoor Holding Company","Our competitors sell indoor and outdoor lighting.",
                               "Our competitors sell indoor and outdoor lighting."))

    def test_blocked_filing_keeps_exact_passages_and_limits_retries(self):
        url = "https://www.sec.gov/Archives/edgar/data/987/000000098726000001/a.htm"
        target = {"url":url,"code":"SEMI.DES.GPU","quote":"Example develops programmable graphics units."}
        response = requests.Response()
        response.status_code = 403
        denied = requests.HTTPError(response=response)
        with patch.object(research,"_archive_pause_until",0), \
             patch.object(research,"_sec_text",side_effect=denied) as original, \
             patch.object(research,"indexed_passages",return_value=[(target["quote"],"Business")]) as indexed:
            reader = research._FilingReader(self.db,[target])
            self.assertTrue(research._confirmed(target,"987",reader))
            self.assertFalse(research._confirmed(dict(target,quote="Example builds private jet aircraft."),"987",reader))
            self.assertTrue(research._confirmed(target,"987",research._FilingReader(self.db,[target])))
            self.assertEqual(original.call_count,1)
            self.assertEqual(indexed.call_count,1)
            self.assertNotIn(target["quote"],str(indexed.call_args))
        with research._connection(self.db) as db:
            self.assertEqual(db.execute("SELECT method FROM rg_passage WHERE url=?",(url,)).fetchone()[0],"codex_indexed_filing")

    def test_unconfirmed_lookup_does_not_publish(self):
        url = "https://www.sec.gov/Archives/edgar/data/987/000000098726000001/a.htm"
        target = {"url":url,"code":"SEMI.DES.GPU","quote":"An unverified claim about a competitor."}
        with patch.object(research,"_archive_pause_until",0), \
             patch.object(research,"_sec_text",side_effect=requests.ConnectionError()), \
             patch.object(research,"indexed_passages",return_value=[]) as indexed:
            self.assertFalse(research._confirmed(target,"987",research._FilingReader(self.db,[target])))
            self.assertFalse(research._confirmed(target,"987",research._FilingReader(self.db,[target])))
            self.assertEqual(indexed.call_count,1)
        other = url.replace("000001","000002")
        event = lambda item:json.dumps({"type":"item.completed","item":item})
        self.assertFalse(codex_bridge._filing_snippets(event({"type":"agent_message","text":url}),url))
        self.assertFalse(codex_bridge._filing_snippets(event({"type":"web_search","action":{"type":"open_page","url":url}}),url))
        result = {"type":"text_result","url":url,"snippet":target["quote"],"title":"Competition"}
        tool_event = lambda r:event({"type":"web_search","action":{"type":"find_in_page","pattern":"competitor"},"results":[r]})
        self.assertFalse(codex_bridge._filing_snippets(tool_event(dict(result,url=other)),url))
        self.assertFalse(codex_bridge._filing_snippets(tool_event(dict(result,snippet="Total lines: 3021")),url))
        self.assertEqual(codex_bridge._filing_snippets(tool_event(result),url)[0]["text"],target["quote"])

    def test_audited_server_fpga_edge_has_capture(self):
        edges = research.profile(self.db,"AMD",2488)["peers"]
        edge = next(p for p in edges if p["name"]=="Altera")
        self.assertEqual(edge["verification"],"captured_filing")
        self.assertEqual(edge["code"],"SEMI.DES.FPGA")
        self.assertIn("FPGA",edge["quote"])


if __name__ == "__main__":
    unittest.main()
