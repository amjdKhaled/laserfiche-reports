"""Prompt version 2 (REPORTS_PROMPT_VERSION=2): the switch, the conditional rules and the examples."""
import json
import os
import unittest
from unittest import mock

import prompt_v2
import server
from server import plan_reports, planner_request
from test_graph import FakeModel

CATALOG = {"templates": ["القرارات"], "tags": [{"name": "عاجل"}],
           "fields": [{"name": "حالة الاعتماد", "fieldType": "List", "listValues": ["معتمد", "مرفوض"]}],
           "auditTrail": {"status": "unavailable", "reason": "غير مهيأ"},
           "recycleBin": {"status": "unavailable", "reason": "غير مهيأ"}}
REPLY = {"reports": [{"operation": "search", "title": "الوثائق المعتمدة",
                      "selection": {"requiresFilter": True, "filters": {"field": "حالة الاعتماد", "operator": "equals", "value": "معتمد"}}}],
         "contextMode": "current"}


def run(version):
    model = FakeModel([json.dumps(REPLY, ensure_ascii=False)] * 4)
    with mock.patch.dict(os.environ, {"REPORTS_PROMPT_VERSION": version}):
        result = plan_reports(model, {"question": "اعرض الوثائق المعتمدة", "catalog": CATALOG, "today": "2026-12-21"})
    return model, result


class PromptSwitchTests(unittest.TestCase):
    def test_version_one_stays_the_default(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("REPORTS_PROMPT_VERSION", None)
            self.assertEqual("1", server.prompt_version())
            self.assertEqual("live-plan-v7.8", server.planner_version())

    def test_version_two_sends_the_new_rules_and_the_same_plan_comes_back(self):
        model, result = run("2")
        system = model.calls[0][0].content
        self.assertIn("R12 Keep EVERY condition", system)
        self.assertNotIn("Laserfiche 12 search semantics", system)
        self.assertEqual("حالة الاعتماد", result["reports"][0]["filters"]["field"])

    def test_version_one_still_sends_the_old_prompt(self):
        model, _ = run("1")
        system = model.calls[0][0].content
        self.assertIn("Laserfiche 12 search semantics", system)
        self.assertNotIn("R12 Keep EVERY condition", system)

    def test_unknown_version_falls_back_to_one(self):
        with mock.patch.dict(os.environ, {"REPORTS_PROMPT_VERSION": "7"}):
            self.assertEqual("1", server.prompt_version())


class ConditionalRulesTests(unittest.TestCase):
    def test_audit_and_recycle_rules_only_when_available(self):
        off = prompt_v2.plan_system(CATALOG)
        self.assertNotIn("operation=audit", off)
        self.assertNotIn("operation=recycle_bin", off)
        self.assertIn("R20 Deleted or recycled", off)
        on = prompt_v2.plan_system({**CATALOG, "auditTrail": {"status": "available"}, "recycleBin": {"status": "available"}})
        self.assertIn("operation=audit", on)
        self.assertIn("operation=recycle_bin", on)

    def test_the_plan_prompt_is_at_most_half_of_version_one(self):
        old = len(server.DIRECT_PLAN_SYSTEM + server.SEARCH_REFERENCE + server.SEMANTIC_FIELDS)
        self.assertLessEqual(len(prompt_v2.plan_system(CATALOG)), old * 0.55)

    def test_no_live_repository_name_in_the_rules(self):
        # Names of the demo repository belong in the catalog and the glossary, never in the prompt.
        text = prompt_v2.plan_system(CATALOG) + prompt_v2.review_system(CATALOG)
        for name in ("هل تريد ارشفة الوثيقة", "المركز الوطني", "مركز الوثائق والمحفوظات", "نوع الوثيقة*", "تحت الإجراء"):
            self.assertNotIn(name, text)


class ExampleTests(unittest.TestCase):
    def test_every_example_is_a_valid_plan(self):
        for question, plan in prompt_v2.EXAMPLES:
            with self.subTest(question=question):
                request = planner_request(json.dumps(plan, ensure_ascii=False), question)
                self.assertEqual(len(plan["reports"]), len(request.reports))

    def test_examples_cover_the_main_operations_and_dialects(self):
        operations = {report["operation"] for _, plan in prompt_v2.EXAMPLES for report in plan["reports"]}
        self.assertTrue({"search", "group", "clarify"} <= operations)
        modes = {plan["contextMode"] for _, plan in prompt_v2.EXAMPLES}
        self.assertTrue({"current", "followup"} <= modes)
        self.assertTrue(any(report.get("countOnly") for _, plan in prompt_v2.EXAMPLES for report in plan["reports"]))


if __name__ == "__main__":
    unittest.main()
