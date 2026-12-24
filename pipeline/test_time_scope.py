import json
import re
import unittest
from unittest.mock import patch

from candidates import estimate_resource_rows, resource_drafts
from discover import generate_topics
from expand import validate
from time_scope import review
from web_spec import draft_web_specs, import_web_drafts


class TimeScopeRules(unittest.TestCase):
    def test_accepts_eligible_historical_scopes(self):
        for text in ("2010—2024年度观测数据", "2025年发布的2024年统计报告",
                     "2024–25学年报告中的2024年秋季招生数据",
                     "动态数据库存在2025年记录，但已限定至2024年",
                     "数据库全表覆盖至2026年，候选仅选至2024年",
                     "使用2026年更新的历史档案，根据明确的历史字段还原2024年范围",
                     "仅保留 releasedate 与 rowupdate 均不晚于2024年12月31日的参数记录"):
            with self.subTest(text=text):
                self.assertEqual(review(text, 2024)["status"], "pass")

    def test_rejects_target_data_after_cutoff(self):
        for text in ("2010—2025年度任务", "2024–25完整学年的统计结果",
                     "2025年世界银行经济体名单决定2010–2024年的研究对象",
                     "2025年认证改变2024年样本的纳入", "不晚于2025-12-31"):
            with self.subTest(text=text):
                self.assertEqual(review(text, 2024)["status"], "exceed")

    def test_unresolved_dynamic_coverage_stays_pending(self):
        self.assertEqual(review("动态数据库无法确定记录时间", 2024)["status"], "pending")

    def test_discovery_prompt_uses_configured_cutoff(self):
        plan = {"Energy": {"en": "energy statistics archive"}}
        with patch("discover.chat", return_value=json.dumps(plan)) as model:
            generate_topics(["Energy"], ["en"], {}, 2024)
        prompt = model.call_args.args[0][0]["content"]
        self.assertIn("December 31, 2024", prompt)
        self.assertIn("Later publications", prompt)


class TimeScopePipeline(unittest.TestCase):
    def draft(self, scope, **overrides):
        return {"source_id": "lead_001",
                "Ω": {"scope": scope, "grain": "one year per row", "selection": "all eligible records"},
                "A": {"year": "reporting year", "kwh": "reported energy use"},
                "f": "Compare annual energy use", "χ": "line", "c_p": "trend",
                "verification_needed": ["Verify units"], **overrides}

    def test_web_drafts_reject_exceed_and_flag_pending(self):
        sites = {"Energy": {"Energy": [{"url": "https://data.gov/energy", "title": "Energy use"}]}}
        settings = {"llm": {}, "mining": {"last_year": 2024}}
        with patch("web_spec.chat", return_value=json.dumps([self.draft("2020–2025 records")])):
            result = draft_web_specs(["Energy"], settings, sites)
        self.assertFalse(result["specifications"])
        self.assertIn("temporal scope exceeds cutoff",
                      "; ".join(item["screen_reason"] for item in result["screened_out"]))
        with patch("web_spec.chat", return_value=json.dumps(
                [self.draft("Continuously updated museum records")])):
            result = draft_web_specs(["Energy"], settings, sites)
        spec = result["specifications"][0]
        self.assertTrue(any("时间范围待核验" in note for note in spec["verification_needed"]))

    def test_expand_rejects_and_keeps_pending_candidates(self):
        inputs = {"spec_001": {"id": "spec_001", "domain": "Energy",
                               "S": [{"url": "https://data.gov/energy"}]}}
        source = [{"url": "https://data.gov/energy", "role": "records"}]
        base = {"spec_ids": ["spec_001"], "scope": {"grain": "one year", "entities": "all sites",
                "period": "2010–2025", "selection": "all records"},
                "attributes": {"year": "Year", "kwh": "Energy"},
                "query": "Compare energy by year.", "category": "comparison",
                "sources": source, "verification_needed": ["Verify key"],
                "width_estimate": {"rows": 600, "given": 0, "assumptions": "600 rows"}}
        with self.assertRaisesRegex(ValueError, "temporal scope exceeds cutoff"):
            validate(base, "single", inputs, 2024)
        pending = json.loads(json.dumps(base))
        pending["scope"]["period"] = None
        pending["scope"]["selection"] = "Continuously updated records, coverage unclear"
        draft = validate(pending, "single", inputs, 2024)
        self.assertEqual(draft["time_scope"]["status"], "pending")
        self.assertTrue(any("时间范围待核验" in note for note in draft["verification_needed"]))

    def test_imported_draft_with_target_2025_data_is_rescreened(self):
        historical = {"id": "spec_008", "domain": "Energy",
                      "source": {"url": "https://site.gov", "title": "Report"},
                      "query": "Collect 2020–2025 energy records", "fields": [{"name": "val", "definition": "volume"}],
                      "analysis": "Compare values", "chart": "bar", "category": "comparison"}
        bundle = import_web_drafts({"run_id": "trial", "specifications": [historical]}, 2024)
        self.assertFalse(bundle["specifications"])
        self.assertEqual(bundle["screened_out"][0]["screen_status"], "rejected")
        self.assertIn("时间范围晚于截止日", bundle["screened_out"][0]["screen_reason"])

    def test_single_resource_uses_time_filter_for_width(self):
        source = {"id": "city.gov/abcd-1234", "domains": ["Energy"], "portal": "city.gov",
                  "title": "Meter readings: Beginning 2015",
                  "data_url": "https://city.gov/resource/abcd-1234.json",
                  "columns": {"site_score": {"type": "Number", "label": "Score"},
                              "cost": {"type": "Number", "label": "Cost"}},
                  "dimensions": {"site_id": {"type": "Text", "label": "Site ID"}},
                  "temporal_fields": {"reading_date": "Reading date"},
                  "probe": {"status": "readable"}}
        drafts = list(resource_drafts(source, "Energy", 2, 2024))
        self.assertTrue(drafts)
        self.assertTrue(all(d["Ω"]["time_field"] == "reading_date" for d in drafts))
        with patch("candidates.request_json", return_value=[{"rows": "700"}]) as request:
            estimate_resource_rows(drafts)
        query = request.call_args.args[0]
        self.assertIn("%24where", query)
        self.assertIn("reading_date", query)
        self.assertIn("2024-12-31", query)
        distribution = next(d for d in drafts if d["c_p"] == "distribution")
        self.assertEqual(distribution["w_p"]["information"], 1400)
        self.assertEqual(distribution["w_p"]["planned_rows"], 700)

    def test_future_edition_resource_is_not_drafted(self):
        source = {"id": "city.gov/abcd-1234", "domains": ["Energy"], "portal": "city.gov",
                  "title": "Meter readings 2025", "data_url": "https://city.gov/resource/abcd-1234.json",
                  "columns": {"cost": {"type": "Number", "label": "Cost"}}, "dimensions": {},
                  "temporal_fields": {}, "probe": {"status": "readable"}}
        self.assertEqual(list(resource_drafts(source, "Energy", 2, 2024)), [])


if __name__ == "__main__":
    unittest.main()
