"""Two live archive answers of 2026-12-20, both wrong, each fixed without the model.

Truth (the user's Laserfiche search): archived = «هل تريد ارشفة الوثيقة؟» = نعم, 25 documents; four of them
created and modified in December 2026 (1953, 1962, 1988, 1997), one on 2026-12-20 (1997).
"""
import json
import unittest

from server import plan_reports
from test_graph import FakeModel

ARCHIVED = {"field": "هل تريد ارشفة الوثيقة؟", "operator": "equals", "value": "نعم"}
CATALOG = {"templates": ["المركز الوطني للوثائق و المحفوظات"], "tags": [],
           "fields": [{"name": "هل تريد ارشفة الوثيقة؟", "fieldType": "List", "listValues": ["نعم", "لا"]},
                      {"name": "Date", "fieldType": "Date"}]}
# Earlier answers in the same chat listed these IDs.
HISTORY = [{"role": "user", "text": "اعرض الوثائق المؤرشفة"},
           {"role": "assistant", "text": "| 1934 | ... |\n| 1935 | ... |\n| 1936 | ... |\n| 1937 | ... |\n| 1953 | ... |\n| 1954 | ... |"}]


def route(question, selection, history=HISTORY, context="current", **report):
    reply = {"reports": [{"operation": "search", "title": report.pop("title", "تقرير"), "selection": selection, **report}], "contextMode": context}
    model = FakeModel([json.dumps(reply, ensure_ascii=False)] * 2)
    return plan_reports(model, {"question": question, "catalog": CATALOG, "today": "2026-12-20", "history": history})["reports"][0]


def clean(node):
    if isinstance(node, list):
        return [clean(item) for item in node]
    return {key: clean(value) for key, value in node.items() if value is not None} if isinstance(node, dict) else node


def conditions(report):
    filters = clean(report["filters"])
    return filters["conditions"] if "conditions" in filters else [filters]


class ArchiveQuestionTests(unittest.TestCase):
    def test_new_question_does_not_reuse_ids_from_earlier_answers(self):
        # Live plan: archived AND entryIds [1934 … 1954] from the history → counted 1 instead of 4.
        report = route("كم وثيقة تم ارشفتها هذا الشهر ؟", {"requiresFilter": True, "filters": ARCHIVED,
                       "entryIds": [1934, 1935, 1936, 1937, 1953, 1954]}, countOnly=True)
        self.assertEqual([], report["entryIds"])
        self.assertIn(ARCHIVED, conditions(report))
        self.assertIn({"field": "modified", "operator": "in_period", "period": {"year": 2026, "month": 12}}, conditions(report))

    def test_follow_up_keeps_the_earlier_ids(self):
        report = route("كم منها مؤرشفة؟", {"requiresFilter": True, "filters": ARCHIVED, "entryIds": [1934, 1953]},
                       countOnly=True, context="followup")
        self.assertEqual([1934, 1953], report["entryIds"])

    def test_reference_word_keeps_the_ids_even_if_the_model_says_current(self):
        report = route("كم منها مؤرشفة؟", {"requiresFilter": True, "filters": ARCHIVED, "entryIds": [1934, 1953]}, countOnly=True)
        self.assertEqual([1934, 1953], report["entryIds"])

    def test_archiving_today_keeps_the_day(self):
        # Live plan had no date: «تم العمل علي ارشفتها اليوم» counted all 25 archived documents.
        report = route("الوثائق اللتي تم العمل علي ارشفتها اليوم", {"requiresFilter": True, "filters": ARCHIVED}, countOnly=True)
        self.assertIn(ARCHIVED, conditions(report))
        dates = [c for c in conditions(report) if c.get("field") == "modified"]
        self.assertEqual(1, len(dates))
        self.assertIn("(حسب تاريخ آخر تعديل)", report["title"])

    def test_not_archived_is_not_read_as_archived(self):
        report = route("ما الوثائق التي لم يتم ارشفتها هذا الشهر", {"requiresFilter": True, "filters": {
            "field": "هل تريد ارشفة الوثيقة؟", "operator": "not_equals", "value": "نعم"}})
        self.assertNotIn(ARCHIVED, conditions(report))

    def test_title_in_another_script_is_cleaned(self):
        # Replay 2026-12-20: qwen3:8b wrote «จำนวน» (Thai for «عدد») in the title.
        report = route("كم وثيقة تم ارشفتها هذا الشهر ؟", {"requiresFilter": True, "filters": ARCHIVED},
                       countOnly=True, title="จำนวน الوثائق التي تم ارشفتها هذا الشهر")
        self.assertTrue(report["title"].startswith("عدد الوثائق التي تم ارشفتها هذا الشهر"))
        report = route("كم وثيقة تم ارشفتها هذا الشهر ؟", {"requiresFilter": True, "filters": ARCHIVED},
                       countOnly=True, title="عدد 文件 الوثائق 2026")
        self.assertTrue(report["title"].startswith("عدد الوثائق 2026"))

    def test_a_month_ago_counts_up_to_that_day(self):
        # Live 2026-12-20: «قبل شهر» came back with no date (25). The user: «من النهارده ارجع شهر، اللي هو يوم 20-11».
        report = route("كم وثيقة تم ارشفتها قبل شهر؟", {"requiresFilter": True, "filters": ARCHIVED}, countOnly=True)
        through = {"field": "modified", "operator": "through_period", "period": {"year": 2026, "month": 11, "day": 20}}
        self.assertCountEqual([ARCHIVED, through], conditions(report))
        self.assertIn("(حتى 2026-11-20 حسب تاريخ آخر تعديل)", report["title"])

    def test_a_month_ago_replaces_the_planned_month(self):
        report = route("كم وثيقة تم ارشفتها قبل شهر؟", {"requiresFilter": True, "filters": {"logic": "and", "conditions": [
            ARCHIVED, {"field": "modified", "operator": "in_period", "period": {"year": 2026, "month": 11}}]}}, countOnly=True)
        self.assertCountEqual([ARCHIVED, {"field": "modified", "operator": "through_period", "period": {"year": 2026, "month": 11, "day": 20}}],
                              conditions(report))

    def test_created_a_week_ago_uses_creation(self):
        report = route("كم وثيقة انشئت قبل اسبوع", {"requiresFilter": False}, history=[], countOnly=True)
        self.assertEqual([{"field": "created", "operator": "through_period", "period": {"year": 2026, "month": 12, "day": 13}}],
                         conditions(report))

    def test_last_month_is_still_the_whole_month(self):
        report = route("كم وثيقة تم ارشفتها الشهر الماضي ؟", {"requiresFilter": True, "filters": ARCHIVED}, countOnly=True)
        self.assertIn({"field": "modified", "operator": "in_period", "period": {"year": 2026, "month": 11}}, conditions(report))


class AsOfDayTests(unittest.TestCase):
    def test_days(self):
        from calendar_grounding import as_of_day
        for question, expected in (("قبل شهر", "2026-11-20"), ("قبل شهرين في قالب القرار", "2026-10-20"), ("قبل اسبوع", "2026-12-13"),
                                   ("قبل 3 ايام", "2026-12-17"), ("قبل سنة", "2025-12-20"), ("a month ago", "2026-11-20")):
            with self.subTest(question=question):
                self.assertEqual(expected, as_of_day(question, "2026-12-20").isoformat())
        self.assertEqual("2026-02-28", as_of_day("قبل شهر", "2026-03-31").isoformat())
        for question in ("قبل شهر رمضان", "قبل شهور", "الشهر الماضي", "قبل شهر وقبل اسبوع"):
            with self.subTest(question=question):
                self.assertIsNone(as_of_day(question, "2026-12-20"))


def plain_leaves(node):
    if not node:
        return []
    if node.get("conditions"):
        return [leaf for child in node["conditions"] for leaf in plain_leaves(child)]
    return [{k: v for k, v in node.items() if v is not None}]


class ArchiveSiteQuestionsTests(unittest.TestCase):
    """The owner's live questions of 2026-12-20 22:33: «في كل شهر» grouped by created, «من أول السنة» lost its period."""

    def test_monthly_archive_breakdown_groups_by_modified(self):
        report = route("كم وثيقة اتأرشفت في كل شهر من 2026؟", {"requiresFilter": True, "filters": ARCHIVED}, history=[], countOnly=True)
        self.assertEqual("group", report["operation"])
        self.assertEqual([("modified", "month")], [(g["field"], g.get("bucket")) for g in report["groupFields"]])

    def test_since_start_of_year_keeps_the_period(self):
        report = route("كام ملف اتأرشف من أول السنة؟", {"requiresFilter": True, "filters": ARCHIVED}, history=[], countOnly=True)
        leaves = plain_leaves(report["filters"])
        self.assertIn(ARCHIVED, leaves)
        self.assertIn({"field": "modified", "operator": "from_period", "period": {"year": 2026, "month": 1, "day": 1}}, leaves)

    def test_period_start_words(self):
        from calendar_grounding import period_start
        from datetime import date
        today = date(2026, 12, 20)
        self.assertEqual(date(2026, 1, 1), period_start("كام ملف اتأرشف من أول السنة؟", today))
        self.assertEqual(date(2026, 12, 1), period_start("الوثائق من بداية الشهر", today))
        self.assertEqual(date(2026, 1, 1), period_start("documents since the start of the year", today))
        self.assertIsNone(period_start("من أول الشهر الماضي", today))
        self.assertIsNone(period_start("من أول السنة 2025", today))

    def test_pending_for_more_than_a_month(self):
        from calendar_grounding import older_than_day
        from datetime import date
        self.assertEqual(date(2026, 11, 20), older_than_day("كم وثيقة لسه تحت الإجراء من أكتر من شهر؟", "2026-12-20"))
        self.assertEqual(date(2026, 12, 13), older_than_day("الوثائق اللي متعدلتش من اكثر من اسبوع", "2026-12-20"))
        pending = {"field": "هل تريد ارشفة الوثيقة؟", "operator": "equals", "value": "تحت الإجراء"}
        report = route("كم وثيقة لسه تحت الإجراء من أكتر من شهر؟", {"requiresFilter": True, "filters": pending}, history=[], countOnly=True)
        self.assertIn({"field": "modified", "operator": "through_period", "period": {"year": 2026, "month": 11, "day": 20}},
                      plain_leaves(report["filters"]))


if __name__ == "__main__":
    unittest.main()


class StrayUniqueTests(unittest.TestCase):
    def test_count_drops_require_unique_and_sort_the_model_added(self):
        # Live 2026-12-21: this exact plan made the site answer «حدد رقم الوثيقة» with 25 rows instead of 25.
        report = route("كم وثيقة مؤرشفة؟", {"requiresFilter": True, "filters": ARCHIVED}, history=[],
                       title="عدد الوثائق المؤرشفة", countOnly=True, sortField="entryId", requireUnique=True)
        self.assertFalse(report.get("requireUnique"))
        self.assertIsNone(report.get("sortField"))
        self.assertTrue(report["countOnly"])
        self.assertIn(ARCHIVED, conditions(report))

    def test_a_named_document_keeps_require_unique(self):
        report = route("افتح وثيقة طلب إجازة-456", {"requiresFilter": True, "name": "طلب إجازة-456"}, history=[], operation="metadata",
                       requireUnique=True)
        self.assertTrue(report["requireUnique"])
        self.assertEqual("طلب إجازة-456", report["name"])


class MonthsOfYearTests(unittest.TestCase):
    def test_each_month_of_a_year_keeps_the_year(self):
        # Live 2026-12-21: grouped by modified month with no year condition.
        report = route("كم وثيقة اتأرشفت في كل شهر من 2026؟", {"requiresFilter": True, "filters": ARCHIVED}, history=[], countOnly=True)
        self.assertIn(ARCHIVED, conditions(report))
        self.assertIn({"field": "modified", "operator": "in_period", "period": {"year": 2026}}, conditions(report))
        self.assertEqual([{"field": "modified", "bucket": "month"}], [clean(g) for g in report["groupFields"]])

    def test_from_a_year_alone_is_still_not_a_whole_year(self):
        from calendar_grounding import fixed_named_period
        self.assertIsNone(fixed_named_period("الوثائق المؤرشفة من 2026"))
        self.assertEqual({"year": 2025}, fixed_named_period("عدد الوثائق شهريا من سنة 2025"))


class UnnamedCustomDateTests(unittest.TestCase):
    """Prompt v2 replay 2026-12-21: the model picked a custom date field the question never names."""
    CATALOG_DATES = {**CATALOG, "fields": CATALOG["fields"] + [{"name": "تاريخ المعاملة - م*", "fieldType": "Date"}]}

    def test_monthly_archive_group_by_an_unnamed_custom_date_uses_modified(self):
        reply = {"reports": [{"operation": "group", "title": "شهري", "groupFields": [{"field": "Date", "bucket": "month"}],
                              "selection": {"requiresFilter": True, "filters": ARCHIVED}}], "contextMode": "current"}
        model = FakeModel([json.dumps(reply, ensure_ascii=False)] * 2)
        report = plan_reports(model, {"question": "كم وثيقة اتأرشفت في كل شهر من 2026؟", "catalog": CATALOG,
                                      "today": "2026-12-20", "history": []})["reports"][0]
        self.assertEqual([{"field": "modified", "bucket": "month"}], [clean(g) for g in report["groupFields"]])
        self.assertIn({"field": "modified", "operator": "in_period", "period": {"year": 2026}}, conditions(report))

    def test_pending_for_more_than_a_month_drops_an_unnamed_custom_date(self):
        pending = {"field": "هل تريد ارشفة الوثيقة؟", "operator": "equals", "value": "تحت الإجراء"}
        guessed = {"field": "تاريخ المعاملة - م*", "operator": "less_than",
                   "relative": {"anchor": "today", "unit": "day", "offset": -30, "boundary": "rolling"}}
        reply = {"reports": [{"operation": "search", "title": "تحت الإجراء", "countOnly": True,
                              "selection": {"requiresFilter": True, "filters": {"logic": "and", "conditions": [pending, guessed]}}}],
                 "contextMode": "current"}
        catalog = {**CATALOG, "fields": CATALOG["fields"] + [{"name": "تاريخ المعاملة - م*", "fieldType": "Date"}]}
        catalog["fields"][0] = {**catalog["fields"][0], "listValues": ["نعم", "لا", "تحت الإجراء"]}
        model = FakeModel([json.dumps(reply, ensure_ascii=False)] * 2)
        report = plan_reports(model, {"question": "كم وثيقة لسه تحت الإجراء من أكتر من شهر؟", "catalog": catalog,
                                      "today": "2026-12-20", "history": []})["reports"][0]
        fields = [c.get("field") for c in conditions(report)]
        self.assertNotIn("تاريخ المعاملة - م*", fields)
        self.assertIn({"field": "modified", "operator": "through_period", "period": {"year": 2026, "month": 11, "day": 20}}, conditions(report))

    def test_a_named_custom_date_is_kept(self):
        reply = {"reports": [{"operation": "group", "title": "شهري", "groupFields": [{"field": "Date", "bucket": "month"}],
                              "selection": {"requiresFilter": False}}], "contextMode": "current"}
        model = FakeModel([json.dumps(reply, ensure_ascii=False)] * 2)
        report = plan_reports(model, {"question": "عدد الوثائق في كل شهر حسب حقل Date", "catalog": CATALOG,
                                      "today": "2026-12-20", "history": []})["reports"][0]
        self.assertEqual("Date", report["groupFields"][0]["field"])


class GuessedCreatedTests(unittest.TestCase):
    """Prompt v2 rerun 2026-12-21: with no creation word the model still dated archive questions by created."""

    def test_monthly_archive_group_by_created_uses_the_terms_modified(self):
        reply = {"reports": [{"operation": "group", "title": "شهري", "groupFields": [{"field": "created", "bucket": "month"}],
                              "selection": {"requiresFilter": True, "filters": ARCHIVED}}], "contextMode": "current"}
        model = FakeModel([json.dumps(reply, ensure_ascii=False)] * 2)
        report = plan_reports(model, {"question": "كم وثيقة اتأرشفت في كل شهر من 2026؟", "catalog": CATALOG,
                                      "today": "2026-12-20", "history": []})["reports"][0]
        self.assertEqual([{"field": "modified", "bucket": "month"}], [clean(g) for g in report["groupFields"]])

    def test_monthly_created_breakdown_keeps_created(self):
        reply = {"reports": [{"operation": "group", "title": "شهري", "groupFields": [{"field": "created", "bucket": "month"}],
                              "selection": {"requiresFilter": True, "filters": ARCHIVED}}], "contextMode": "current"}
        model = FakeModel([json.dumps(reply, ensure_ascii=False)] * 2)
        report = plan_reports(model, {"question": "كم وثيقة مؤرشفة اتعملت في كل شهر من 2026؟", "catalog": CATALOG,
                                      "today": "2026-12-20", "history": []})["reports"][0]
        self.assertEqual("created", report["groupFields"][0]["field"])

    def test_pending_for_more_than_a_month_by_created_becomes_modified(self):
        pending = {"field": "هل تريد ارشفة الوثيقة؟", "operator": "equals", "value": "تحت الإجراء"}
        guessed = {"field": "created", "operator": "less_than",
                   "relative": {"anchor": "today", "unit": "day", "offset": -30, "boundary": "rolling"}}
        catalog = {**CATALOG, "fields": [{**CATALOG["fields"][0], "listValues": ["نعم", "لا", "تحت الإجراء"]}] + CATALOG["fields"][1:]}
        reply = {"reports": [{"operation": "search", "title": "تحت الإجراء", "countOnly": True,
                              "selection": {"requiresFilter": True, "filters": {"logic": "and", "conditions": [pending, guessed]}}}],
                 "contextMode": "current"}
        model = FakeModel([json.dumps(reply, ensure_ascii=False)] * 2)
        report = plan_reports(model, {"question": "كم وثيقة لسه تحت الإجراء من أكتر من شهر؟", "catalog": catalog,
                                      "today": "2026-12-20", "history": []})["reports"][0]
        self.assertNotIn("created", [c.get("field") for c in conditions(report)])
        self.assertIn({"field": "modified", "operator": "through_period", "period": {"year": 2026, "month": 11, "day": 20}}, conditions(report))


class DeletedQuestionTests(unittest.TestCase):
    """Prompt v2 rerun 2026-12-21: «ما هي الوثائق اللتي تم حذفها؟» was planned as a count of the whole repository."""

    def test_which_were_deleted_is_read_as_deletion(self):
        from semantic_expansion import deletion_reading
        self.assertEqual("current_recycle_bin", deletion_reading("ما هي الوثائق اللتي تم حذفها؟"))
        self.assertIsNone(deletion_reading("الوثائق اللي ما انحذفت"))

    def test_a_plain_search_becomes_the_unavailable_bin_reason(self):
        reply = {"reports": [{"operation": "search", "title": "الوثائق المحذوفة", "countOnly": True,
                              "selection": {"requiresFilter": False}}], "contextMode": "current"}
        catalog = {**CATALOG, "recycleBin": {"status": "unavailable", "reason": "ربط سلة المحذوفات غير مهيأ."}}
        model = FakeModel([json.dumps(reply, ensure_ascii=False)] * 2)
        result = plan_reports(model, {"question": "ما هي الوثائق اللتي تم حذفها؟", "catalog": catalog,
                                      "today": "2026-12-20", "history": []})
        self.assertEqual("clarify", result["reports"][0]["operation"])
        self.assertIn("سلة المحذوفات", result["clarification"])


class UnnamedTemplateTests(unittest.TestCase):
    """Live 2026-12-21 02:01: «لسه تحت الإجراء من أكتر من شهر؟» came back with template «القرار» and Laserfiche failed."""

    def plan(self, question, mode="current", template="القرار"):
        pending = {"field": "هل تريد ارشفة الوثيقة؟", "operator": "equals", "value": "تحت الإجراء"}
        catalog = {**CATALOG, "templates": list(CATALOG.get("templates", [])) + ["القرار"],
                   "fields": [{**CATALOG["fields"][0], "listValues": ["نعم", "لا", "تحت الإجراء"]}] + CATALOG["fields"][1:]}
        reply = {"reports": [{"operation": "search", "title": "تحت الإجراء", "countOnly": True,
                              "selection": {"requiresFilter": True, "template": template, "filters": pending}}], "contextMode": mode}
        model = FakeModel([json.dumps(reply, ensure_ascii=False)] * 2)
        return plan_reports(model, {"question": question, "catalog": catalog, "today": "2026-12-21", "history": []})["reports"][0]

    def test_an_unnamed_template_is_dropped(self):
        self.assertIsNone(self.plan("لسه تحت الإجراء من أكتر من شهر؟").get("template"))

    def test_a_named_or_glossary_template_is_kept(self):
        self.assertEqual("القرار", self.plan("كم وثيقة قالب القرار تحت الإجراء؟").get("template"))
        self.assertEqual("القرار", self.plan("كم قرار تحت الإجراء؟").get("template"))
