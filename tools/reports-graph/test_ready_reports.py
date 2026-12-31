"""Ready reports run from fixed plans, and document content is never planned (2026-12-20)."""
import json
import os
import unittest
from unittest import mock

from server import direct_planner_schema, plan_reports, planner_request
from test_graph import FakeModel

CATALOG = {
    "templates": ["وثيقة شراء", "نشر الوثائق", "القرار"],
    "tags": [],
    "fields": [{"name": "Date", "fieldType": "Date"}, {"name": "الحالة", "fieldType": "String"}],
}


def route(question, replies=(), today="2026-12-20", catalog=CATALOG):
    model = FakeModel([json.dumps(reply, ensure_ascii=False) for reply in replies])
    return plan_reports(model, {"question": question, "catalog": catalog, "today": today}), model


def clean(node):
    if isinstance(node, list):
        return [clean(item) for item in node]
    return {key: clean(value) for key, value in node.items() if value is not None} if isinstance(node, dict) else node


class ReadyReportTests(unittest.TestCase):
    def test_every_ready_report_skips_the_model(self):
        cases = {
            "اعرض الوثائق التي أنشئت هذا الشهر": dict(operation="search", resultType="documents"),
            "اعرض الوثائق التي تم تعديلها الشهر الماضي": dict(operation="search", resultType="documents"),
            "اعرض الوثائق في مجلد الوارد": dict(operation="search", resultType="documents", folderName="الوارد", includeSubfolders=False),
            "كم عدد الوثائق في المستودع؟": dict(operation="search", resultType="count", countOnly=True, filters=None),
            "كم عدد الوثائق حسب القالب؟": dict(operation="group", resultType="statistics"),
            "كم عدد الوثائق التي أنشئت في كل شهر؟": dict(operation="group", resultType="statistics"),
            "ما الحقول والقوالب المتاحة للبحث؟": dict(operation="schema", resultType="schema"),
        }
        for question, expected in cases.items():
            with self.subTest(question=question):
                result, model = route(question)
                self.assertEqual([], model.calls)
                report = result["reports"][0]
                self.assertEqual(1, len(result["reports"]))
                self.assertFalse(report["content"])
                for key, value in expected.items():
                    self.assertEqual(value, report[key], key)

    def test_dates_follow_today(self):
        created, _ = route("اعرض الوثائق التي أنشئت هذا الشهر")
        self.assertEqual({"field": "created", "operator": "in_period", "period": {"year": 2026, "month": 12}},
                         clean(created["reports"][0]["filters"]))
        modified, _ = route("اعرض الوثائق التي تم تعديلها الشهر الماضي", today="2027-01-05")
        self.assertEqual({"field": "modified", "operator": "in_period", "period": {"year": 2026, "month": 12}},
                         clean(modified["reports"][0]["filters"]))

    def test_breakdowns(self):
        template, _ = route("كم عدد الوثائق حسب القالب؟")
        self.assertEqual(["template"], [g["field"] for g in template["reports"][0]["groupFields"]])
        month, _ = route("كم عدد الوثائق التي أنشئت في كل شهر؟")
        self.assertEqual([("created", "month")], [(g["field"], g["bucket"]) for g in month["reports"][0]["groupFields"]])

    def test_same_text_with_small_differences_still_matches(self):
        _, model = route("  كم عدد الوثائق في المستودع  ")
        self.assertEqual([], model.calls)

    def test_other_questions_still_use_the_model(self):
        reply = {"reports": [{"operation": "search", "title": "تقرير", "selection": {"requiresFilter": True,
                 "filters": {"field": "created", "operator": "in_period", "period": {"year": 2026, "month": 12}}}}],
                 "contextMode": "current"}
        result, model = route("اعرض الوثائق اللي اتعملت الشهر ده بس اللي قالبها القرار", [reply])
        self.assertEqual(1, len(model.calls))
        self.assertEqual("search", result["reports"][0]["operation"])

    def test_deleted_this_week_is_left_to_the_model(self):
        reply = {"reports": [{"operation": "clarify", "title": "توضيح", "selection": {"requiresFilter": False}}],
                 "clarification": "ربط سلة المحذوفات غير مهيأ.", "contextMode": "current"}
        _, model = route("ما الوثائق التي تم حذفها هذا الأسبوع؟", [reply])
        self.assertEqual(1, len(model.calls))


class FolderSummaryTests(unittest.TestCase):
    """«لخص الوثائق اللي في مجلد الوارد» = documents inside + subfolders (the user's decision, 2026-12-20)."""

    def counts(self, question):
        result, model = route(question)
        self.assertEqual([], model.calls)
        return [(r["operation"], r["resultType"], r["countOnly"], r["entryType"], r["folderName"], r["includeSubfolders"], r["content"])
                for r in result["reports"]]

    def test_summary_is_document_and_subfolder_counts(self):
        expected = [("search", "count", True, "document", "الوارد", False, False),
                    ("search", "count", True, "folder", "الوارد", False, False)]
        for question in ("لخص الوثائق اللي في مجلد الوارد", "لخصلي مجلد الوارد", "ملخص مجلد الوارد", "summarize the folder الوارد"):
            with self.subTest(question=question):
                self.assertEqual(expected, self.counts(question))

    def test_whole_tree_when_asked(self):
        self.assertEqual([("search", "count", True, "document", "الوارد", True, False),
                          ("search", "count", True, "folder", "الوارد", True, False)],
                         self.counts("اعطيني نظرة عامة على مجلد الوارد وفروعه"))

    def test_summary_without_a_folder_goes_to_the_model(self):
        reply = {"reports": [{"operation": "search", "title": "تقرير", "selection": {"requiresFilter": False}}], "contextMode": "current"}
        _, model = route("لخص الوثائق", [reply])
        self.assertEqual(1, len(model.calls))


class DocumentContentTests(unittest.TestCase):
    def test_content_request_from_the_model_becomes_a_metadata_list(self):
        # The live plan of 2026-12-20 that failed with «محتوى الوثيقة غير متاح حاليًا».
        reply = {"reports": [{"operation": "search", "title": "الوثائق التي أنشئت هذا الشهر",
                 "selection": {"requiresFilter": True, "filters": {"field": "created", "operator": "between",
                               "value": "2026-12-01", "upper": "2026-12-31"}},
                 "content": True, "contentMode": "summary"}], "contextMode": "current"}
        result, _ = route("هات الوثائق اللي اتعملت الشهر ده", [reply])
        report = result["reports"][0]
        self.assertFalse(report["content"])
        self.assertEqual("documents", report["resultType"])

    def test_content_operation_becomes_search(self):
        request = planner_request(json.dumps({"reports": [{"operation": "content", "title": "ملخص",
            "selection": {"requiresFilter": False}, "content": True}]}), "لخص الوثائق")
        self.assertEqual(("search", "documents", False), (request.reports[0].operation, request.reports[0].resultType, request.reports[0].content))

    def test_model_cannot_write_content(self):
        text = json.dumps(direct_planner_schema(CATALOG).model_json_schema(), ensure_ascii=False)
        self.assertNotIn('"content"', text)
        self.assertNotIn("contentMode", text)

    def test_setting_turns_content_back_on(self):
        with mock.patch.dict(os.environ, {"REPORTS_DOCUMENT_CONTENT": "on"}):
            text = json.dumps(direct_planner_schema(CATALOG).model_json_schema(), ensure_ascii=False)
            self.assertIn('"content"', text)
            request = planner_request(json.dumps({"reports": [{"operation": "search", "title": "ملخص",
                "selection": {"requiresFilter": False}, "content": True}]}), "لخص الوثائق")
            self.assertTrue(request.reports[0].content)


if __name__ == "__main__":
    unittest.main()
