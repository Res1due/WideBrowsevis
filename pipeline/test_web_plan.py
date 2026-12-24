import unittest
from unittest.mock import patch
from web_plan import estimate, review_order
from web_probe import extract, public, inspect_sites


class WebPlanning(unittest.TestCase):
    def setUp(self):
        self.url = "https://data.example/annual"
        self.source = {"url": self.url, "source_id": "lead_001"}
        self.docs = {self.url: dict(status="preview", final_url=self.url, format="html",
                                    observed_rows=5, excerpt="table")}
        self.item = dict(resources=["lead_001"], A={"year": "Year", "place": "Region", "x": "Value"},
                         axes=[dict(field="year", count=10, basis="2015–2024"),
                               dict(field="place", count=12, basis="12 districts")],
                         given_fields=["year"], w_p={"information": 999999})

    def test_conditional_width_deducts_given(self):
        w = estimate(self.item, [self.source], self.docs)
        self.assertEqual((w["planned_rows"], w["given"], w["information"]), (120, 120, 240))
        omitted = estimate(dict(self.item, given_fields=[]), [self.source], self.docs)
        self.assertEqual(omitted["information"], 240)
        self.assertEqual(w["status"], "conditional")
        self.assertEqual(w["resources"][0]["raw_rows"], 5)

    def test_reject_untraceable_documents_and_bad_counts(self):
        bad = dict(self.item, resources=["lead_002"])
        self.assertIsNone(estimate(bad, [self.source], self.docs)["source_breadth"])
        for value in (True, 0, "12", -1):
            self.item["axes"][0]["count"] = value
            w = estimate(self.item, [self.source], self.docs)
            self.assertEqual(w["source_breadth"], 1)
            self.assertIsNone(w["information"])

    def test_formats_and_landing_page_do_not_inflate_breadth(self):
        links = [self.url + ext for ext in [".pdf", ".csv"]]
        self.docs[self.url]["attachments"] = links
        for link in links:
            self.docs[link] = dict(self.docs[self.url], final_url=link)
        self.item["resources"] = ["lead_001.a", "lead_001.b"]
        self.assertEqual(estimate(self.item, [self.source], self.docs)["source_breadth"], 1)
        self.item["resources"].append("lead_001")
        self.assertIsNone(estimate(self.item, [self.source], self.docs)["information"])

    def test_preview_and_unique_fetch(self):
        html = b'<html><script>ignore</script>Historical figures for local districts by year<table><tr><td>Period</td></tr></table><a href="file.csv">file</a></html>'
        preview = extract(html, self.url)
        self.assertNotIn("ignore", preview["excerpt"])
        self.assertEqual(preview["observed_rows"], 1)
        self.assertEqual(preview["links"], ["https://data.example/file.csv"])
        with patch("web_probe.inspect", side_effect=[preview, {"status": "unavailable"}]) as fetch:
            docs = inspect_sites({"x": {"query": [self.source, self.source]}})
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(len(docs), 2)

    def test_private_addresses_and_challenges(self):
        for url in ("http://127.0.0.1/", "file:///sample", "http://[::1]/"):
            with self.assertRaises(ValueError):
                public(url)
        with self.assertRaises(ValueError):
            extract(b'<html>Just a moment...</html>', self.url)

    def test_queue_diversity_without_relabeling(self):
        def spec(c, host):
            return dict(domain="Transport", c_p=c, S=[{"url": "https://"+host+"/table"}], w_p={})
        pool = [spec("trend","a.org"), spec("trend","b.org"), spec("ranking","a.org"),
                spec("ranking","c.org")]
        self.assertEqual(review_order(pool, 2), [pool[0], pool[3]])
        self.assertEqual(len(pool), 4)

    def test_unreadable_lead_can_still_be_planned(self):
        from web_spec import draft_web_specs
        import json
        sites = {"Energy": {"query": [{"url": self.url, "title": "Annual energy statistics"}]}}
        item = dict(self.item, source_id="title_1_001", Ω=dict(scope="2000-2024", grain="year", selection="all"),
                    f="Plot totals", χ="line", c_p="trend", verification_needed=["Check year coverage"])
        with patch("web_spec.inspect_sites", return_value={self.url: {"status": "unavailable"}}), \
                patch("web_spec.chat", return_value=json.dumps([item])):
            result = draft_web_specs(["Energy"], {"web_search": {"preview_documents": True}, "llm": {}}, sites)
        self.assertEqual(result["screened_out"], [])
        spec, = result["specifications"]
        self.assertEqual(spec["source_support"], "discovery_lead_only")
        self.assertIsNone(spec["w_p"]["information"])

    def test_paired_proposal_uses_parent_domains_and_existing_keys(self):
        import json
        from web_spec import paired_specs
        other = "https://other.example/stats"
        self.docs[other] = dict(self.docs[self.url], final_url=other)
        groups = {"Education": {"schools": [{"url": self.url, "title": "Schools"}]},
                  "Energy": {"power": [{"url": other, "title": "Electricity consumption"}]}}
        queries = {"Education": {"en": "schools"}, "Energy": {"en": "power"}}
        item = dict(self.item, source_id="pair_en_001", primary_role="schools", join_keys=["year"],
                    additional_sources=[dict(source_id="pair_en_002", role="electricity")],
                    join_hypothesis="year and region", Ω=dict(scope="2010–2020", grain="year", selection="all"),
                    resources=["pair_en_001","pair_en_002"], f="compare", χ="bar",
                    c_p="comparison", verification_needed=["check coverage"])
        with patch("web_spec.chat", return_value=json.dumps([item])):
            specs, errors = paired_specs(groups, queries, self.docs, {"llm": {}})
        self.assertEqual(errors, [])
        self.assertEqual(specs[0]["domain"], "Education")
        self.assertEqual(specs[0]["w_p"]["source_breadth"], 2)
        item["join_keys"] = ["missing"]
        with patch("web_spec.chat", return_value=json.dumps([item])):
            specs, errors = paired_specs(groups, queries, self.docs, {"llm": {}})
        self.assertFalse(specs)
        self.assertIn("Missing join keys", errors[0]["screen_reason"])
