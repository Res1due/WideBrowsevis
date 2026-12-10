import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from run import main


class ExpandTest(unittest.TestCase):
    def test_saved_run_expands_both_routes_and_retains_rejections(self):
        first, second = "https://data.gov/one", "https://data.gov/two"
        specs = [{"id": "spec_001", "domain": "Energy", "S": [{"url": first}]},
                 {"id": "spec_002", "domain": "Energy", "S": [{"url": second}]}]
        draft = {"spec_ids": ["spec_001"], "scope": {"grain": "one site", "entities": "listed sites",
                 "period": "2020", "selection": "all active"}, "attributes": {"site_id": "Site ID", "kwh": "Energy"},
                 "query": "Compare energy across active sites.", "category": "comparison",
                 "sources": [{"url": first, "role": "Directory"}], "verification_needed": ["Verify site key"],
                 "width_estimate": {"rows": 600, "given": 0, "assumptions": "600 sites", "slots": 9000}}
        narrow = {**draft, "width_estimate": {**draft["width_estimate"], "given": 1}}
        combined = {**draft, "spec_ids": ["spec_001", "spec_002"],
                    "sources": [*draft["sources"], {"url": second, "role": "Annual measurements"}]}
        fabricated = {**combined, "sources": [*draft["sources"], {"url": "https://wrong.gov", "role": "Unknown"}]}

        def model(messages, _, **kwargs):
            prompt = messages[0]["content"]
            self.assertIn("spec_002", prompt)
            return json.dumps([narrow, draft, draft, combined, fabricated])

        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "config").mkdir()
            (root / "config/settings.json").write_text(
                json.dumps({"llm": {"model": "mock", "api_key_env": "EXPAND_TEST_KEY"}}))
            (root / "expand_spec_prompt.md").write_text("{{SPEC_JSON}}")
            source = root / "specs.json"
            source.write_text(json.dumps({"run_id": "test-run", "specifications": specs}))
            with patch("run.ROOT", root), patch.dict("os.environ", {"EXPAND_TEST_KEY": "test"}), \
                    patch("expand.chat", side_effect=model):
                main(["expand", str(source)])
            path = next((root / "result/instance_drafts").glob("*.json"))
            result = json.loads(path.read_text())
            self.assertIn("draft_002", path.with_suffix(".md").read_text())
        self.assertEqual(result["specs_run_id"], "test-run")
        self.assertEqual(result["summary"], {"single": 1, "combined": 1, "rejected": 3, "model_calls": 1})
        self.assertEqual([d["width_estimate"]["slots"] for d in result["candidates"]], [1200, 1200])
        self.assertEqual([d["width_estimate"]["planned_resources"] for d in result["candidates"]], [1, 2])
        self.assertTrue(all(d["review_status"] == "pending" for d in result["candidates"]))

    def test_mining_expand_passes_stored_spec_run(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "config").mkdir()
            settings = {"mining": {"first_year": 2000, "last_year": 2024, "records_per_edition": 2}}
            (root / "config/settings.json").write_text(json.dumps(settings))
            registry = root / "registry.json"
            registry.write_text(json.dumps({"run_id": "original-registry", "domains": {"Energy": {}},
                                            "sources": []}))
            with patch("run.ROOT", root), patch("run.save_expansion") as expand:
                main(["specs", str(registry), "--expand"])
            bundle, _ = expand.call_args.args
            path = root / "result/specs" / (bundle["run_id"] + ".json")
            self.assertEqual(bundle, json.loads(path.read_text()))
            self.assertEqual(bundle["registry_run_id"], "original-registry")
