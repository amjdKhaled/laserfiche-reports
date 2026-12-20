import os
import unittest
from unittest import mock

from report_reasoning import model_profile, profile_tokens, strip_schema_keys


# The profile rules for the qwen3.8 family, whatever model the local .env names (it says qwen3:8b since 2026-12-20).
@mock.patch.dict(os.environ, {"REPORTS_THINKING_MODELS": "qwen3.8"})
class ModelProfileTests(unittest.TestCase):
    def test_qwen38_thinks_with_model_card_sampling_and_fixed_context(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("REPORTS_THINK", None)
            os.environ.pop("REPORTS_NUM_CTX", None)
            profile = model_profile("qwen3.8:27b")
        self.assertIs(profile["reasoning"], True)
        self.assertEqual(profile["sampling"]["temperature"], 1.0)
        self.assertEqual(profile["sampling"]["top_p"], 0.95)
        self.assertEqual(profile["sampling"]["top_k"], 20)
        self.assertEqual(profile["num_ctx"], 32768)
        self.assertEqual(profile_tokens(profile, 1536, profile["num_ctx"]), 16384)
        self.assertIs(profile["embed_schema"], False)

    def test_output_budget_never_truncates_the_prompt(self):
        from langchain_core.messages import HumanMessage, SystemMessage
        from report_reasoning import fit_output_tokens
        # The real planner prompt: 84.6k chars measured as 24,345 tokens.
        messages = [SystemMessage(content="x" * 70081), HumanMessage(content="y" * 14564)]
        budget = fit_output_tokens(16384, 32768, messages)
        self.assertLess(budget, 32768 - 24345)
        self.assertGreater(budget, 2048)
        self.assertEqual(fit_output_tokens(16384, 16384, messages), 1024)

    def test_qwen38_thinking_can_be_turned_off_or_lowered(self):
        with mock.patch.dict(os.environ, {"REPORTS_THINK": "off"}):
            off = model_profile("qwen3.8:27b")
        self.assertIs(off["reasoning"], False)
        self.assertEqual(off["sampling"]["presence_penalty"], 1.5)
        self.assertEqual(profile_tokens(off, 1536, off["num_ctx"]), 1536)
        with mock.patch.dict(os.environ, {"REPORTS_THINK": "low"}):
            self.assertEqual(model_profile("qwen3.8:27b")["reasoning"], "low")

    def test_other_models_unchanged(self):
        self.assertEqual(model_profile("qwen3-vl:8b-instruct"), {})
        self.assertEqual(model_profile("gpt-oss:20b")["reasoning"], "low")
        self.assertEqual(profile_tokens(model_profile("gpt-oss:20b"), 1536, 16384), 8192)

    def test_thinking_only_in_selected_stages(self):
        with mock.patch.dict(os.environ, {"REPORTS_THINK": "low", "REPORTS_THINK_STAGES": "plan"}):
            plan = model_profile("qwen3.8:27b", "LivePlannerSchema")
            review = model_profile("qwen3.8:27b", "PlanIntentReview")
        self.assertEqual(plan["reasoning"], "low")
        self.assertIs(review["reasoning"], False)
        self.assertEqual(review["sampling"]["temperature"], 0.7)
        self.assertEqual(review["num_ctx"], plan["num_ctx"])

    def test_env_overrides_context_and_sampling(self):
        with mock.patch.dict(os.environ, {"REPORTS_THINK": "on", "REPORTS_NUM_CTX": "16384", "REPORTS_TEMPERATURE": "0.6",
                                          "REPORTS_MIN_OUTPUT_TOKENS": "12000"}):
            profile = model_profile("qwen3.8:27b", "LivePlannerSchema")
        self.assertEqual(profile["num_ctx"], 16384)
        self.assertEqual(profile["sampling"]["temperature"], 0.6)
        self.assertEqual(profile_tokens(profile, 1536, 16384), 12000)

    def test_env_file_parsing(self):
        import tempfile
        from pathlib import Path
        from report_reasoning import load_env_file
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text("# comment\nREPORTS_X_TEST=abc  # note\nREPORTS_Y_TEST=\nREPORTS_Z_TEST='q'\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"REPORTS_Z_TEST": "process"}):
                values = load_env_file(path)
                self.assertEqual(os.environ["REPORTS_X_TEST"], "abc")
                self.assertEqual(os.environ["REPORTS_Z_TEST"], "process")
        self.assertEqual(values, {"REPORTS_X_TEST": "abc", "REPORTS_Z_TEST": "q"})

    def test_strip_keeps_property_named_like_keyword(self):
        schema = {"properties": {"maxLength": {"type": "string", "maxLength": 5}}, "maxLength": 3}
        self.assertEqual(strip_schema_keys(schema, ("maxLength",)), {"properties": {"maxLength": {"type": "string"}}})


if __name__ == "__main__":
    unittest.main()
