import json
import unittest
from unittest.mock import patch

from server import plan_reports
from test_graph import FakeModel
from test_typed_planner import CATALOG, plan


def review(**changes):
    return {"outputMatches": True, "scopeMatches": True, "conditionsMatch": True,
            "fieldsMatch": True, "datesMatch": True, "issues": [], "clarification": None, **changes}


class PlanIntentReviewTests(unittest.TestCase):
    def test_relative_date_report_keeps_today_anchor_and_explicit_repository_defaults(self):
        output = plan({"field": "أجل الحفظ", "operator": "less_than", "relative": {"unit": "day"}})
        model = FakeModel([json.dumps(output), json.dumps(review())])
        result = plan_reports(model, {"question": "تقرير عما تجاوز موعده", "catalog": CATALOG,
                                      "today": "2026-10-08"}, review_intent=True)
        self.assertEqual(result["reports"][0]["resultType"], "documents")
        sent = json.loads(model.calls[1][1].content)
        self.assertEqual(sent["executionDefaults"]["scope"], "entire currently selected repository")
        self.assertEqual(sent["proposedPlan"]["reports"][0]["filters"]["relative"],
                         {"anchor": "today", "unit": "day", "offset": 0, "boundary": "start"})
        self.assertNotIn("folderId", sent["proposedPlan"]["reports"][0])

    def test_live_field_samples_reach_planner_and_reviewer_without_question_specific_mapping(self):
        catalog = {**CATALOG, "fieldSamples": {"أجل الحفظ": ["2030-04-20", "2031-05-01"],
                                                    "unknown": ["must not reach model"]}, "sampleStatus": "partial"}
        model = FakeModel([json.dumps(plan(countOnly=True)), json.dumps(review())])
        plan_reports(model, {"question": "كم منها موعدها قبل السنة المقبلة؟", "catalog": catalog}, review_intent=True)
        for call in model.calls:
            sent = json.loads(call[1].content)["catalog"]
            self.assertEqual(sent["sampleStatus"], "partial")
            self.assertEqual(sent["fieldSamples"], {"أجل الحفظ": ["2030-04-20", "2031-05-01"]})
            self.assertIn("partial", call[0].content)
            self.assertNotIn("2036", call[0].content)

    def test_schema_valid_semantic_errors_require_repair_and_reaudit(self):
        # Each draft holds a condition: one that drops every condition of the question never reaches the reviewer
        # (condition_check, 2026-12-30).
        rejected = {"field": "حالة السجل", "operator": "not_equals", "value": "مرفوض"}
        accepted = {"logic": "or", "conditions": [{"field": "حالة السجل", "operator": "equals", "value": value}
                                                  for value in ("مقبول", "تحت الإجراء")]}
        expired = {"field": "أجل الحفظ", "operator": "less_than", "relative": {"unit": "day"}}
        until = {"field": "أجل الحفظ", "operator": "less_than", "value": "2037-01-01"}
        month = {"field": "created", "operator": "in_period", "period": {"year": 2026, "month": 12}}
        cases = [
            ("كم وثيقة غير مرفوضة؟", rejected, "outputMatches", "A count was replaced by a list."),
            ("اعرضها في نفس المجلد", None, "scopeMatches", "Previous folder selection was dropped."),
            ("كم مقبول أو تحت الإجراء والقسم مالية", accepted, "conditionsMatch", "OR alternatives became AND."),
            ("كم غير المرفوضة", rejected, "conditionsMatch", "Negation was lost."),
            ("عدد الوثائق المنتهي أجل حفظها", expired, "fieldsMatch", "Creation date substituted for expiry."),
            ("عدد وثائق هذا الشهر", month, "datesMatch", "Exclusive end incorrectly became inclusive."),
            ("عددها حتى 2036 وما أقل", until, "outputMatches", "Upper bound became an oldest-document output."),
        ]
        for question, condition, check, issue in cases:
            with self.subTest(question=question):
                corrected = plan(condition, countOnly=True)
                model = FakeModel([json.dumps(plan(condition)), json.dumps(review(**{check: False, "issues": [issue]})),
                                   json.dumps(corrected), json.dumps(review())])
                history = [{"role": "user", "text": "كم وثيقة في مجلد الوثائق"}] if question.startswith("اعرضها") else []
                result = plan_reports(model, {"question": question, "catalog": CATALOG, "history": history}, review_intent=True)
                self.assertEqual(len(model.calls), 4)
                self.assertTrue(result["reports"][0]["countOnly"])
                self.assertIn("Intent review rejected", model.calls[2][-1].content)
                self.assertIn("proposedPlan", model.calls[1][1].content)

    def test_valid_nested_filters_and_followup_context_reach_independent_reviewer(self):
        condition = {"logic": "and", "conditions": [
            {"logic": "or", "conditions": [
                {"field": "حالة السجل", "operator": "equals", "value": "مقبول"},
                {"field": "حالة السجل", "operator": "equals", "value": "تحت الإجراء"}]},
            {"field": "مدة النشاط", "operator": "less_or_equal", "value": "10"}]}
        output = plan(condition, countOnly=True)
        history = [{"role": "user", "text": "السجلات المقبولة أو تحت الإجراء في مجلد الوثائق"}]
        model = FakeModel([json.dumps(output), json.dumps(review())])
        result = plan_reports(model, {"question": "كم منها مدة النشاط فيها 10 أو أقل؟", "catalog": CATALOG,
                                    "history": history, "today": "2026-10-07"}, review_intent=True)
        self.assertEqual(len(model.calls), 2)
        self.assertEqual(result["reports"][0]["filters"]["logic"], "and")
        sent = json.loads(model.calls[1][1].content)
        self.assertEqual(sent["history"], history)
        self.assertEqual(sent["today"], "2026-10-07")

    def test_repeated_semantic_rejection_never_returns_an_executable_plan(self):
        rejected = review(fieldsMatch=False, issues=["Unknown meaning of active duration"],
                          clarification="هل تقصد مدة النشاط أم تاريخ انتهاء الحفظ؟")
        model = FakeModel([json.dumps(plan({"field": "مدة النشاط", "operator": "is_not_empty"})), json.dumps(rejected)] * 2)
        result = plan_reports(model, {"question": "كم وثيقة نشطة؟", "catalog": CATALOG}, review_intent=True)
        self.assertEqual(result["reports"][0]["operation"], "clarify")
        self.assertIsNone(result["reports"][0]["filters"])
        self.assertIn("مدة النشاط", result["clarification"])

    def test_repeated_error_without_genuine_ambiguity_fails_closed(self):
        model = FakeModel([json.dumps(plan()), json.dumps(review(conditionsMatch=False, issues=["Lost condition"]))] * 2)
        result = plan_reports(model, {'question': 'سؤال', 'catalog': CATALOG}, review_intent=True)
        self.assertTrue(all(p['operation'] == 'clarify' and p['filters'] is None for p in result['reports']))
        self.assertTrue(result['clarification'])

    def test_inconsistent_approval_and_malformed_review_are_not_accepted(self):
        for response in [review(issues=["Missing restriction"]), {"outputMatches": True}]:
            with self.subTest(response=response):
                model = FakeModel([json.dumps(plan()), json.dumps(response)] * 2)
                result = plan_reports(model, {'question': 'سؤال', 'catalog': CATALOG}, review_intent=True)
                self.assertTrue(all(p['operation'] == 'clarify' and p['filters'] is None for p in result['reports']))
                self.assertTrue(result['clarification'])

    def test_reviewer_shares_original_planning_deadline(self):
        model = FakeModel([json.dumps(plan())])
        # Initial start, first model deadline, then expired review deadline.
        with patch("server.time.monotonic", side_effect=[0, 0, 0, 11, 11]):
            with self.assertRaises(TimeoutError):
                plan_reports(model, {"question": "سؤال", "catalog": CATALOG}, budget_seconds=10, review_intent=True)
        self.assertEqual(len(model.calls), 1)
