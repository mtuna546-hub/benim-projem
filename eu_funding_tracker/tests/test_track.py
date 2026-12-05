import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import track  # noqa: E402

FIXTURE = Path(__file__).parent / "sample_response.json"


class TrackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        csv_path = Path(self.tmp.name) / "academics.csv"
        csv_path.write_text(
            "name,department,email,focus_areas,keywords\n"
            "# comment line\n"
            "Test Akademisyen,Bilgisayar Müh.,t@x.edu.tr,digital_ai,supply chain resilience\n"
            "Başka Akademisyen,Hukuk,b@x.edu.tr,law_governance,\n",
            encoding="utf-8",
        )
        self._orig = track.ACADEMICS_PATH
        track.ACADEMICS_PATH = csv_path
        track.load_academics.__defaults__ = (csv_path,)

    def tearDown(self):
        track.ACADEMICS_PATH = self._orig
        track.load_academics.__defaults__ = (self._orig,)
        self.tmp.cleanup()

    def hits(self):
        return json.loads(FIXTURE.read_text(encoding="utf-8"))["results"]

    def test_matching_and_report(self):
        state = {"seen": {}, "last_run": None}
        now = datetime(2026, 9, 28, tzinfo=timezone.utc)
        (title, md, html_body), (_, summary, _), new_count = track.run(self.hits(), state, now=now)

        self.assertEqual(new_count, 1)  # the LIFE nature call does not match the profile
        self.assertIn("HORIZON-CL4-2027-DIGITAL-01-01", state["seen"])
        self.assertNotIn("LIFE-2027-NAT-01", state["seen"])
        self.assertIn("Test Akademisyen", md)
        self.assertNotIn("Başka Akademisyen", md)
        self.assertIn("İTO", md)
        self.assertIn("Teknopark İstanbul", md)
        self.assertIn("BTM", md)
        self.assertNotIn("BİM", md)
        self.assertIn("Türkiye ilişkili", md)
        self.assertIn("15.10.2026", md)  # within 30-day deadline window
        self.assertIn("<h1", html_body)
        self.assertIn("En uygun açık çağrılar", summary)

        # second run: nothing new
        _, (_, md2, _), new_count2 = track.run(self.hits(), state, now=now)
        self.assertEqual(new_count2, 0)
        self.assertIn("eşleşen yeni bir çağrı bulunamadı", md2)

    def test_generic_body_words_alone_do_not_match(self):
        hit = {"metadata": {
            "identifier": ["HORIZON-X-01"],
            "title": ["Advanced materials for batteries"],
            "descriptionByte": ["SMEs, startups, supply chain, cloud, software, trade, export, fintech."],
        }}
        state = {"seen": {}, "last_run": None}
        _, _, new_count = track.run([hit], state)
        self.assertEqual(new_count, 0)  # no focus keyword in the title

    def test_programme_label_falls_back_to_identifier_prefix(self):
        self.assertEqual(track.programme_label("43108390", "X"), "Horizon Europe")
        self.assertEqual(track.programme_label("44181033", "EDF-2026-RA-01"), "European Defence Fund")
        self.assertEqual(track.programme_label("999", "UNKNOWN-1"), "UNKNOWN")


    def test_engineering_profile_weights_programmes(self):
        eng = track.load_profile(track.HERE / "profile_muhendislik.json")
        base = track.load_profile()
        self.assertEqual(eng["ecosystem"], base["ecosystem"])  # inherited from profile.json
        hits = [
            {"metadata": {"identifier": ["HORIZON-JU-CHIPS-2026-RIA-01"],
                          "title": ["Power electronics and sensors for next-generation chips"]}},
            {"metadata": {"identifier": ["HORIZON-CL2-2026-HERITAGE-01"],
                          "title": ["AI tools for cultural heritage"]}},
        ]
        state = {"seen": {}, "last_run": None}
        (_, md, _), _, new_count = track.run(hits, state, profile=eng)
        self.assertEqual(new_count, 1)
        self.assertIn("HORIZON-JU-CHIPS-2026-RIA-01", md)
        self.assertIn("(program +4)", md)
        self.assertNotIn("cultural heritage", md)  # Cluster 2 penalty drops it

        # The general profile still keeps the cultural-heritage call.
        (_, md_general, _), _, _ = track.run(hits, {"seen": {}, "last_run": None}, profile=base)
        self.assertIn("AI tools for cultural heritage", md_general)

    def test_issue_body_nests_general_report(self):
        body, comments = track.build_issue_body([("Mühendislik", "# Müh raporu"), ("Genel", "# Genel rapor")],
                                                extra="## EIT ve HEI çağrıları")
        self.assertTrue(body.startswith("# Müh raporu"))
        self.assertIn("<details>", body)
        self.assertIn("# Genel rapor", body)
        self.assertTrue(body.endswith("## EIT ve HEI çağrıları"))
        self.assertEqual(comments, [])

        # A general report that does not fit is posted as a comment, never dropped.
        big, comments = track.build_issue_body([("Müh", "x" * 50000), ("Genel", "y" * 20000)], extra="EIT")
        self.assertLess(len(big), track.ISSUE_BODY_LIMIT)
        self.assertIn("ilk yorumda", big)
        self.assertEqual(comments, ["y" * 20000])


    def test_stale_and_multi_cutoff_deadlines(self):
        now = datetime(2026, 9, 29, tzinfo=timezone.utc)
        hits = [
            {"metadata": {"identifier": ["HORIZON-CL4-2024-DIGITAL-01"],
                          "title": ["AI-powered robots for trade and logistics"],
                          "deadlineDate": ["2024-03-19T17:00:00.000+0000"]}},
            {"metadata": {"identifier": ["HORIZON-CL4-2026-DIGITAL-02"],
                          "title": ["AI-powered robots for supply chain logistics"],
                          "deadlineDate": ["2026-02-01T17:00:00.000+0000", "2027-02-01T17:00:00.000+0000"]}},
        ]
        (_, md, _), _, new_count = track.run(hits, {"seen": {}, "last_run": None}, now=now)
        self.assertEqual(new_count, 1)
        self.assertNotIn("HORIZON-CL4-2024-DIGITAL-01", md)
        self.assertIn("**Son başvuru:** 01.02.2027", md)
        self.assertIn("1 çağrı elendi", md)


    def test_edf_calls_are_excluded_from_both_profiles(self):
        hits = [{"metadata": {"identifier": ["EDF-2026-RA-SENS-MSDT"],
                              "title": ["Multidomain sensors and AI for logistics and supply chain"]}}]
        for name in ("profile.json", "profile_muhendislik.json"):
            profile = track.load_profile(track.HERE / name)
            _, _, new_count = track.run(hits, {"seen": {}, "last_run": None}, profile=profile)
            self.assertEqual(new_count, 0, name)

    def test_parse_topic_details(self):
        data = {"TopicDetails": {
            "actions": [{"types": [{"typeOfAction": "HORIZON-RIA HORIZON Research and Innovation Actions",
                                    "typeOfMGA": [{"abbreviation": "HORIZON-AG-LS"}]}]}],
            "budgetOverviewJSONItem": {"budgetTopicActionMap": {"1": [
                {"action": "HORIZON-OTHER-01 - HORIZON-IA", "minContribution": 1, "maxContribution": 1},
                {"action": "HORIZON-CL4-2027-01-X-01 - HORIZON-RIA HORIZON Research and Innovation Actions",
                 "budgetYearMap": {"2027": "30000000"}, "minContribution": 4000000,
                 "maxContribution": 6000000, "expectedGrants": 5}]}}}}
        d = track.parse_topic_details("HORIZON-CL4-2027-01-X-01", data)
        self.assertEqual(d["mga"], "HORIZON-AG-LS")
        self.assertEqual(track.short_action(d["action_full"]), "RIA")
        self.assertEqual((d["min"], d["max"], d["grants"], d["budget"]), (4000000, 6000000, 5, 30000000))
        self.assertEqual(track.short_action(None, "Robots for industry (IA)"), "IA")
        self.assertEqual(track.short_action("HORIZON-JU-RIA HORIZON JU Research"), "JU-RIA")

    def test_lump_sum_ria_csa_ranked_first_then_ia(self):
        hits = [
            {"metadata": {"identifier": [f"HORIZON-CL4-2027-0{i}"],
                          "title": [f"Artificial intelligence for supply chain logistics {i}"]}}
            for i in range(1, 5)
        ]
        details = {
            "HORIZON-CL4-2027-01": {"action_full": "HORIZON-IA x", "mga": "HORIZON-AG"},
            "HORIZON-CL4-2027-02": {"action_full": "HORIZON-IA x", "mga": "HORIZON-AG-LS"},
            "HORIZON-CL4-2027-03": {"action_full": "HORIZON-CSA x", "mga": "HORIZON-AG-LS"},
            "HORIZON-CL4-2027-04": {"action_full": "HORIZON-RIA x", "mga": "HORIZON-AG-LS", "min": 3000000,
                                    "max": 5000000, "grants": 4},
        }
        cache = {}
        (_, md, _), (_, summary, _), _ = track.run(
            hits, {"seen": {}, "last_run": None}, details_fetcher=lambda i: details[i], details_cache=cache)
        pos = {i: md.index(f"HORIZON-CL4-2027-0{i}`") for i in (1, 2, 3, 4)}
        # RIA/CSA lump sum, then IA lump sum, then budget-based
        self.assertLess(max(pos[3], pos[4]), pos[2])
        self.assertLess(pos[2], pos[1])
        self.assertIn("Lump sum öncelikli çağrılar", summary)
        self.assertIn("`HORIZON-CL4-2027-04`** · RIA · Lump Sum", summary)
        self.assertIn("proje başı 3–5 M€", md)
        self.assertIn("Tüm eşleşen çağrılar (4)", md)
        self.assertIn("HORIZON-CL4-2027-04", cache)

        profile = dict(track.load_profile(), only_lump_sum=True)
        (_, md_ls, _), _, _ = track.run(hits, {"seen": {}, "last_run": None}, profile=profile,
                                        details_fetcher=lambda i: details[i])
        self.assertNotIn("HORIZON-CL4-2027-01`", md_ls)

    def test_cancelled_and_cascade_calls(self):
        hits = [
            {"metadata": {"identifier": ["HORIZON-EIE-2027-01-CONNECT-01-CANCELLED"],
                          "title": ["Startup Europe for entrepreneurship"]}},
            {"metadata": {"identifier": ["HORIZON-CL4-2023-DIGITAL-EMERGING-01-02"],
                          "title": ["Artificial intelligence and robotics for logistics"],
                          "url": ["https://ec.europa.eu/.../competitive-calls-cs/45634882"]}},
        ]
        (_, md, _), _, new_count = track.run(hits, {"seen": {}, "last_run": None},
                                             details_fetcher=lambda i: self.fail("no fetch for cascade"))
        self.assertEqual(new_count, 1)
        self.assertNotIn("CANCELLED", md)
        self.assertIn("Kaskad fonlama (FSTP)", md)


    def test_partner_search_drafts(self):
        eng = track.load_profile(track.HERE / "profile_muhendislik.json")
        now = datetime(2026, 10, 21, tzinfo=timezone.utc)
        hits = [
            {"metadata": {"identifier": ["HORIZON-CL4-2027-01-LS-RIA"],
                          "title": ["Artificial intelligence and robotics for smart manufacturing"],
                          "deadlineDate": ["2027-02-02T17:00:00.000+0000"]}},
            {"metadata": {"identifier": ["HORIZON-CL5-2027-01-SOON"],
                          "title": ["Battery energy storage and smart grid integration with AI"],
                          "deadlineDate": ["2026-11-01T17:00:00.000+0000"]}},  # < 30 days: never drafted
            {"metadata": {"identifier": ["HORIZON-CL5-2027-02-IA"],
                          "title": ["Hydrogen and battery energy storage pilots"],
                          "deadlineDate": ["2027-04-14T17:00:00.000+0000"]}},
        ]
        details = {
            "HORIZON-CL4-2027-01-LS-RIA": {"action_full": "HORIZON-RIA x", "mga": "HORIZON-AG-LS"},
            "HORIZON-CL5-2027-01-SOON": {"action_full": "HORIZON-RIA x", "mga": "HORIZON-AG-LS"},
            "HORIZON-CL5-2027-02-IA": {"action_full": "HORIZON-IA x", "mga": "HORIZON-AG-LS"},
        }
        state = {"seen": {}, "last_run": None}

        def draft_section():
            _, (_, summary, _), _ = track.run(hits, state, now=now, profile=eng,
                                              details_fetcher=lambda i: details[i])
            return summary.split("## Ortak arama ilanı örneği")[1].split("\n## ")[0]

        first = draft_section()
        text = first.split("```text\n")[1].split("\n```")[0]
        self.assertLessEqual(len(text), track.DRAFT_MAX_CHARS)
        self.assertIn("HORIZON-CL4-2027-01-LS-RIA", text)
        self.assertIn("We offer: research & WP lead", text)
        self.assertIn("Türkiye's leading technology park", text)
        self.assertIn("Horizon Europe associated", text)
        for name in ("İTO", "Teknopark İstanbul", "BTM", "Istanbul Chamber"):
            self.assertNotIn(name, text)
        self.assertEqual(first.count("```text"), 1)  # one example per report

        second = draft_section()  # next week: a different call, never the < 30-day one
        self.assertIn("HORIZON-CL5-2027-02-IA", second)
        self.assertIn("We offer: piloting & demonstration", second)
        self.assertNotIn("HORIZON-CL5-2027-01-SOON", first + second)

    def test_partner_search_text_fits_limit_with_long_input(self):
        eng = track.load_profile(track.HERE / "profile_muhendislik.json")
        call = {"identifier": "HORIZON-CL4-2027-05-DIGITAL-EMERGING-52-two-stage-VERY-LONG-IDENTIFIER",
                "programme": "Horizon Europe", "details": {"action": "IA"}}
        m = {"areas": [{"id": a["id"], "name": a["name"]} for a in eng["focus_areas"]]}
        self.assertLessEqual(len(track.partner_search_text(call, m, eng)), track.DRAFT_MAX_CHARS)

    def test_split_sections(self):
        text = ("Expected Outcome: Projects are expected to deliver open AI tools for SMEs. "
                "Scope: Proposals should pilot the tools in three Member States.")
        exp, scope = track.split_sections(text)
        self.assertEqual(exp, "Projects are expected to deliver open AI tools for SMEs.")
        self.assertEqual(scope, "Proposals should pilot the tools in three Member States.")
        self.assertEqual(track.split_sections("No markers here"), ("", ""))

    def test_topics_for_essences_and_essence_in_report(self):
        hits = [{"metadata": {
            "identifier": ["HORIZON-CL4-2027-01-AI"],
            "title": ["Artificial intelligence for supply chain logistics"],
            "descriptionByte": ["<p>Expected Outcome: Resilient AI-driven logistics.</p><p>Scope: Pilot with SMEs.</p>"],
        }}]
        details = {"HORIZON-CL4-2027-01-AI": {"action_full": "HORIZON-RIA x", "mga": "HORIZON-AG-LS"}}
        state = {"seen": {}, "last_run": None}
        track.run(hits, state, details_fetcher=lambda i: details[i])
        topic = state["_topics"]["HORIZON-CL4-2027-01-AI"]
        self.assertEqual(topic["expected_outcome"], "Resilient AI-driven logistics.")
        self.assertEqual(topic["scope"], "Pilot with SMEs.")

        orig = track.ESSENCES_PATH
        track.ESSENCES_PATH = Path(self.tmp.name) / "essences.json"
        try:
            track.ESSENCES_PATH.write_text(
                '{"HORIZON-CL4-2027-01-AI": {"text": "KOBİ lojistiğinde YZ pilotu.", "date": "2026-10-21"}}',
                encoding="utf-8")
            state = {"seen": {}, "last_run": None}
            _, (_, summary, _), _ = track.run(hits, state, details_fetcher=lambda i: details[i])
            self.assertIn("💡 **Özü:** KOBİ lojistiğinde YZ pilotu.", summary)
            self.assertEqual(state["_topics"], {})  # nothing left to write
        finally:
            track.ESSENCES_PATH = orig


    def test_partner_search_offer_uses_matched_keywords(self):
        eng = track.load_profile(track.HERE / "profile_muhendislik.json")
        call = {"identifier": "HORIZON-CL4-2027-05-DIGITAL-EMERGING-03", "programme": "Horizon Europe",
                "details": {"action": "RIA"}}
        m = {"areas": [{"id": "electrical_electronics", "name": "x",
                        "matched": ["photonics", "photonic", "semiconductors", "electronics"]}]}
        text = track.partner_search_text(call, m, eng)
        self.assertIn("research & WP lead on photonics, semiconductors and electronics", text)
        self.assertNotIn("power electronics", text)
        self.assertLessEqual(len(text), track.DRAFT_MAX_CHARS)


    def test_new_layout_and_essence_placeholder(self):
        hits = [{"metadata": {"identifier": ["HORIZON-CL4-2027-01-AI"],
                              "title": ["Artificial intelligence for supply chain logistics"],
                              "deadlineDate": ["2027-02-02T17:00:00.000+0000"]}}]
        details = {"HORIZON-CL4-2027-01-AI": {"action_full": "HORIZON-RIA x", "mga": "HORIZON-AG-LS"}}
        _, (_, summary, _), _ = track.run(hits, {"seen": {}, "last_run": None},
                                          now=datetime(2026, 10, 21, tzinfo=timezone.utc),
                                          details_fetcher=lambda i: details[i])
        row = summary.split("## Lump sum öncelikli")[1].split("\n\n")[1]
        lines = row.split("\n")
        self.assertTrue(lines[0].startswith("- **`HORIZON-CL4-2027-01-AI`** · RIA · Lump Sum · ⏰ 02.02.2027"))
        self.assertIn("[Artificial intelligence for supply chain logistics](", lines[1])  # then the title
        self.assertIn("<!--oz:HORIZON-CL4-2027-01-AI-->", lines[2])                       # then the essence slot
        html_out = track.markdown_to_html("t", summary)
        self.assertNotIn("oz:HORIZON", html_out)

    def test_check_portal_flags_sorry_page(self):
        class Resp:
            status_code, url = 200, "https://sorry.ec.europa.eu/"
        orig = track.requests.get
        track.requests.get = lambda *a, **k: Resp()
        try:
            self.assertIn("erişilemedi", track.check_portal(["https://ec.europa.eu/x"]))
            Resp.url = "https://ec.europa.eu/x"
            self.assertIsNone(track.check_portal(["https://ec.europa.eu/x"]))
        finally:
            track.requests.get = orig


    def test_portal_url_never_links_to_json_data(self):
        data = "https://ec.europa.eu/info/funding-tenders/opportunities/data/topicDetails/X-01.json"
        page = track.TOPIC_URL.format("X-01")
        self.assertEqual(track.portal_url("X-01", data), page)
        self.assertEqual(track.portal_url("X-01", None), page)
        self.assertEqual(track.portal_url("X-01", page), page)

    def test_calls_closing_within_six_months_are_listed(self):
        eng = track.load_profile(track.HERE / "profile_muhendislik.json")
        now = datetime(2026, 11, 4, tzinfo=timezone.utc)
        mk = lambda i, dl: {"metadata": {"identifier": [i], "title": ["Quantum sensors and photonics testbeds"],
                                         "deadlineDate": [dl + "T17:00:00.000+0000"]}}
        hits = [mk("HORIZON-CL4-2027-CLOSE-LATE", "2027-04-20"), mk("HORIZON-CL4-2027-CLOSE-SOON", "2026-12-01"),
                mk("HORIZON-CL4-2027-CLOSE-AFTER", "2027-09-15")]
        state = {"seen": {}, "last_run": None}
        _, (_, summary, _), _ = track.run(hits, state, now=now, profile=eng)
        section = summary.split("## Son başvurusu 6 ay içinde olan eşleşen çağrılar (2)")[1]
        self.assertIn("04.11.2026 – 06.05.2027 arasında", section)
        # Old order: lump sum, best, then deadlines; EIC/EIT and cascade after the deadline list.
        self.assertLess(summary.index("## En uygun açık"), summary.index("## Son başvurusu 6 ay"))
        self.assertIn("_💡 Özü yukarıda._", section)  # essence given once, repeats point up
        self.assertLess(section.index("CLOSE-SOON"), section.index("CLOSE-LATE"))  # by deadline
        self.assertIn("⏰ 01.12.2026", section)
        self.assertNotIn("CLOSE-AFTER", section)  # > 6 months away

    def test_eic_eit_kept_without_title_keywords_and_cascade_relaxed(self):
        hits = [
            {"metadata": {"identifier": ["HORIZON-EIC-2027-PATHFINDEROPEN-01"], "title": ["EIC Pathfinder Open 2027"]}},
            {"metadata": {"identifier": ["HORIZON-EIT-2027-HEI-01"], "title": ["HEI Initiative pilot call"]}},
            {"metadata": {"identifier": ["FSTP-OPENCALL-3"], "title": ["Open Call 3"],
                          "url": ["https://ec.europa.eu/.../competitive-calls-cs/123"],
                          "descriptionByte": ["Funding for SMEs deploying machine learning in manufacturing."]}},
            {"metadata": {"identifier": ["HORIZON-CL2-2027-X"], "title": ["Open call for culture"]}},
            # Erasmus+ codes also contain "-HEI-" (higher-education institutions): not EIT HEI.
            {"metadata": {"identifier": ["ERASMUS-JMO-2027-HEI-TCH-RSCH-CHAIR"], "title": ["ERASMUS-JMO-2027-CHAIR"]}},
        ]
        state = {"seen": {}, "last_run": None}
        _, (_, summary, _), _ = track.run(hits, state)
        self.assertIn("## EIC, EIT ve açık uçlu programlar (2)", summary)
        self.assertIn("`HORIZON-EIC-2027-PATHFINDEROPEN-01`", summary)
        self.assertIn("`HORIZON-EIT-2027-HEI-01`", summary)
        self.assertIn("## Kaskad fonlama (FSTP) çağrıları (1)", summary)
        self.assertNotIn("HORIZON-CL2-2027-X", summary)
        self.assertNotIn("ERASMUS-JMO-2027-HEI-TCH-RSCH-CHAIR", summary)
        self.assertIn("Taranan programlar: Horizon Europe 3 · Kaskad (FSTP) 1", summary)


class EitSourcesTest(unittest.TestCase):
    def test_call_links_marked_new_and_errors_reported(self):
        import eit_sources
        page = ('<a href="/calls/open-call-for-deep-tech-startups-2027">Open Call for Deep Tech Start-ups 2027</a>'
                '<a href="/privacy">Privacy policy and cookie notice</a>'
                '<a href="https://other.org/calls/x">External call for proposals here</a>'
                '<a href="/calls/old-booster-call">EIT Booster call 2026 (closed)</a>')
        with tempfile.TemporaryDirectory() as tmp:
            old_src, old_state = eit_sources.SOURCES_PATH, eit_sources.STATE_PATH
            eit_sources.SOURCES_PATH = Path(tmp) / "s.json"
            eit_sources.STATE_PATH = Path(tmp) / "st.json"
            eit_sources.SOURCES_PATH.write_text(json.dumps({"sources": [
                {"id": "a", "name": "EIT A", "url": "https://eit-a.eu/calls/"},
                {"id": "b", "name": "EIT B", "url": "https://eit-b.eu/"},
                {"id": "c", "name": "EIT C", "urls": ["https://eit-c.eu/calls/", "https://eit-c.eu/"]}]}))
            eit_sources.STATE_PATH.write_text(json.dumps({"a": ["https://eit-a.eu/calls/old-booster-call"]}))
            try:
                def fetch(url):
                    if "eit-a" in url:
                        return 200, url, page
                    if url == "https://eit-c.eu/calls/":  # redirects to an image, like Urban Mobility
                        return 200, "https://eit-c.eu/uploads/calls.png", "PNG"
                    if url == "https://eit-c.eu/":
                        return 200, url, ('<nav><a href="/about-us/team">About us and our team</a></nav>'
                                          '<a href="/news/open-call-for-pilots">Open call for pilots 2027</a>')
                    return 404, url, ""
                results, state = eit_sources.collect(fetch=fetch)
            finally:
                eit_sources.SOURCES_PATH, eit_sources.STATE_PATH = old_src, old_state
        links = results[0]["links"]
        self.assertEqual([l["url"] for l in links], ["https://eit-a.eu/calls/open-call-for-deep-tech-startups-2027",
                                                     "https://eit-a.eu/calls/old-booster-call"])
        self.assertEqual([l["new"] for l in links], [True, False])
        md = eit_sources.section_md(results)
        self.assertIn("🆕 [Open Call for Deep Tech Start-ups 2027]", md)
        self.assertIn("**EIT B** · [sayfa](https://eit-b.eu/) · ⚠️ okunamadı (HTTP 404)", md)
        self.assertEqual(len(state["a"]), 2)
        self.assertEqual([l["url"] for l in results[2]["links"]], ["https://eit-c.eu/news/open-call-for-pilots"])
        self.assertEqual(results[2]["url"], "https://eit-c.eu/")

    def test_menu_links_dropped_unless_under_page_path(self):
        import eit_sources
        page = ('<a href="/global-challenges">Global challenges overview</a>'
                '<a href="/our-activities/opportunities/sme-market-expansion-2027">SME Market Expansion 2027</a>'
                '<a href="/our-activities/opportunities/rfq-madrid">Request for Quotation - Accommodation Madrid</a>')
        links, _ = eit_sources.call_links(page, "https://www.eit.europa.eu/our-activities/opportunities")
        self.assertEqual([u for _, u in links],
                         ["https://www.eit.europa.eu/our-activities/opportunities/sme-market-expansion-2027"])

    def test_numeric_programme_id_never_shown(self):
        self.assertEqual(track.programme_label("111111", "EUROPEAID-123"), "EUROPEAID")
        self.assertEqual(track.programme_label("44773066", "2026-01"), "Diğer")
        self.assertEqual(track.programme_label("x", "SMP-COSME-2026"), "Single Market Programme")


if __name__ == "__main__":
    unittest.main()
