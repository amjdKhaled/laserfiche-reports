"""The stated page count, the whole-year bound and the answer the code can give by itself (2026-12-30)."""
import json
import unittest

from calendar_grounding import through_year, written_date_field
from order_grounding import stated_order, stated_page_order
from page_grounding import ground_pages, page_condition
from test_condition_check import ask, leaf, report


class PageConditionTests(unittest.TestCase):
    def test_every_way_to_say_a_page_count(self):
        for question, operator, value in (
                ("وثائق قالب القرار اللي أقل من 3 صفحات", "less_than", "3"), ("كم وثيقة أكثر من ١٠ صفحات؟", "greater_than", "10"),
                ("الوثائق اللي عدد صفحاتها أكثر من 5", "greater_than", "5"), ("الوثائق اللي صفحاتها ست أو أكثر", "greater_or_equal", "6"),
                ("وثائق لا تقل عن 4 صفحات", "greater_or_equal", "4"), ("وثائق لا تزيد عن 4 صفحات", "less_or_equal", "4"),
                ("وثائق فيها 12 صفحة", "equals", "12"), ("وثائق أكثر من صفحة", "greater_than", "1"), ("أقل من خمس صفحات", "less_than", "5"),
                ("documents with more than 20 pages", "greater_than", "20"), ("وثائق 7 صفحات على الأقل", "greater_or_equal", "7")):
            with self.subTest(question=question):
                self.assertEqual({"field": "pageCount", "operator": operator, "value": value}, page_condition(question))

    def test_a_range(self):
        self.assertEqual({"field": "pageCount", "operator": "between", "value": "5", "upper": "10"}, page_condition("وثائق بين 5 و 10 صفحات"))

    def test_what_is_no_page_count(self):
        for question in ("وش مكتوب في الصفحة 3 من الوثيقة 618؟", "أكثر الوثائق صفحات", "عدد الوثائق حسب عدد الصفحات", "آخر 5 وثائق",
                         "ملخص أول 3 صفحات", "مجموع الصفحات", "أكثر من 3 وثائق"):
            with self.subTest(question=question):
                self.assertIsNone(page_condition(question))

    def test_the_stated_count_replaces_the_planned_one_only(self):
        question = "الوثائق عالية الأولوية اللي أقل من 3 صفحات"
        planned = {"logic": "and", "conditions": [leaf("الأولوية", "عالية"), leaf("pageCount", "3")]}
        self.assertEqual([leaf("الأولوية", "عالية"), leaf("pageCount", "3", "less_than")], ground_pages(planned, question)["conditions"])
        either = {"logic": "or", "conditions": [leaf("الأولوية", "عالية"), leaf("pageCount", "3", "less_than")]}
        self.assertIs(either, ground_pages(either, question))

    def test_the_number_is_no_document_id(self):
        # Live model, both drafts: no condition, then the document with ID 3.
        result, calls = ask("وثائق قالب القرار اللي أقل من 3 صفحات", report(template="القرار", entryIds=[3]))
        self.assertEqual(1, calls)
        self.assertEqual(("القرار", "less_than"), (result["reports"][0]["template"], result["reports"][0]["filters"]["operator"]))
        self.assertFalse(result["reports"][0].get("entryIds"))


class ThroughYearTests(unittest.TestCase):
    FIELDS = {"created", "أجل الحفظ"}

    def test_the_last_day_of_the_year_counts(self):
        for question in ("الوثائق اللي حفظها لغاية 2037", "حتى نهاية 2037", "until 2037"):
            for value in ("2037-12-31", "2037-01-01"):
                with self.subTest(question=question, value=value):
                    self.assertEqual({"field": "أجل الحفظ", "operator": "through_period", "period": {"year": 2037}},
                                     through_year(leaf("أجل الحفظ", value, "less_than"), question, self.FIELDS))

    def test_before_a_year_or_a_day_is_left_alone(self):
        for question, node in (("لغاية 2037", leaf("أجل الحفظ", "2038-01-01", "less_than")), ("قبل 2037", leaf("أجل الحفظ", "2037-01-01", "less_than")),
                               ("لغاية 2037/6/30", leaf("أجل الحفظ", "2037-07-01", "less_than")),
                               ("لغاية 2037", leaf("أجل الحفظ", "2030-01-01", "greater_or_equal")),
                               ("لغاية 2037", leaf("الاسم", "2037-12-31", "less_than"))):
            with self.subTest(question=question):
                self.assertIs(node, through_year(node, question, self.FIELDS))


class WrittenDateFieldTests(unittest.TestCase):
    FIELDS = {"created", "modified", "تاريخ بداية الإجازة", "Start Date", "تاريخ اليوم", "التاريخ", "تاريخ المعاملة - م*", "تاريخ القرار"}

    def test_a_field_written_in_full_takes_the_period(self):
        for question, field in (("طلبات الإجازة اللي تاريخ بداية الإجازة فيها في أكتوبر 2026", "تاريخ بداية الإجازة"),
                                ("الوثائق بتاريخ المعاملة 30/12/2026", "تاريخ المعاملة - م*")):
            with self.subTest(question=question):
                self.assertEqual(field, written_date_field(question, self.FIELDS))

    def test_ordinary_date_words_name_no_field(self):
        for question in ("الوثائق بتاريخ اليوم", "التاريخ في أكتوبر", "الوثائق المنشأة في أكتوبر", "وثائق قالب القرار في أكتوبر"):
            with self.subTest(question=question):
                self.assertIsNone(written_date_field(question, self.FIELDS))


CLARIFY = {"operation": "clarify", "title": "توضيح", "selection": {"requiresFilter": False}}


class OrderTests(unittest.TestCase):
    def test_the_stated_order_and_number(self):
        for question, sort, limit in (
                ("آخر 5 وثائق انضافت", "creationTime desc", 5), ("وش آخر وثيقة اتعدلت؟", "lastModifiedTime desc", 1),
                ("أقدم 3 وثائق في المستودع", "creationTime asc", 3), ("أحدث الوثائق", "creationTime desc", None),
                ("آخر خمس معاملات", "creationTime desc", 5), ("الوثائق مرتبة من الأقدم للأحدث", "creationTime asc", None),
                ("latest 5 documents", "creationTime desc", 5)):
            with self.subTest(question=question):
                self.assertEqual({"sort": sort, "limit": limit}, stated_order(question))

    def test_one_or_two_pages_in_words(self):
        for question, operator, value in (("كم وثيقة من صفحة وحدة؟", "equals", "1"), ("الوثائق اللي من صفحتين", "equals", "2"), ("أكثر من صفحة وحدة", "greater_than", "1")):
            with self.subTest(question=question):
                self.assertEqual({"field": "pageCount", "operator": operator, "value": value}, page_condition(question))
        self.assertIsNone(page_condition("أول صفحة واحدة"))

    def test_the_most_pages_is_an_order_of_pages(self):
        for question, direction, limit in (("وش الوثيقة اللي فيها أكثر صفحات؟", "desc", 1), ("أكثر 5 وثائق في عدد الصفحات", "desc", 5),
                                           ("أكثر الوثائق صفحات", "desc", None), ("أقل وثيقة صفحات", "asc", 1)):
            with self.subTest(question=question):
                self.assertEqual({"sortField": "pageCount", "sortDirection": direction, "limit": limit}, stated_page_order(question))
        for question in ("أكثر من 5 صفحات", "عدد الوثائق حسب عدد الصفحات"):
            self.assertIsNone(stated_page_order(question))
        result, _ = ask("وش الوثيقة اللي فيها أكثر صفحات؟", report(requireUnique=True))
        self.assertEqual(("pageCount", "desc", 1), tuple(result["reports"][0][key] for key in ("sortField", "sortDirection", "limit")))

    def test_a_period_or_another_first_is_no_order(self):
        for question in ("الوثائق المنشأة آخر 7 أيام", "وثائق قالب القرار آخر شهر", "أول 3 صفحات من الوثيقة 618", "آخر تعديل للوثيقة 618",
                         "الوثائق اللي انضافت أول أمس", "هات أول ثلاث إضافات جديدة", "كم وثيقة عندنا؟"):
            with self.subTest(question=question):
                self.assertIsNone(stated_order(question))

    def test_plans_without_the_order_are_completed(self):
        # Live model: every document in no order, and three reports of everything.
        for question, drafts, limit, sort in (("آخر 5 وثائق انضافت", report(), 5, "creationTime desc"),
                                              ("أقدم 3 وثائق في المستودع", [report(), report(), report()], 3, "creationTime asc"),
                                              ("وش آخر وثيقة اتعدلت؟", report(requireUnique=True), 1, "lastModifiedTime desc")):
            with self.subTest(question=question):
                result, calls = ask(question, drafts)
                self.assertEqual((1, 1), (calls, len(result["reports"])))
                self.assertEqual((limit, sort, False), tuple(result["reports"][0][key] for key in ("limit", "sort", "allResults")))


class AnsweredByCodeTests(unittest.TestCase):
    def plan(self, question):
        from server import plan_reports
        from test_condition_check import CATALOG, TODAY
        from test_graph import FakeModel
        reply = json.dumps({"reports": [CLARIFY], "clarification": "أي قالب تقصد؟"}, ensure_ascii=False)
        return plan_reports(FakeModel([reply] * 2), {"question": question, "catalog": CATALOG, "today": TODAY, "history": []})

    def test_nothing_is_asked_when_the_question_is_complete(self):
        result = self.plan("وثائق قالب القرار أو التعميم")
        self.assertEqual({"القرار", "التعميم"}, {c["value"] for c in result["reports"][0]["filters"]["conditions"]})
        self.assertEqual("or", result["reports"][0]["filters"]["logic"])

    def test_a_question_with_an_unknown_word_or_order_is_still_asked(self):
        for question in ("وثائق قالب القرار الخاصة بالاستشارات", "أقدم وثائق قالب القرار", "وش تقصد؟"):
            with self.subTest(question=question):
                self.assertEqual("clarify", self.plan(question)["reports"][0]["operation"])

    def test_a_planned_template_that_does_not_exist_is_said(self):
        result, calls = ask("وثائق قالب العقود السنوية", report(leaf("template", "العقود السنوية")))
        self.assertEqual((1, "clarify"), (calls, result["reports"][0]["operation"]))
        self.assertIn("لا يوجد في المستودع قالب باسم العقود السنوية", result["clarification"])


if __name__ == "__main__":
    unittest.main()
