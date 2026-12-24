import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from candidates import catalog_drafts, estimate_resource_rows, prioritize, scope_key, supplement_catalog
from check_candidate import check
from discover import catalog_hits, discover, generate_topics, mentions_domain, probe, search_web
from domain_coverage import coverage, matrix
from mine import edition, mine, screen
from width import check_widths
from run import main, read_registry
from report import report, summary
from web_spec import _parse, draft_web_specs, import_web_drafts


def source(year, *, status="readable", kind="Number", code=None):
    code = code or str(year)
    return {"id": code, "domains": ["Energy"], "portal": "city.gov", "title": f"{year} Energy",
            "probe": {"status": status}, "data_url": f"https://city.gov/{code}",
            "dimensions": {"site_id": {"type": "Text", "label": "Site ID"}},
            "columns": {"site_score": {"type": "Number", "label": "Score"},
                        "cost": {"type": kind, "label": "Annual cost"}}}


def registry(*sources):
    return {"domains": {"Energy": {"preferred_measures": ["site_score", "cost"]}}, "sources": sources}


def specs(r):
    return mine(r, {"first_year": 2014, "last_year": 2024, "records_per_edition": 2})


def web_draft(sid="lead_001", **overrides):
    return {"source_id": sid, "Ω": {"scope": "2020–2023 annual energy records",
            "grain": "one year per row", "selection": "all four years"},
            "A": {"year": "reporting year", "kwh": "reported energy use; unit to verify"},
            "f": "Compare annual energy use", "χ": "line", "c_p": "trend",
            "verification_needed": ["Verify period coverage and units"], **overrides}


class PipelineTest(unittest.TestCase):
    def test_direct_registry_without_catalog(self):
        query = "港口货物吞吐量 月报"
        settings = {"catalog": {"enabled": False}, "web_search": {
            "enabled": True, "languages": ["zh"],
            "url": "https://example.org", "api_key_env": "TEST_SEARCH", "results_per_topic": 5}}
        settings.update(llm={"model": "test"}, mining={"last_year": 2025})
        results = [{"title": "港口月报", "url": "https://www.mot.gov.cn/shuju/"},
                   {"title": "另一月", "url": "https://mot.gov.cn/other"}]
        with patch.dict("os.environ", TEST_SEARCH="test"), patch("discover.catalog_hits") as catalog, \
                patch("discover.chat", return_value=json.dumps({"Transportation": {"zh": query}})), \
                patch("discover.request_json", return_value={"results": results}) as request:
            registry, metadata = discover(["Transportation"], settings)
        catalog.assert_not_called()
        self.assertEqual(request.call_args.kwargs["payload"]["query"], query)
        self.assertEqual(registry["websites"]["Transportation"][query], results[:1])
        self.assertEqual(metadata["sources"], [])

        self.assertEqual(registry["web_queries"], {"Transportation": {"zh": query}})

    def test_plan_is_bounded_by_requested_domains_and_languages(self):
        plan = {"Art": {"zh": "  参观   年报 ", "en": "Museum surveys", "fr": "extra"}, "Other": {}}
        with patch("discover.chat", return_value=json.dumps(plan)) as model:
            result = generate_topics(["Art"], ["en", "zh"], {}, 2025)
        model.assert_called_once()
        self.assertEqual(result, {"Art": {"en": "Museum surveys", "zh": "参观 年报"}})

    def test_bad_plan_cannot_initiate_direct_search(self):
        for plan in [{}, [], {"Art": {"zh": "展览", "en": "展览"}},
                     {"Art": {"zh": "展览", "en": "https://example.org"}}]:
            with self.subTest(plan=plan), patch("discover.chat", return_value=json.dumps(plan)):
                with self.assertRaises(ValueError):
                    generate_topics(["Art"], ["zh", "en"], {}, 2025)

    def test_model_failure_preserves_catalog_but_fails_web_only(self):
        settings = {"web_search": {"enabled": True, "languages": ["zh"]}, "llm": {},
                    "catalog": {"subtopics_per_domain": 1}, "mining": {"last_year": 2025}}
        with patch("discover.chat", side_effect=ValueError("bad plan")), \
                patch("discover.catalog_hits", return_value=[]), patch("discover.search_web", return_value=[]):
            index, _ = discover(["Art"], settings)
            self.assertEqual(index["web_errors"][0]["stage"], "topic_generation")
            settings["catalog"]["enabled"] = False
            with self.assertRaisesRegex(ValueError, "bad plan"):
                discover(["Art"], settings)

    def test_registry_only_stops_before_mining(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "config").mkdir()
            (root / "config/settings.json").write_text("{}")
            (root / "config/domains.json").write_text('["Energy"]')
            with (patch("run.ROOT", root),
                  patch("run.discover", return_value=({"websites": {}}, {"sources": []})),
                  patch("run.collect_drafts") as mine_drafts):
                main(["run", "--registry-only"])
            mine_drafts.assert_not_called()
            result = root / "result"
            self.assertEqual({p.name for p in result.iterdir()}, {"metadata", "registry"})
            index = next((result / "registry").glob("*.json"))
            self.assertEqual(read_registry(index)["sources"], [])

    def test_run_expansion_modes(self):
        for argv in ([], ["run"], ["run", "--specs-only"]):
            with self.subTest(argv=argv), TemporaryDirectory() as folder:
                root = Path(folder)
                (root / "config").mkdir()
                settings = {"mining": {"first_year": 2000, "last_year": 2024, "records_per_edition": 5},
                            "catalog": {"enabled": True},
                            "llm": {"model": "offline-test"}}
                (root / "config/settings.json").write_text(json.dumps(settings))
                (root / "config/domains.json").write_text('["Energy"]')
                index = {"websites": {"Energy": {}}}
                metadata = {"domains": {"Energy": {}}, "sources": []}
                with (patch("run.ROOT", root),
                      patch("run.discover", return_value=(index, metadata)),
                      patch("run.supplement_catalog", return_value=[]) as supplement,
                      patch("run.draft_web_specs", return_value={}) as web,
                      patch("run.estimate_resource_rows") as estimate,
                      patch("run.save_expansion") as expand):
                    main(argv)
                supplement.assert_called_once()
                web.assert_called_once()
                estimate.assert_called_once()
                stored = json.loads(next((root / "result/specs").glob("*.json")).read_text())
                if "--specs-only" in argv:
                    expand.assert_not_called()
                    self.assertTrue(list((root / "result/specs").glob("*.md")))
                else:
                    expand.assert_called_once()
                    self.assertEqual(expand.call_args.args[0], stored)

    def test_domain_matches_words_not_substrings(self):
        self.assertFalse(mentions_domain("Agriculture and spare parts", "Arts & Culture"))
        self.assertFalse(mentions_domain("Healthcare payments", "Health & Medicine"))
        self.assertTrue(mentions_domain("Modern ART-gallery", "Arts & Culture"))
        self.assertTrue(mentions_domain("renewable_resource_use", "Energy & Resources"))
        # An actual word match is still only a lead for semantic review.
        self.assertTrue(mentions_domain("Food safety culture", "Arts & Culture"))

    def test_web_topic_must_match_a_whole_word(self):
        results = [{"title": "Energy research", "url": "https://example.org/parts"},
                   {"title": "Energy and arts", "url": "https://example.org/arts"}]
        config = {"api_key_env": "SEARCH_KEY", "url": "https://example.org/", "results_per_topic": 2}
        with patch.dict("os.environ", SEARCH_KEY="offline"), patch("discover.request_json", return_value={"results": results}):
            self.assertEqual(search_web("Energy", "arts", config), [(results[1]["url"], results[1]["title"])])

    def test_domain_coverage_counts_once_and_rejects_bad_labels(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "case_001"
            (folder / "gold").mkdir(parents=True)
            public = folder / "case.json"
            public.write_text(json.dumps({"id": folder.name}))
            policy = folder / "gold/policy.json"
            domains = ["Education", "Sports"]
            def write(primary, secondary):
                policy.write_text(json.dumps({"domain": {"primary": primary, "secondary": secondary},
                                              "category": {"primary": "trend", "secondary": ["ranking"]}}))
            write("Education", ["Sports"])
            counts = coverage(root, domains)
            self.assertEqual(counts, {"Education": {"trend": 1}, "Sports": {}})
            self.assertTrue(list(matrix(counts))[-1].endswith("| 1 |"))
            for primary, secondary in [("Unknown", []), ("Education", ["Unknown"]), ("Education", ["Education"]),
                                       ("Education", ["Sports", "Sports"]), ("Education", "Sports")]:
                write(primary, secondary)
                with self.assertRaisesRegex(ValueError, "case_001"):
                    coverage(root, domains)
            write("Education", [])
            public.write_text(json.dumps({"id": folder.name, "domain": "Education"}))
            with self.assertRaisesRegex(ValueError, "gold/policy"):
                coverage(root, domains)

    def test_web_only_domain_still_gets_a_short_registry(self):
        with patch("discover.catalog_hits", return_value=[]), patch("discover.search_web", return_value=[
                ("https://www.organisation.org/awards", "Awards archive"),
                ("https://organisation.org/awards/latest", "Latest"),
                ("https://wiki.example.org/pages/diffpagesbyversion.action", "History")]):
            index, metadata = discover(["Film"], {"catalog": {"subtopics_per_domain": 3},
                "mining": {"last_year": 2024}, "web_search": {"enabled": True}})
        self.assertEqual(index["websites"]["Film"]["Film"],
                         [{"url": "https://www.organisation.org/awards", "title": "Awards archive"}])
        self.assertEqual(metadata["sources"], [])

    def test_domain_discovers_topic_and_lists_sites(self):
        with self.assertRaises(ValueError):
            discover({"Energy": ["meters"]}, {})
        def hit(year, code):
            return {"metadata": {"domain": "portal.gov"}, "classification": {"domain_tags": ["heat pumps"]},
                    "permalink": f"https://portal.gov/d/{code}", "resource": {"name": f"Heat Pumps {year}",
                    "id": code, "description": "Energy use in public buildings",
                    "columns_field_name": ["cost", "site_score"], "columns_name": ["Cost", "Score"],
                    "columns_datatype": ["Number", "Number"]}}
        unrelated = hit(2021, "abcd-xxxx")
        unrelated["resource"].update(name="Heat Pumps Directory 2021", description="Product price list")
        datasets = [hit(2022, "abcd-abcd"), hit(2023, "abcd-efgh"), unrelated]
        with patch("discover.catalog_hits", return_value=datasets) as catalog, patch(
                "discover.search_web", return_value=[("https://portal.gov/duplicate", "Duplicate"),
                                                     ("https://stats.gov/heat", "Heat statistics")]) as web, patch(
                "discover.probe", return_value={"status": "readable"}):
            index, data = discover(["Energy"], {"web_search": {"enabled": True}, "catalog": {"subtopics_per_domain": 3},
                                                "mining": {"last_year": 2023}})
        self.assertIn("Energy heat pumps", [call.args[0] for call in catalog.call_args_list])
        self.assertEqual(web.call_args.args[:2], ("Energy", "heat pumps"))
        sites = index["websites"]["Energy"]["heat pumps"]
        self.assertEqual([s["url"] for s in sites], ["https://portal.gov/d/abcd-abcd", "https://stats.gov/heat"])
        self.assertTrue(all(set(s) == {"url", "title"} for s in sites))
        self.assertEqual(len(data["sources"]), 2)
        self.assertTrue(specs(data)["specifications"])

    def test_offline_companion_and_old_registry(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "registry" / "trial.json"
            path.parent.mkdir()
            path.write_text(json.dumps({"run_id": "trial", "websites": {}}))
            with self.assertRaisesRegex(ValueError, "Missing"):
                read_registry(path)
            data = {"run_id": "trial", "sources": [], "domains": {}}
            (root / "metadata").mkdir()
            (root / "metadata" / path.name).write_text(json.dumps(data))
            self.assertEqual(read_registry(path), data)
            path.write_text(json.dumps(data))
            self.assertEqual(read_registry(path), data)

    def test_scope_and_width(self):
        r = registry(source(2021), source(2022), source(2023))
        result = specs(r)["specifications"]
        self.assertEqual({s["c_p"] for s in result}, {"distribution", "trend", "correlation", "ranking"})
        self.assertIsNone(result[0]["w_p"]["information"])
        self.assertEqual(result[0]["w_p"]["source_breadth"], 3)
        self.assertEqual(result, specs(r)["specifications"])

    def test_width_screening(self):
        all_specs = specs(registry(source(2021), source(2022), source(2023)))["specifications"]
        with patch("width.request_json", return_value=[{"rows": "3", "entities": "3"}]):
            check_widths(all_specs)
        kept, rejected = screen(all_specs, {"min_information": 10**9, "min_source_breadth": 1})
        self.assertEqual((kept, len(rejected)), ([], len(all_specs)))
        kept, rejected = screen(all_specs, {"min_information": 1, "min_source_breadth": 1})
        self.assertEqual((len(kept), rejected), (len(all_specs), []))

    def test_dimension_and_single_measure_analyses(self):
        first, second = source(2021), source(2022)
        for s in (first, second):
            s["dimensions"] = {"sector": {"type": "Text", "label": "Sector"}}
        cats = {s["c_p"] for s in specs(registry(first, second))["specifications"]}
        self.assertLessEqual({"distribution", "correlation", "ranking", "composition", "comparison"}, cats)

    def test_fields_failures_and_duplicate_editions_break_spans(self):
        nonnumeric = source(2018, kind="Text")
        nonnumeric["columns"]["site_score"]["type"] = "Text"
        r = registry(source(2015), source(2016), source(2017, status="unavailable"),
                     nonnumeric, source(2019), source(2020), source(2020, code="other"),
                     source(2021), source(2022))
        result = specs(r)
        self.assertEqual({tuple(s["Ω"]["years"]) for s in result["specifications"]},
                         {(2015, 2016), (2021, 2022)})
        notes = {e["year"]: e["status"] for e in result["series_screening"][0]["editions"]}
        self.assertEqual(notes[2017], "unavailable_edition")
        self.assertEqual(notes[2018], "insufficient_numeric_measures")
        self.assertEqual(notes[2020], "ambiguous_edition")

    def test_multi_year_titles_not_assigned_one_edition(self):
        for title in ("Report 2019–2020", "Report 2019-20", "Report since 2010", "2010–Present",
                      "Trips (2024-)", "Services FY 2021 - Current"):
            self.assertIsNone(edition(title))

    def test_new_portal_is_discovered_and_validated(self):
        def hit(host, provenance, link_host):
            return {"metadata": {"domain": host}, "permalink": f"https://{link_host}/d/abcd-abcd", "resource": {
                "id": "abcd-abcd", "provenance": provenance, "type": "dataset", "name": "Annual costs",
                "columns_field_name": ["cost"], "columns_datatype": ["Number"], "columns_name": ["Cost"]}}
        hits = [hit("city.gov", "official", "city.gov"), hit("city.gov", "community", "city.gov"),
                hit("unrelated.gov", "official", "city.gov")]
        with patch("discover.request_json", return_value={"results": hits}):
            self.assertEqual(catalog_hits("energy", {"url": "https://catalog.test", "results_per_query": 10}), hits[:1])

    def test_empty_endpoint_and_sparse_candidate(self):
        r = registry(source(2021), source(2022))
        with patch("discover.request_json", return_value=[]):
            self.assertEqual(probe(r["sources"][0])["status"], "empty")
        with patch("width.request_json", return_value=[{"rows": "4", "entities": "3"}]):
            self.assertFalse(check(specs(r)["specifications"][0], r)["passed"])

    def test_single_measure_check(self):
        r = registry(source(2021), source(2022))
        ranking = next(s for s in specs(r)["specifications"]
                       if s["c_p"] == "ranking" and s["Ω"]["order_by"] == ["site_score"])
        with patch("width.request_json", return_value=[{"rows": "1", "entities": "1"}]):
            self.assertTrue(check(ranking, r)["passed"])

    def test_web_route_drafts_specs(self):
        with patch("web_spec.search_web", return_value=[("https://data.gov/energy", "Energy use")]), \
             patch("web_spec.chat", return_value=json.dumps([web_draft()])):
            result = draft_web_specs(["Energy"], {"web_search": {}, "llm": {}})
        spec = result["specifications"][0]
        self.assertEqual(spec["route"], "web")
        self.assertEqual(spec["c_p"], "trend")
        self.assertEqual(spec["S"][0]["url"], "https://data.gov/energy")
        self.assertIsNone(spec["w_p"]["information"])
        self.assertEqual(spec["screen_status"], "needs_review")
        self.assertNotIn("query", spec)

    def test_single_numeric_measure_is_useful(self):
        r = registry(source(2021, kind="Text"), source(2022, kind="Text"))
        result = specs(r)
        self.assertEqual({s["c_p"] for s in result["specifications"]}, {"ranking", "distribution"})
        self.assertEqual(result["series_screening"][0]["editions"][0]["status"], "usable_metadata")

    def test_changed_field_meaning_breaks_only_affected_analyses(self):
        data = [source(year) for year in range(2019, 2023)]
        for s in data[2:]:
            s["columns"]["cost"]["label"] = "Cost per square metre"
        result = specs(registry(*data))["specifications"]
        cost_scopes = {tuple(s["Ω"]["years"]) for s in result if "cost" in s["A"]}
        self.assertEqual(cost_scopes, {(2019, 2020), (2021, 2022)})
        self.assertTrue(any(len(s["Ω"]["years"]) == 4 for s in result if "cost" not in s["A"]))

    def test_scores_are_not_summed_for_composition(self):
        data = [source(2021), source(2022)]
        for s in data:
            s["dimensions"] = {"sector": {"type": "Text", "label": "Sector"}}
        result = specs(registry(*data))["specifications"]
        compositions = [s for s in result if s["c_p"] == "composition"]
        self.assertTrue(compositions)
        self.assertTrue(all("site_score" not in s["A"] for s in compositions))
        self.assertTrue(all(s["verification_needed"] for s in compositions))

    def test_invalid_settings_fail_clearly(self):
        for minimum in (True, "3", 1):
            with self.subTest(minimum=minimum), self.assertRaises(ValueError):
                mine(registry(), {"first_year": 2020, "last_year": 2024,
                                  "records_per_edition": 2, "min_editions": minimum})
        with self.assertRaises(ValueError):
            screen([], {"min_information": -1, "min_source_breadth": 1})

    def test_source_exclusions_and_short_series_have_reasons(self):
        undated, outside, usable = source(2020), source(2010), source(2022)
        undated["title"] = "Energy totals"
        result = specs(registry(undated, outside, usable))
        self.assertEqual({s["reason"] for s in result["source_screening"]},
                         {"outside_year_range", "no_single_edition_year"})
        self.assertIn("至少 2 年", result["series_screening"][0]["screen_reason"])
        result["screened_out"] = []
        rendered = report({"run_id": "trial", "summary": summary(result), **result})
        self.assertIn("outside_year_range", rendered)
        self.assertIn("未生成原因", rendered)

    def test_web_sources_are_bound_by_id_and_protected(self):
        sites = {"Energy": {"Energy": [{"url": "https://first.gov/data", "title": "First"},
                                         {"url": "https://second.gov/data", "title": "Second"}]}}
        response = [web_draft("lead_002", domain="Fake", route="fake", review_status="approved",
                              S=[{"url": "https://fake.gov"}], w_p={"information": 999999}),
                    web_draft("lead_001")]
        with patch("web_spec.chat", return_value=json.dumps(response)), patch("web_spec.search_web") as search:
            result = draft_web_specs(["Energy"], {"llm": {}}, sites)
        search.assert_not_called()
        first = result["specifications"][0]
        self.assertEqual(first["S"][0]["url"], "https://second.gov/data")
        self.assertEqual((first["domain"], first["route"], first["review_status"]), ("Energy", "web", "pending"))
        self.assertIsNone(first["w_p"]["information"])
        self.assertEqual(result["screened_out"], [])

    def test_web_can_record_a_complementary_lead_and_join_hypothesis(self):
        sites = {"Energy": {"Energy": [{"url": "https://a.gov/list", "title": "Entity list"},
                                         {"url": "https://b.gov/stats", "title": "Energy statistics"}]}}
        proposal = web_draft(additional_sources=[{"source_id": "lead_002", "role": "指标"}],
                             join_hypothesis="核对机构 ID")
        with patch("web_spec.chat", return_value=json.dumps([proposal])):
            result = draft_web_specs(["Energy"], {"llm": {}}, sites)
        self.assertEqual(result["screened_out"], [])
        draft = result["specifications"][0]
        self.assertEqual([s["url"] for s in draft["S"]], ["https://a.gov/list", "https://b.gov/stats"])
        self.assertEqual(draft["Ω"]["join_hypothesis"], "核对机构 ID")
        self.assertIsNone(draft["w_p"]["source_breadth"])

    def test_web_bad_missing_and_duplicate_responses_are_recorded(self):
        sites = {"Energy": {"Energy": [{"url": "https://first.gov/data", "title": "First"},
                                         {"url": "https://second.gov/data", "title": "Second"}]}}
        for response, reason in (
                ([web_draft(), web_draft()], "Duplicate source_id"),
                ([web_draft("not_supplied")], "unknown source_id"),
                ([web_draft(A={})], "A requires"),
                ([web_draft(Ω={})], "Ω requires"),
                ([web_draft(c_p="unknown")], "six analytical"),
                ([web_draft(verification_needed=[])], "unresolved source"),
                ([None, []], "unknown source_id")):
            with self.subTest(reason=reason), patch("web_spec.chat", return_value=json.dumps(response)):
                result = draft_web_specs(["Energy"], {"llm": {}}, sites)
            self.assertFalse(result["specifications"])
            reasons = "; ".join(s["screen_reason"] for s in result["screened_out"])
            self.assertIn(reason, reasons)
            self.assertIn("No proposal", reasons)

    def test_web_parse_errors_preserve_source_omissions(self):
        sites = {"Energy": {"Energy": [{"url": "https://first.gov/data", "title": "First"}]}}
        for response in ("not json", "{}", "42", None):
            with self.subTest(response=response), patch("web_spec.chat", return_value=response):
                result = draft_web_specs(["Energy"], {"llm": {}}, sites)
            self.assertEqual(len(result["screened_out"]), 2)
            self.assertFalse(result["specifications"])
        self.assertEqual(_parse("```json\n[]\n```"), [])

    def test_report_shows_unknown_width_and_rejection_reasons(self):
        sites = {"Energy": {"Energy": [{"url": "https://data.gov/energy", "title": "Energy | <script>"}]}}
        with patch("web_spec.chat", return_value=json.dumps([web_draft(f="Compare ``` records")])):
            result = draft_web_specs(["Energy"], {"llm": {}}, sites)
        rendered = report({"run_id": "trial", "summary": summary(result), **result})
        self.assertIn("width：待核实", rendered)
        self.assertIn("````json", rendered)
        self.assertNotIn("<script>", rendered)
        self.assertIn("Energy &#124; &lt;script&gt;", rendered)

    def test_offline_cli_writes_json_and_readable_report(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config").mkdir()
            settings = {"mining": {"first_year": 2020, "last_year": 2024, "records_per_edition": 2},
                        "screening": {"min_information": 1, "min_source_breadth": 1}}
            (root / "config/settings.json").write_text(json.dumps(settings))
            path = root / "registry.json"
            path.write_text(json.dumps({"run_id": "trial", **registry(source(2021), source(2022))}))
            with patch("run.ROOT", root):
                main(["specs", str(path)])
            output = next((root / "result/specs").glob("*.json"))
            bundle = json.loads(output.read_text())
            self.assertGreater(bundle["summary"]["candidates"], 0)
            self.assertTrue(output.with_suffix(".md").is_file())
            settings["screening"]["min_source_breadth"] = 10**9
            (root / "config/settings.json").write_text(json.dumps(settings))
            with patch("run.ROOT", root), patch("width.request_json", return_value=[
                    {"rows": "3", "entities": "3"}]), self.assertRaisesRegex(ValueError, "No specification"):
                main(["specs", str(path), "--check-width"])
            bundles = [json.loads(p.read_text()) for p in (root / "result/specs").glob("*.json")]
            rejected = next(b for b in bundles if not b["specifications"])
            self.assertTrue(rejected["screened_out"])

    def test_width_probe_uses_scope_and_checks_evidence_once(self):
        r = registry(source(2021), source(2022), source(2023))
        variants = [s for s in specs(r)["specifications"] if s["Ω"]["measures"] == ["cost"]]
        with patch("width.request_json", side_effect=lambda url: [
                {"rows": "1", "entities": "1"} if "2021?" in url else {"rows": "5", "entities": "5"}]) as api:
            check_widths(variants)
        self.assertEqual(api.call_count, 3)
        for spec in variants:
            w = spec["w_p"]
            rows = 5 if spec["c_p"] == "ranking" else 11
            self.assertEqual(w["planned_rows"], rows)
            self.assertEqual(w["information"], rows * 2)
            self.assertEqual(w["given"], rows)
            self.assertEqual(spec["Ω"]["row_key"], ["edition_year", "site_id"])
            self.assertNotIn("rank", spec["A"])
            self.assertTrue(all(e["checked_at"] for e in w["editions"]))
        kept, _ = screen(variants, {"min_information": 1, "min_source_breadth": 1})
        groups = summary({"specifications": kept})["source_groups"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]["alternatives"]), 2)

    def test_partial_evidence_cannot_pass_width_screen(self):
        all_specs = specs(registry(source(2021), source(2022)))["specifications"]
        def response(url):
            if "2021?" in url:
                raise OSError("unavailable")
            return [{"rows": "3", "entities": "3"}]
        with patch("width.request_json", side_effect=response):
            check_widths(all_specs)
        kept, rejected = screen(all_specs, {"min_information": 1, "min_source_breadth": 1})
        self.assertFalse(rejected)
        self.assertTrue(all(s["screen_status"] == "needs_review" and s["w_p"]["information"] is None for s in kept))
        self.assertTrue(all(s["w_p"]["editions"][0]["error"] == "unavailable" for s in kept))

    def test_missing_business_key_is_deferred(self):
        a, b = source(2021), source(2022)
        del a["dimensions"]
        proposed = specs(registry(a, b))["specifications"]
        with patch("width.request_json") as request:
            check_widths(proposed)
        request.assert_not_called()
        self.assertTrue(all(s["Ω"]["row_key"] == [] and s["w_p"]["note"] for s in proposed))

    def test_register_composition_counts_records_within_each_edition(self):
        entries = [source(2021), source(2022)]
        for e in entries:
            e["columns"] = {}
            e["dimensions"]["entity_type"] = {"type": "Text", "label": "Entity type"}
        variants = specs(registry(*entries))["specifications"]
        self.assertEqual(len(variants), 1)
        spec = variants[0]
        self.assertEqual((spec["c_p"], spec["Ω"]["measures"]), ("composition", []))
        self.assertEqual(set(spec["A"]), {"edition_year", "site_id", "entity_type"})
        with patch("width.request_json", return_value=[
                {"rows": "30", "entities": "30", "populated": "27", "groups": "3"}]):
            check_widths(variants)
        self.assertEqual(spec["w_p"]["information"], 120)
        with patch("width.request_json", return_value=[
                {"rows": "30", "entities": "30", "populated": "30", "groups": "1"}]):
            check_widths(variants)
        self.assertEqual(spec["w_p"]["status"], "scope_conflict")

    def test_historical_web_drafts_keep_lineage_and_unknown_width(self):
        historical = {"id": "spec_008", "domain": "Energy", "source": {"url": "https://site.gov", "title": "Report"},
                      "query": "Historical scope", "fields": [{"name": "val", "definition": "volume"}],
                      "analysis": "Compare values", "chart": "bar", "category": "comparison"}
        bundle = import_web_drafts({"run_id": "trial", "specifications": [historical]})
        spec = bundle["specifications"][0]
        self.assertEqual((bundle["imported_run_id"], spec["id"]), ("trial", "spec_008"))
        self.assertEqual(spec["source_support"], "legacy_link_unchecked")
        self.assertIsNone(spec["Ω"]["grain"])
        self.assertIsNone(spec["w_p"]["source_breadth"])
        self.assertEqual(summary(bundle)["source_groups"], [])

    def test_rechecking_invalidates_stale_success(self):
        item = specs(registry(source(2021), source(2022)))["specifications"][0]
        with patch("width.request_json", return_value=[{"entities": "2", "rows": "2"}]):
            check_widths([item])
        legacy = {"Ω": {"top_k": 2, "order_by": ["cost"]}, "S": item["S"]}
        with patch("check_candidate.request_json", return_value=[{"cost": 2}, {"cost": 1}]):
            self.assertTrue(check(legacy, registry(source(2021), source(2022)))["passed"])
        with patch("width.request_json", return_value=[{"entities": "2", "rows": "3"}]):
            check_widths([item])
        self.assertEqual(len(item["w_p"]["editions"]), 2)
        self.assertIsNone(item["w_p"]["information"])
        kept, rejected = screen([item], {"min_information": 0, "min_source_breadth": 0})
        self.assertFalse(kept)
        self.assertIn("不同实体", rejected[0]["screen_reason"])

    def test_catalog_outage_is_reported_even_if_web_leads_exist(self):
        with patch("discover.catalog_hits", side_effect=OSError("timeout")), patch(
                "discover.search_web", return_value=[("https://site.gov/art", "Museum archive")]):
            index, data = discover(["Art"], {"catalog": {"subtopics_per_domain": 2},
                                  "mining": {"last_year": 2024}, "web_search": {"enabled": True}})
        self.assertEqual(index["catalog_errors"], data["catalog_errors"])
        self.assertEqual(index["catalog_errors"][0]["term"], "Art")
        self.assertTrue(index["websites"]["Art"]["Art"])

    def test_drafts_allow_undated_categorical_resources_and_prefer_unique_scopes(self):
        a, b = source(2021), source(2022)
        a.update(title="Public artworks inventory", columns={}, dimensions={
            "artwork_type": {"type": "Text", "label": "Art form"}})
        b["dimensions"]["borough"] = {"type": "Text", "label": "Borough"}
        cfg = {"first_year": 2014, "last_year": 2024, "records_per_edition": 2, "min_editions": 3}
        candidates = catalog_drafts(registry(a, b), ["Energy"], cfg)
        primary = prioritize(candidates, ["Energy"], 2)
        self.assertEqual([s["S"][0]["source_id"] for s in primary], [a["id"], b["id"]])
        self.assertEqual(primary[0]["A"], {"artwork_type": "Art form"})
        self.assertIsNone(primary[0]["w_p"]["information"])
        self.assertTrue(all(s["screen_status"] == "needs_review" for s in primary))
        variants = prioritize(candidates, ["Energy"], 4)
        self.assertEqual(len({scope_key(s) for s in variants}), 3)

    def test_estimate_counts_a_resource_once_for_full_scope_and_ranking(self):
        config = {"first_year": 2014, "last_year": 2024, "records_per_edition": 2}
        drafts = catalog_drafts(registry(source(2021)), ["Energy"], config)
        with patch("candidates.request_json", return_value=[{"rows": "11"}]) as request:
            estimate_resource_rows(drafts)
        request.assert_called_once()
        counts = {s["c_p"]: s["w_p"]["information"] for s in drafts}
        self.assertEqual(counts, {"distribution": 22, "ranking": 4})
        self.assertTrue(all(s["review_status"] == "pending" for s in drafts))

    def test_catalog_supplement_records_deduplicated_relevant_resources(self):
        def hit(title, code):
            return {"resource": {"name": title, "id": code}, "metadata": {"domain": "city.gov"}}
        data = {"sources": [], "domains": {"Arts": {}}}
        relevant = hit("Public Art Inventory", "abcd-1234")
        irrelevant = hit("English Language Arts Test Results", "efgh-5678")
        with patch("candidates.catalog_hits", return_value=[irrelevant, relevant, relevant]):
            entries = supplement_catalog(data, "Arts", ["public art inventory"], {})
        self.assertEqual(entries[0]["new_resources"], ["city.gov/abcd-1234"])
        self.assertEqual(len(data["sources"]), 1)
        self.assertEqual(data["sources"][0]["probe"]["status"], "unchecked")

    def test_web_cli_reuses_saved_registry_without_search(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config").mkdir()
            (root / "config/settings.json").write_text(json.dumps({"llm": {"model": "mock-model"}}))
            path = root / "registry.json"
            path.write_text(json.dumps({"run_id": "trial", "websites": {"Energy": {"Energy": [
                {"url": "https://data.gov/energy", "title": "Energy"}]}}}))
            with patch("run.ROOT", root), patch("web_spec.chat", return_value=json.dumps([web_draft()])), \
                    patch("web_spec.search_web") as search:
                main(["webspecs", "--registry", str(path)])
            search.assert_not_called()
            output = next((root / "result/web_specs").glob("*.json"))
            bundle = json.loads(output.read_text())
            self.assertEqual(bundle["registry_run_id"], "trial")
            self.assertEqual(bundle["summary"]["by_status"], {"needs_review": 1})
            self.assertTrue(output.with_suffix(".md").is_file())


if __name__ == "__main__":
    unittest.main()
