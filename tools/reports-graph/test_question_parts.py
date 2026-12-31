"""Two counts in one question (2026-12-30): each report holds its own conditions."""
import json
import unittest

from question_parts import question_parts
from test_condition_check import CATALOG, STATUS, TODAY, ask, leaf, report

ACCEPTED, REJECTED = "تم قبول المعاملة / Accepted", "رفض المعاملة / Rejected"


class PartsTests(unittest.TestCase):
    def test_each_count_is_a_part(self):
        self.assertEqual(["كم معاملة مقبولة", "كم معاملة مرفوضة"], question_parts("كم معاملة مقبولة وكم معاملة مرفوضة؟", TODAY))
        self.assertEqual(["عدد القرارات", "عدد التعاميم", "عدد وثائق الشراء"], question_parts("عدد القرارات وعدد التعاميم وعدد وثائق الشراء", TODAY))

    def test_what_is_said_once_holds_for_all(self):
        self.assertEqual(["في مجلد الوارد كم معاملة مقبولة", "في مجلد الوارد كم معاملة مرفوضة"],
                         question_parts("في مجلد الوارد كم معاملة مقبولة وكم معاملة مرفوضة؟", TODAY))
        for period in ("هالشهر", "الأسبوع الماضي", "أكتوبر 2026", "اليوم"):
            with self.subTest(period=period):
                parts = question_parts("كم معاملة مقبولة وكم معاملة مرفوضة " + period + "؟", TODAY)
                self.assertEqual(2, len(parts))
                self.assertTrue(parts[0].startswith("كم معاملة مقبولة ") and parts[1].endswith(period), parts)

    def test_one_question_stays_whole(self):
        for question in ("كم وثيقة مقبولة ومؤرشفة؟", "عدد الوثائق حسب القالب وعددها", "الوثائق المقبولة والمرفوضة", "كم وثيقة وكم؟",
                         "ما هي الوثائق المقبولة؟"):
            with self.subTest(question=question):
                self.assertEqual([question], question_parts(question, TODAY))


class PlanTests(unittest.TestCase):
    QUESTION = "كم معاملة مقبولة وكم معاملة مرفوضة؟"

    def values(self, result):
        return [(r["filters"]["field"], r["filters"]["value"]) for r in result["reports"]]

    def test_each_report_keeps_its_own_value(self):
        result, calls = ask(self.QUESTION, [report(leaf(STATUS, ACCEPTED), countOnly=True), report(leaf(STATUS, REJECTED), countOnly=True)])
        self.assertEqual(1, calls)
        self.assertEqual([(STATUS, ACCEPTED), (STATUS, REJECTED)], self.values(result))

    def test_one_report_for_two_counts_is_completed(self):
        # The values the code reads by itself need no second reply; the others are asked for again.
        both = {"logic": "or", "conditions": [leaf("الأولوية", "عالية"), leaf("الأولوية", "منخفضة")]}
        result, calls = ask("كم طلب أولويته عالية وكم طلب أولويته منخفضة؟", report(both, countOnly=True))
        self.assertEqual((1, [("الأولوية", "عالية"), ("الأولوية", "منخفضة")]), (calls, self.values(result)))
        self.assertTrue(all(r["countOnly"] for r in result["reports"]))
        both = {"logic": "or", "conditions": [leaf(STATUS, ACCEPTED), leaf(STATUS, REJECTED)]}
        result, calls = ask(self.QUESTION, report(both, countOnly=True),
                            [report(leaf(STATUS, ACCEPTED), countOnly=True), report(leaf(STATUS, REJECTED), countOnly=True)])
        self.assertEqual((2, [(STATUS, ACCEPTED), (STATUS, REJECTED)]), (calls, self.values(result)))

    def test_the_whole_repository_beside_a_condition(self):
        result, _ = ask("كم وثيقة عندنا وكم وثيقة أولويتها عالية؟", [report(countOnly=True), report(leaf("الأولوية", "عالية"), countOnly=True)])
        self.assertEqual([None, "عالية"], [r["filters"] and r["filters"]["value"] for r in result["reports"]])


if __name__ == "__main__":
    unittest.main()
