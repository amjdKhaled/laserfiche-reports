"""The two live answers of 2026-12-30 that listed all 29 archived documents for «ال pdf … في شهر 9», and their family.

The model's plans below are the ones from the live trace. No test needs the model to be right: the month, the date
field and the file type are applied in code, and a condition that cannot be applied stops the answer.
"""
import json
import unittest

from file_type_grounding import file_types, ground_file_types
from month_grounding import month_span, states_period
from server import plan_reports, system_verified
from test_archive_questions import ARCHIVED, clean, conditions
from test_graph import FakeModel

TODAY = "2026-12-30"
PROPERTIES = ["entryId", "name", "created", "modified", "template", "creator", "pageCount"]
FIELDS = [{"name": "هل تريد ارشفة الوثيقة؟", "fieldType": "List", "listValues": ["نعم", "لا"]},
          {"name": "Date", "fieldType": "Date"}, {"name": "تاريخ المعاملة", "fieldType": "Date"},
          {"name": "تاريخ الانتهاء", "fieldType": "Date"}]
SEPTEMBER = {"year": 2026, "month": 9}
PDF = {"field": "extension", "operator": "equals", "value": "pdf"}
LIVE = "ما هي الوثائق ال pdf اللتي تم ارشفتها في شهر 9"


def route(question, filters=None, file_types=True, today=TODAY, history=(), **report):
    catalog = {"templates": [], "tags": [], "fields": FIELDS, "entryProperties": PROPERTIES + (["extension"] if file_types else [])}
    selection = {"requiresFilter": bool(filters), **({"filters": filters} if filters else {}), **report.pop("selection", {})}
    reply = {"reports": [{"operation": "search", "title": "تقرير", "selection": selection, **report}], "contextMode": "current"}
    model = FakeModel([json.dumps(reply, ensure_ascii=False)] * 2)
    return plan_reports(model, {"question": question, "catalog": catalog, "today": today, "history": list(history)})


def leaves(result):
    found = []
    for item in conditions(result["reports"][0]) if result["reports"][0]["filters"] else []:
        found += item["conditions"] if item.get("logic") == "and" else [item]
    return found


def month(field, operator="in_period", period=SEPTEMBER):
    return {"field": field, "operator": operator, "period": period}


class SeveralPeriodsTests(unittest.TestCase):
    """The owner's three questions of 2026-12-31: «اليوم وأمس» searched one day, «2024 أو 2025» no date, «لين» a wrong range."""
    TODAY = "2026-12-31"

    def spans(self, question):
        return month_span(question, self.TODAY)

    def test_days_side_by_side_are_either_day(self):
        today, yesterday = {"year": 2026, "month": 12, "day": 31}, {"year": 2026, "month": 12, "day": 30}
        self.assertEqual([("in_period", today), ("in_period", yesterday)], self.spans("وثائق اليوم وأمس"))
        self.assertEqual([("in_period", yesterday), ("in_period", today)], self.spans("كم وثيقة انضافت أمس أو اليوم؟"))
        self.assertEqual([("in_period", yesterday), ("in_period", {"year": 2026, "month": 12, "day": 29})], self.spans("وثائق أمس وقبل أمس"))
        self.assertEqual([("in_period", {"year": 2026, "month": 12}), ("in_period", {"year": 2026, "month": 11})], self.spans("كم وثيقة هالشهر والشهر الماضي؟"))

    def test_years_side_by_side_are_either_year(self):
        either = [("in_period", {"year": 2024}), ("in_period", {"year": 2025})]
        for question in ("وثائق سنة 2024 أو 2025", "كم وثيقة في 2024 و2025؟", "وثائق 2024 و 2025", "القرارات في 2024 أو 2025"):
            with self.subTest(question):
                self.assertEqual(either, self.spans(question))
        between = [("from_period", {"year": 2022}), ("through_period", {"year": 2025})]
        for question in ("وثائق من 2022 لين 2025", "وثائق من سنة 2022 إلى 2025", "وثائق بين 2022 و2025"):
            with self.subTest(question):
                self.assertEqual(between, self.spans(question))

    def test_leen_is_until(self):
        for question in ("الوثائق اللي انضافت من شهر 3 لين شهر 5", "كم وثيقة من مارس لين مايو؟", "الوثائق السرية من مارس لين مايو 2026"):
            with self.subTest(question):
                self.assertEqual([("from_period", {"year": 2026, "month": 3}), ("through_period", {"year": 2026, "month": 5})], self.spans(question))

    def test_what_is_no_choice_of_periods(self):
        for question in ("قارن بين اليوم وأمس", "قارن بين 2024 و2025", "المعاملة 2024 و 2025", "الطلب رقم 2024 و 2025", "وثائق ما عدا 2024 و2025",
                         "وثائق قبل 2024 و2025", "وثائق من أمس لليوم", "كم وثيقة اليوم؟", "وثائق سنة 2026", "وثائق هالأسبوع والأسبوع الماضي"):
            with self.subTest(question):
                self.assertIsNone(self.spans(question))


class LiveQuestionTests(unittest.TestCase):
    def assert_same(self, expected, result):
        self.assertCountEqual([json.dumps(e, ensure_ascii=False, sort_keys=True) for e in expected],
                              [json.dumps(e, ensure_ascii=False, sort_keys=True) for e in leaves(result)])

    def test_month_planned_on_an_unrelated_date_field(self):
        guess = {"field": "Date", "operator": "between", "value": "2026-09-01", "upper": "2026-09-30"}
        result = route(LIVE, {"logic": "and", "conditions": [ARCHIVED, guess]})
        self.assert_same([ARCHIVED, month("modified"), PDF], result)

    def test_month_and_file_type_missing_from_the_plan(self):
        result = route(LIVE + " من هذه السنة", ARCHIVED, selection={"entryIds": list(range(1900, 1950))})
        self.assertEqual([], result["reports"][0]["entryIds"])
        self.assert_same([ARCHIVED, month("modified"), PDF], result)

    def test_site_without_the_file_type_property_asks_instead_of_listing_everything(self):
        result = route(LIVE, ARCHIVED, file_types=False)
        self.assertEqual("clarify", result["reports"][0]["operation"])
        self.assertIn("PDF", result["clarification"])

    def test_count_and_breakdown_keep_the_month(self):
        self.assertIn(month("modified"), leaves(route("كم وثيقة اتأرشفت في شهر 9؟", ARCHIVED, countOnly=True)))

    def test_no_date_word_means_created(self):
        self.assert_same([month("created")], route("اعرض وثائق شهر 9"))

    def test_modified_word_wins(self):
        self.assert_same([month("modified")], route("الوثائق اللي اتعدلت في شهر 9", month("created")))

    def test_custom_date_the_question_means_is_kept(self):
        self.assert_same([month("تاريخ المعاملة")], route("المعاملات في شهر 9", month("تاريخ المعاملة")))
        self.assert_same([month("تاريخ الانتهاء")], route("الوثائق اللي بتنتهي في شهر 9", month("تاريخ الانتهاء")))

    def test_range_replaces_a_wrong_range(self):
        result = route("الوثائق المؤرشفة من شهر 6 لشهر 9", {"logic": "and", "conditions": [ARCHIVED, month("modified")]})
        self.assert_same([ARCHIVED, month("modified", "from_period", {"year": 2026, "month": 6}), month("modified", "through_period")], result)


class LostPeriodTests(unittest.TestCase):
    def test_uncertain_months_never_run_without_a_date(self):
        for question in ("قارن الوثائق المؤرشفة بين شهر 6 وشهر 9", "الوثائق المؤرشفة بداية شهر 9", "الوثائق اللي مش في شهر 9",
                         "الوثائق اللي بتنتهي في شهر 9"):
            with self.subTest(question=question):
                result = route(question)
                self.assertEqual("clarify", result["reports"][0]["operation"])
                self.assertIn("الفترة", result["clarification"])

    def test_two_months_are_alternatives(self):
        both = {"logic": "or", "conditions": [month("modified"), month("modified", period={"year": 2026, "month": 11})]}
        for question in ("الوثائق المؤرشفة في شهر 9 وشهر 11", "الوثائق المؤرشفة في سبتمبر أو نوفمبر"):
            report = route(question, ARCHIVED)["reports"][0]
            self.assertEqual("and", report["filters"]["logic"])
            self.assertCountEqual([str(ARCHIVED), str(both)], [str(c) for c in clean(report["filters"])["conditions"]], question)

    def test_two_months_planned_by_the_model_are_kept(self):
        both = {"logic": "or", "conditions": [month("modified"), month("modified", period={"year": 2026, "month": 11})]}
        report = route("الوثائق المؤرشفة في شهر 9 وشهر 11", {"logic": "and", "conditions": [ARCHIVED, both]})["reports"][0]
        self.assertIn(both, clean(report["filters"])["conditions"])

    def test_month_in_a_name_or_folder_is_not_a_period(self):
        report = route("الوثائق اللي في مجلد تقارير سبتمبر", selection={"requiresFilter": True, "folder": {"name": "تقارير سبتمبر"}})["reports"][0]
        self.assertEqual("search", report["operation"])
        self.assertIsNone(report["filters"])

    def test_questions_without_a_time_are_untouched(self):
        for question in ("كم عدد الوثائق؟", "الوثائق المؤرشفة", "كم وثيقة اتأرشفت في كل شهر"):
            self.assertNotEqual("clarify", route(question, ARCHIVED)["reports"][0]["operation"], question)


class MonthSpanTests(unittest.TestCase):
    def check(self, question, *expected, today=TODAY):
        self.assertEqual(list(expected) or None, month_span(question, today), question)

    def test_ways_to_write_one_month(self):
        for question in ("في شهر 9", "في شهر ٩", "شهر تسعة", "في سبتمبر", "بسبتمبر", "شهر سبتمبر من هذه السنة", "شهر 9 2026",
                         "شهر 9 السنة دي", "في 9/2026", "in September", "شهر 9 هذي السنة"):
            self.check(question, ("in_period", SEPTEMBER))

    def test_year(self):
        self.check("شهر 9 السنة اللي فاتت", ("in_period", {"year": 2025, "month": 9}))
        self.check("في سبتمبر 2024", ("in_period", {"year": 2024, "month": 9}))
        # Not started yet this year: the latest one.
        self.check("في شهر 9", ("in_period", SEPTEMBER), today="2027-02-03")

    def test_ranges_and_quarters(self):
        june, september = ("from_period", {"year": 2026, "month": 6}), ("through_period", SEPTEMBER)
        for question in ("من شهر 6 لشهر 9", "من شهر 6 الى 9", "بين شهر 6 و 9", "من يونيو حتى سبتمبر", "from June to September"):
            self.check(question, june, september)
        self.check("الربع الثالث", ("from_period", {"year": 2026, "month": 7}), september)
        self.check("من شهر 11 لشهر 2", ("from_period", {"year": 2025, "month": 11}), ("through_period", {"year": 2026, "month": 2}))

    def test_month_lists_lose_no_month(self):
        october = ("in_period", {"year": 2026, "month": 10})
        for question in ("في شهر 9 و 10", "في شهري 9 و10", "في شهري سبتمبر وأكتوبر", "شهر 9، 10", "شهر 9 أو 10 من هذه السنة"):
            self.check(question, ("in_period", SEPTEMBER), october)
        self.check("قارن بين شهر 6 وشهر 9")

    def test_open_periods_and_days(self):
        self.check("قبل شهر 9", ("before_period", SEPTEMBER))
        self.check("بعد شهر 9", ("after_period", SEPTEMBER))
        self.check("من شهر 9 لحد دلوقتي", ("from_period", SEPTEMBER))
        self.check("يوم 15 من شهر 9", ("in_period", {**SEPTEMBER, "day": 15}))

    def test_durations_hijri_and_verbs_are_not_months(self):
        for question in ("من أكتر من شهر", "أكثر من شهر واحد", "في كل شهر", "شهر 9 1448", "في شهر رمضان", "documents that may be archived", "من 9 شهور"):
            self.check(question)
        self.assertFalse(states_period("كم وثيقة في كل شهر", TODAY))

    def test_reviewer_is_told_the_dates_are_fixed(self):
        verified, dates = system_verified(LIVE, TODAY, {"fields": FIELDS, "entryProperties": PROPERTIES + ["extension"]})
        self.assertTrue(dates)
        self.assertTrue(any("PDF" in line for line in verified))


class FileTypeTests(unittest.TestCase):
    def test_names(self):
        for question, label in (("الوثائق الPDF", "PDF"), ("كم ملف بي دي إف؟", "PDF"), ("ملفات وورد", "Word"), ("ملفات اكسل", "Excel")):
            self.assertEqual([label], [t[0] for t in file_types(question)], question)
        for question in ("ملف اسمه report.pdf", "الوثائق اللي ورد فيها اسم", "الوثائق الواردة", "documents with the word contract"):
            self.assertEqual([], file_types(question), question)

    def test_conditions(self):
        self.assertEqual({"field": "extension", "operator": "not_equals", "value": "pdf"}, ground_file_types(None, "كم وثيقة مش pdf؟"))
        word = ground_file_types(None, "ملفات وورد")
        self.assertEqual(("or", ["doc", "docx"]), (word["logic"], [c["value"] for c in word["conditions"]]))
        self.assertEqual(PDF, ground_file_types({"field": "name", "operator": "contains", "value": "PDF"}, "الوثائق ال pdf"))
        # A follow-up that does not repeat the type keeps the planned one, written as the site accepts it.
        self.assertEqual(PDF, ground_file_types({"field": "extension", "operator": "contains", "value": ".PDF"}, "كم عددهم؟"))


if __name__ == "__main__":
    unittest.main()
