"""Values documents actually carry (usedValues, read by the site) ground questions the template list cannot (N9, 2026-12-20).

The owner's Laserfiche checks the same day: «التصنيف الرئيسي للوثيقة*» = «وثائق الإسكان» 5 documents, «الوثائق المحاسبية» 0
live; «نوع الوثيقة*» (a text field filled by a workflow) = «الوثائق والمحفوظات الادارية» 19.
"""
import json
import unittest

from server import plan_reports
from test_graph import FakeModel

CATALOG = {"templates": ["المركز الوطني للوثائق و المحفوظات"], "tags": [], "fields": [
    {"name": "التصنيف الرئيسي للوثيقة*", "fieldType": "List", "listValues": ["test 1", "test 2", "Ibrahem Two"],
     "usedValues": ["وثائق الإسكان", "وثائق الموارد البشرية", "وثائق إدارة مركز الإستشارات الفنية"]},
    {"name": "التصنيف الفرعي للوثيقة*", "fieldType": "List", "listValues": ["test 2", "تجربه"],
     "usedValues": ["وثائق الإسكان", "إدارة مركز الإستشارات الفنية"]},
    {"name": "نوع الوثيقة*", "fieldType": "String",
     "usedValues": ["الوثائق والمحفوظات الادارية", "الوثائق والمحفوظات التخصصية", "الوثائق والمحفوظات المالية"]},
]}


def route(question, catalog=CATALOG):
    planned = {"operation": "search", "title": "تقرير", "selection": {"requiresFilter": False}, "countOnly": True}
    model = FakeModel([json.dumps({"reports": [planned], "contextMode": "current"}, ensure_ascii=False)] * 2)
    report = plan_reports(model, {"question": question, "catalog": catalog, "today": "2026-12-20", "history": []})["reports"][0]
    return report, json.loads(model.calls[0][1].content)


def leaves(node):
    if not node:
        return []
    node = {k: v for k, v in node.items() if v is not None}
    return [leaf for child in node["conditions"] for leaf in leaves(child)] if node.get("conditions") else [node]


class UsedValueTests(unittest.TestCase):
    def test_dynamic_list_value_grounds_on_every_field_that_carries_it(self):
        report, _ = route("كم وثيقة من وثائق الإسكان؟")
        self.assertCountEqual([{"field": "التصنيف الرئيسي للوثيقة*", "operator": "equals", "value": "وثائق الإسكان"},
                               {"field": "التصنيف الفرعي للوثيقة*", "operator": "equals", "value": "وثائق الإسكان"}],
                              leaves(report["filters"]))

    def test_text_field_filled_by_a_workflow(self):
        report, _ = route("كم وثيقة نوعها الوثائق والمحفوظات الادارية")
        self.assertEqual([{"field": "نوع الوثيقة*", "operator": "equals", "value": "الوثائق والمحفوظات الادارية"}],
                         leaves(report["filters"]))

    def test_the_planner_sees_used_values_instead_of_test_values(self):
        _, sent = route("كم وثيقة من وثائق الإسكان؟")
        choices = sent["catalog"]["listChoices"]
        self.assertIn("وثائق الإسكان", choices["التصنيف الرئيسي للوثيقة*"])
        self.assertNotIn("test 2", choices["التصنيف الرئيسي للوثيقة*"])
        self.assertIn("نوع الوثيقة*", choices)

    def test_without_used_values_the_template_list_still_counts(self):
        catalog = {**CATALOG, "fields": [{"name": "حالة الوثيقة", "fieldType": "List", "listValues": ["جاهز للاتلاف", "نشط"]}]}
        report, sent = route("كم وثيقة جاهزة للإتلاف؟", catalog)
        self.assertEqual([{"field": "حالة الوثيقة", "operator": "equals", "value": "جاهز للاتلاف"}], leaves(report["filters"]))
        self.assertEqual(["جاهز للاتلاف", "نشط"], sent["catalog"]["listChoices"]["حالة الوثيقة"])

    def test_spelling_keeps_used_words(self):
        report, sent = route("كم وثيقة من وثائق الإستشارات الفنية")
        self.assertIn("الإستشارات", sent["question"])


if __name__ == "__main__":
    unittest.main()
