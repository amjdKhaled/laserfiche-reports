"""The gaps the 2026-12-05 hard-question run of qwen3:8b showed, each fixed without the model."""
import json
import unittest
from unittest import mock

from breakdown_grounding import breakdown_dimensions, count_only_question
from calendar_grounding import (add_missing_period, fixed_named_period, relative_period, retarget_date_field,
                                without_unasked_dates)
from catalog_grounding import ground_catalog_scope
from server import plan_reports
from test_graph import FakeModel

CATALOG = {
    "templates": ["وثيقة شراء", "PO_System_Templete", "نشر الوثائق", "القرار"],
    "tags": [{"name": "متأخرة"}, {"name": "متأخرة (2)"}, {"name": "تم الإعتماد"}, {"name": "تم القبول"}, {"name": "تم الرفض"}],
    "fields": [{"name": "Date", "fieldType": "Date"}, {"name": "تاريخ الفاتورة", "fieldType": "Date"},
               {"name": "الحالة", "fieldType": "String"},
               {"name": "هل تريد ارشفة الوثيقة؟", "fieldType": "List", "listValues": ["نعم", "لا"]}],
}
OCTOBER = {"field": "created", "operator": "in_period", "period": {"year": 2026, "month": 10}}


def clean(node):
    """The filter without its empty keys."""
    if isinstance(node, list):
        return [clean(item) for item in node]
    return {key: clean(value) for key, value in node.items() if value is not None} if isinstance(node, dict) else node


def route(question, reply, history=None):
    model = FakeModel([json.dumps(reply, ensure_ascii=False)])
    payload = {"question": question, "catalog": CATALOG, "today": "2026-10-29", **({"history": history} if history else {})}
    # These cases check how a model's plan is grounded, so ready-report questions skip their fixed plan here
    # (test_ready_reports covers the fixed plans).
    with mock.patch("server.ready_report_plan", return_value=None):
        return plan_reports(model, payload)


def plan(question, selection, history=None, **report):
    return route(question, {"reports": [{"operation": "search", "title": "تقرير", "selection": selection, **report}]}, history)["reports"][0]


class PeriodTests(unittest.TestCase):
    def test_egyptian_this_period(self):
        for question, period in (("كم وثيقة قالبها نشر الوثائق انشئت الشهر ده", ("month", 0)),
                                 ("الوثائق اللي اتعملت الاسبوع ده", ("week", 0)),
                                 ("الوثائق اللي اتعملت السنة دي", ("year", 0)), ("وثائق السنادي", ("year", 0))):
            with self.subTest(question=question):
                self.assertEqual(period, relative_period(question))

    def test_one_named_month_or_year(self):
        cases = {"الوثائق اللي اتعملت في أكتوبر ٢٠٢٦": {"year": 2026, "month": 10},
                 "documents created in October 2026": {"year": 2026, "month": 10},
                 "الوثائق اللي اتعملت في 2026": {"year": 2026}, "الوثائق التي أنشئت عام 2025": {"year": 2025},
                 "قبل أكتوبر 2026": None, "حتى سنة 2036": None, "من 2025 الى 2026": None, "في 2025 و 2026": None,
                 "من أكتوبر 2025 الى مارس 2026": None, "المعاملة رقم 2026": None}
        for question, period in cases.items():
            with self.subTest(question=question):
                self.assertEqual(period, fixed_named_period(question))

    def test_dropped_named_period_is_added_on_the_named_field(self):
        tag = {"tag": "تم الرفض", "operator": "has_tag"}
        self.assertEqual({"logic": "and", "conditions": [tag, OCTOBER]},
                         add_missing_period(tag, "الوثائق اللي عليها وسم تم الرفض واتعملت في أكتوبر 2026", "2026-10-29"))
        self.assertEqual({"field": "created", "operator": "in_period", "period": {"year": 2026}},
                         add_missing_period(None, "الوثائق اللي اتعملت في 2026", None))

    def test_unclear_field_or_planned_date_stays(self):
        empty = {"field": "template", "operator": "is_empty"}
        self.assertIs(empty, add_missing_period(empty, "كم عدد الوثائق اللي ملهاش تمبلت في 2026", "2026-10-29"))
        planned = {"field": "تاريخ الفاتورة", "operator": "in_period", "period": {"year": 2026}}
        self.assertIs(planned, add_missing_period(planned, "الوثائق اللي اتعملت في أكتوبر 2026", "2026-10-29"))

    def test_unnamed_custom_date_field_moves_to_the_named_one(self):
        fields = ("created", "modified", "Date", "تاريخ الفاتورة")
        planned = {"field": "Date", "operator": "in_period", "period": {"year": 2026, "month": 10}}
        self.assertEqual(OCTOBER, retarget_date_field(planned, "الوثائق اللي اتعملت في أكتوبر ٢٠٢٦", fields))
        invoice = {"field": "تاريخ الفاتورة", "operator": "in_period", "period": {"year": 2026}}
        self.assertIs(invoice, retarget_date_field(invoice, "الوثائق اللي اتعملت وتاريخ الفاتورة بتاعها 2026", fields))
        self.assertIs(planned, retarget_date_field(planned, "الوثائق في أكتوبر 2026", fields))


class BreakdownTests(unittest.TestCase):
    def test_count_per_template_or_period(self):
        cases = {"كم عدد الوثائق حسب القالب؟": [{"field": "template"}],
                 "how many documents per template?": [{"field": "template"}],
                 "عدد الوثائق المؤرشفة حسب القالب": [{"field": "template"}],
                 "كم عدد الوثائق التي أنشئت في كل شهر؟": [{"field": "created", "bucket": "month"}],
                 "عدد الوثائق المعدلة شهرياً": [{"field": "modified", "bucket": "month"}],
                 "كم وثيقة حسب القالب لكل سنة": [{"field": "template"}, {"field": "created", "bucket": "year"}]}
        for question, dimensions in cases.items():
            with self.subTest(question=question):
                self.assertEqual(dimensions, breakdown_dimensions(question, CATALOG))

    def test_filters_sorts_and_lists_are_no_breakdown(self):
        for question in ("كم عدد الوثائق حسب قالب القرار", "اعرض الوثائق مرتبة حسب القالب", "الوثائق حسب القالب",
                         "كم عدد الوثائق حسب شهر أكتوبر 2026", "كم عدد الوثائق اللي اتعملت الشهر ده",
                         "كم وثيقة يوميا وشهريا"):
            with self.subTest(question=question):
                self.assertEqual([], breakdown_dimensions(question, CATALOG))

    def test_planned_count_becomes_a_group(self):
        result = plan("كم عدد الوثائق حسب القالب؟", {"requiresFilter": False}, countOnly=True)
        self.assertEqual(("group", "statistics", False), (result["operation"], result["resultType"], result["countOnly"]))
        self.assertEqual(["template"], [group["field"] for group in result["groupFields"]])
        self.assertEqual([{"function": "count", "field": "entryId"}], result["metrics"])

    def test_invented_template_filter_is_dropped(self):
        # Live 2026-12-06: the retry planned template contains "templates" and every group was empty.
        result = plan("كم عدد الوثائق حسب القالب؟", {"requiresFilter": True, "filters": {
            "field": "template", "operator": "contains", "value": "templates"}}, countOnly=True, sortField="template")
        self.assertEqual(("group", False), (result["operation"], result["requiresFilter"]))
        self.assertIsNone(result.get("filters"))

    def test_other_conditions_stay_beside_the_template_breakdown(self):
        tag = {"tag": "تم القبول", "operator": "has_tag"}
        # The tag is in the question: one the question does not state is dropped (condition_check, 2026-12-30).
        result = plan("كم عدد الوثائق اللي عليها وسم تم القبول حسب القالب؟", {"requiresFilter": True, "filters": {"logic": "and", "conditions": [
            {"field": "template", "operator": "contains", "value": "templates"}, tag]}}, countOnly=True)
        self.assertEqual(tag, {k: v for k, v in result["filters"].items() if v is not None})

    def test_count_greater_than_zero_on_a_missing_metric_is_dropped(self):
        # Live 2026-12-06: first plan for «حسب القالب» was rejected for having metric 1 with one metric.
        response = {"reports": [{"operation": "group", "title": "عدد الوثائق حسب القالب", "selection": {"requiresFilter": False},
                                 "groupFields": [{"field": "template", "bucket": None}],
                                 "metrics": [{"function": "count", "field": "entryId"}], "sortField": "template",
                                 "sortDirection": "asc", "having": {"metric": 1, "operator": "greater_than", "value": 0}}]}
        result = route("كم عدد الوثائق حسب القالب؟", response)["reports"]
        self.assertEqual(1, len(result))
        self.assertIsNone(result[0].get("having"))

    def test_repeated_content_reports_become_one_breakdown(self):
        # Live 2026-12-06: «كل شهر» came back as six text-content searches; content search needs Postgres.
        reports = [{"operation": "search", "title": "عدد الوثائق المنشأة كل شهر", "selection": {"requiresFilter": False},
                    "content": True, "contentMode": mode} for mode in ("summary", "search", "search")]
        result = route("كم عدد الوثائق التي أنشئت في كل شهر؟", {"reports": reports})["reports"]
        self.assertEqual(1, len(result))
        self.assertEqual(("group", False), (result[0]["operation"], result[0]["content"]))
        self.assertEqual([{"field": "created", "bucket": "month"}], result[0]["groupFields"])

    def test_an_unnamed_template_does_not_split_the_breakdown(self):
        # Since 2026-12-21 a template a new question never writes is dropped (live: «لسه تحت الإجراء من أكتر من شهر؟»
        # came back with «القرار» and Laserfiche failed), so both guesses are one scope and become the breakdown.
        reports = [{"operation": "search", "title": "قرارات", "selection": {"requiresFilter": True, "template": "القرار"}},
                   {"operation": "search", "title": "الكل", "selection": {"requiresFilter": False}}]
        result = route("كم عدد الوثائق التي أنشئت في كل شهر؟", {"reports": reports})["reports"]
        self.assertEqual(["group"], [r["operation"] for r in result])
        self.assertIsNone(result[0].get("template"))


class ExtraConditionTests(unittest.TestCase):
    def test_tags_the_question_never_writes_are_dropped(self):
        for question, planned, kept in (
                ("هات الوثائق اللي عليها وسم متأخرة", ["متأخرة (2)", "متأخرة"], "متأخرة"),
                ("الملفات اللي التاج بتاعها تم الاعتماد", ["تم القبول", "تم الإعتماد"], "تم الإعتماد")):
            filters = {"logic": "and", "conditions": [{"tag": tag, "operator": "has_tag"} for tag in planned]}
            grounded = ground_catalog_scope({"operation": "search", "template": None, "name": None, "requiresFilter": True,
                                             "filters": filters}, question, CATALOG)
            with self.subTest(question=question):
                self.assertEqual({"tag": kept, "operator": "has_tag"}, grounded["filters"])

    def test_a_named_template_drops_another_planned_template(self):
        planned = {"operation": "search", "template": "وثيقة شراء", "name": None, "requiresFilter": True, "filters": {
            "logic": "and", "conditions": [{"field": "template", "operator": "equals", "value": "PO_System_Templete"},
                                           {"tag": "تم القبول", "operator": "not_tag"}]}}
        grounded = ground_catalog_scope(planned, "وثائق قالب وثيقة شراء اللي مش عليها وسم تم القبول", CATALOG)
        self.assertEqual(("وثيقة شراء", {"tag": "تم القبول", "operator": "not_tag"}), (grounded["template"], grounded["filters"]))

    def test_invented_ids_are_dropped_and_written_ids_kept(self):
        result = plan("وثائق قالب القرار", {"requiresFilter": True, "template": "القرار", "entryIds": [10001, 10002]})
        self.assertEqual(("القرار", []), (result["template"], result.get("entryIds", [])))
        result = plan("هل الوثيقة 618 موجودة", {"requiresFilter": True, "entryIds": [618, 619]})
        self.assertEqual([618], result["entryIds"])
        result = plan("نعم", {"requiresFilter": True, "entryIds": [77]}, history=[{"role": "user", "text": "الوثيقة 77"}])
        self.assertEqual([77], result["entryIds"])

    def test_template_name_is_no_folder(self):
        result = plan("وثائق قالب نشر الوثائق اللي عليها وسم تم القبول واتعملت في أكتوبر 2026",
                      {"requiresFilter": True, "template": "نشر الوثائق", "folder": {"name": "نشر الوثائق"},
                       "filters": {"tag": "تم القبول", "operator": "has_tag"}})
        self.assertIsNone(result.get("folderName"))
        self.assertEqual("نشر الوثائق", result["template"])
        self.assertEqual({"logic": "and", "conditions": [{"tag": "تم القبول", "operator": "has_tag"}, OCTOBER]}, clean(result["filters"]))


class SecondRoundTests(unittest.TestCase):
    """The gaps left after the first round (2026-12-06 run)."""
    TODAY = {"field": "created", "operator": "between", "value": "2026-10-29", "upper": "2026-10-29"}

    def test_a_date_no_question_word_asks_for_is_dropped(self):
        self.assertIsNone(without_unasked_dates(self.TODAY, "اعطيني تقرير عن جميع الوثائق الموجودة في مجلد الوارد"))
        for question in ("الوثائق اللي اتعملت امبارح في مجلد الوارد", "الوثائق الجديدة في مجلد الوارد",
                         "documents created in October", "الوثائق في مجلد الوارد 2026"):
            with self.subTest(question=question):
                self.assertIs(self.TODAY, without_unasked_dates(self.TODAY, question))
        due = {"field": "Date", "operator": "less_than", "relative": {"unit": "day", "offset": 0}}
        self.assertIs(due, without_unasked_dates(due, "العقود المنتهية"))

    def test_folder_questions_lose_invented_template_and_date(self):
        result = plan("الوثائق في مجلد الوارد", {"requiresFilter": True, "folder": {"name": "الوارد"}, "template": "مجلد الوارد",
                                                  "filters": {"field": "template", "operator": "equals", "value": "مجلد الوارد"}})
        self.assertEqual(("الوارد", None, None), (result["folderName"], result.get("template"), result.get("filters")))
        result = plan("اعطيني تقرير عن جميع الوثائق الموجودة في مجلد الوارد",
                      {"requiresFilter": True, "folder": {"name": "الوارد"}, "filters": self.TODAY})
        self.assertEqual(("الوارد", None), (result["folderName"], result.get("filters")))

    def test_a_plain_folder_question_is_listed_not_clarified(self):
        clarify = {"reports": [{"operation": "clarify", "title": "تحديد المقصود", "selection": {"requiresFilter": False}}],
                   "clarification": "هل تقصد مجلد الوارد؟"}
        response = route("الوثائق في مجلد الواردة", clarify)
        self.assertEqual(("search", "الواردة"), (response["reports"][0]["operation"], response["reports"][0]["folderName"]))
        self.assertIsNone(response.get("clarification"))
        result = route("list the subfolders of folder طلبات قيد الاعتماد", clarify)["reports"][0]
        self.assertEqual(("folders", "طلبات قيد الاعتماد"), (result["operation"], result["folderName"]))
        self.assertEqual("clarify", route("الوثائق في مجلد الوارد اللي حالتها غريبة", clarify)["reports"][0]["operation"])

    def test_quoted_choice_of_a_named_field(self):
        result = plan("وثائق أُنشئت في الأسبوع الماضي وحالة الأرشفة فيها «نعم»", {"requiresFilter": True, "filters": {
            "field": "created", "operator": "date_after", "relative": {"unit": "week", "offset": -1}}})
        self.assertIn({"field": "هل تريد ارشفة الوثيقة؟", "operator": "equals", "value": "نعم"}, clean(result["filters"]["conditions"]))

    def test_duplicate_reports_are_one_and_keep_the_breakdown(self):
        same = {"operation": "search", "title": "عدد", "selection": {"requiresFilter": False}}
        response = route("how many documents per template?", {"reports": [same, {**same, "title": "عدد الوثائق"}]})
        self.assertEqual(["group"], [report["operation"] for report in response["reports"]])

    def test_questions_about_fields_or_templates_get_their_definitions(self):
        for question, operation in (("ما الحقول والقوالب المتاحة للبحث؟", "schema"), ("أي قوالب متاحة عندنا؟", "templates"),
                                    ("اعرض كل الوثائق والحقول بتاعتها", "search")):
            with self.subTest(question=question):
                self.assertEqual(operation, plan(question, {"requiresFilter": False})["operation"])


class ThirdRoundTests(unittest.TestCase):
    """The gaps left after the second round (2026-12-06 run)."""
    LAST_WEEK = {"logic": "and", "conditions": [
        {"field": "created", "operator": "from_period", "period": {"year": 2026, "month": 10, "day": 18}},
        {"field": "created", "operator": "before_period", "period": {"year": 2026, "month": 10, "day": 25}}]}

    def test_a_lettered_reply_keeps_the_quoted_choice_of_its_option(self):
        history = [{"role": "user", "text": "ماهي الوثائق اللتي تم ارشفتها في الاسبوع الماضي؟"},
                   {"role": "assistant", "kind": "clarification",
                    "text": "لا يوجد حقل «تاريخ الأرشفة» في المستودع. هل تقصد: (أ) وثائق **أُنشئت** في الأسبوع الماضي وحالة الأرشفة "
                            "فيها «نعم»، أم (ب) وثائق **عُدِّلت** (آخر تعديل) في الأسبوع الماضي وحالة الأرشفة فيها «نعم»؟",
                    "clarificationQuestion": "ماهي الوثائق اللتي تم أرشفةها في الاسبوع الماضي؟"}]
        result = plan("أ", {"requiresFilter": True, "filters": self.LAST_WEEK}, history)
        self.assertIn({"field": "هل تريد ارشفة الوثيقة؟", "operator": "equals", "value": "نعم"}, clean(result["filters"]["conditions"]))

    def test_a_total_question_is_the_count_card(self):
        for question in ("كم عدد الوثائق في المستودع؟", "How many documents are in the repository?", "اعطيني عدد الوثائق المؤرشفة"):
            with self.subTest(question=question):
                result = plan(question, {"requiresFilter": False})
                self.assertEqual((True, "count"), (result["countOnly"], result["resultType"]))
        self.assertFalse(plan("اعرض الوثائق في المستودع", {"requiresFilter": False})["countOnly"])
        for question in ("كم وثيقة في مجلد الوارد واعرضها", "الوثائق اللي اتعملت من كم يوم", "الوثائق اللي عدد صفحاتها أكبر من 10",
                         "عدد صفحات الوثيقة 618", "how many documents per template and list them", "كم عدد الوثائق مرتبة حسب التاريخ"):
            with self.subTest(question=question):
                self.assertFalse(count_only_question(question))

    def test_the_folder_written_as_a_file_name_is_dropped(self):
        for value in ("مجلد الوارد", "الوارد", "فولدر الوارد"):
            with self.subTest(value=value):
                result = plan("اعطيني تقرير عن جميع الوثائق الموجودة في مجلد الوارد", {"requiresFilter": True, "folder": {"name": "الوارد"},
                              "filters": {"field": "name", "operator": "equals", "value": value}})
                self.assertEqual(("الوارد", None), (result["folderName"], result.get("filters")))

    def test_an_entry_id_condition_on_an_unwritten_number_is_dropped(self):
        rejected = {"tag": "تم الرفض", "operator": "not_tag"}
        for invented in ("10001", "0"):
            with self.subTest(invented=invented):
                result = plan("الوثائق اللي مش عليها وسم تم الرفض", {"requiresFilter": True, "filters": {"logic": "and", "conditions": [
                    {"field": "entryId", "operator": "not_equals", "value": invented}, rejected]}})
                self.assertEqual(rejected, clean(result["filters"]))
        written = {"field": "entryId", "operator": "greater_than", "value": "618"}
        result = plan("الوثائق اللي رقمها أكبر من 618", {"requiresFilter": True, "filters": written})
        self.assertEqual(written, clean(result["filters"]))

    def test_a_new_question_called_a_reply_is_planned_as_new(self):
        reply = {"contextMode": "clarification_reply", "reports": [{"operation": "folders", "title": "المجلدات",
                 "selection": {"requiresFilter": True, "folder": {"name": "طلبات قيد الاعتماد"}}}]}
        result = route("list the subfolders of folder طلبات قيد الاعتماد", reply)["reports"][0]
        self.assertEqual(("folders", "طلبات قيد الاعتماد"), (result["operation"], result["folderName"]))


if __name__ == "__main__":
    unittest.main()
