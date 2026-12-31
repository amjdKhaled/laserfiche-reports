"""Business terms the repository owner decided on 2026-12-20 (docs/dms-domain-knowledge.md §9, prompt-placement.md N4–N10).

Truth checked against the owner's Laserfiche searches the same day, live documents only: tag «تم التدقيق» 12, audit field
«تم اجراء التدقيق» 0, tag «تم المسح الضوئي» 0, scan field «تحت الاجراء» 40 (the template default), archive field
«تحت الإجراء» 15. The model plans nothing useful here (FakeModel returns a bare search); the glossary decides.
"""
import json
import unittest

from server import plan_reports
from test_graph import FakeModel
from value_grounding import applicable_condition, glossary_conditions, ground_field_values

PENDING = ["تم مسح الوثيقة", "تحت الاجراء"]
CATALOG = {
    "templates": ["المركز الوطني للوثائق و المحفوظات", "فاتورة _ isb", "فاتورة _ isb (2)", "طلبات الإجازة", "طلب اجازة",
                  "طلب ترشيح لدورة تدريبية"],
    "tags": [{"name": "تم التدقيق"}, {"name": "تم المسح الضوئي"}, {"name": "تم نشر الوثيقة"}],
    "fields": [
        {"name": "هل تريد ارشفة الوثيقة؟", "fieldType": "List", "listValues": ["تحت الإجراء", "نعم", "لا"]},
        {"name": "إ جراء فهرسة الوثيقة", "fieldType": "List", "listValues": ["تم فهرسة الوثيقة", "تم رفض فهرسة الوثيقة", "تحت الاجراء"]},
        {"name": "إجراء مسح الوثيقة", "fieldType": "List", "listValues": PENDING},
        {"name": "إجراء تدقيق الوثيقة", "fieldType": "List", "listValues": ["تم اجراء التدقيق", "تم رفض التدقيق", "تحت الاجراء"]},
        {"name": "حالة المعاملة", "fieldType": "List", "listValues": ["قبول / Approved", "رفض / Rejected", "تحت الإجراء / In Progress"]},
        {"name": "السرية", "fieldType": "List", "listValues": ["عامة", "سري", "سري للغاية"]},
        {"name": "مدى سرية الوثيقة", "fieldType": "List", "listValues": ["وثيقة عامة", "وثيقة سرية"]},
        {"name": "حالة الوثيقة", "fieldType": "List", "listValues": ["نشط", "تم الايداع (المركز الوطني)", "جاهز للاتلاف"]},
        {"name": "نوع الوثيقة*", "fieldType": "String"},
    ]}


def route(question, report=None, catalog=CATALOG, today="2026-12-20"):
    planned = {"operation": "search", "title": "تقرير", "selection": {"requiresFilter": False}, "countOnly": True, **(report or {})}
    model = FakeModel([json.dumps({"reports": [planned], "contextMode": "current"}, ensure_ascii=False)] * 2)
    return plan_reports(model, {"question": question, "catalog": catalog, "today": today, "history": []})["reports"][0]


def clean(node):
    if isinstance(node, list):
        return [clean(item) for item in node]
    return {key: clean(value) for key, value in node.items() if value is not None} if isinstance(node, dict) else node


def leaves(node):
    node = clean(node or {})
    if "conditions" in node:
        return [leaf for child in node["conditions"] for leaf in leaves(child)]
    return [node] if node else []


def groups(report):
    """The OR groups of the final filter, each as a list of its leaves."""
    node = clean(report["filters"] or {})
    parts = node["conditions"] if node.get("logic") == "and" else [node]
    return [leaves(part) for part in parts if part.get("logic") == "or"]


AUDIT_TAG = {"tag": "تم التدقيق", "operator": "has_tag"}
AUDIT_FIELD = {"field": "إجراء تدقيق الوثيقة", "operator": "equals", "value": "تم اجراء التدقيق"}
ARCHIVE_PENDING = {"field": "هل تريد ارشفة الوثيقة؟", "operator": "equals", "value": "تحت الإجراء"}


class AuditedScannedIndexedTests(unittest.TestCase):
    def test_audited_is_the_tag_or_the_field(self):
        report = route("كم وثيقة مدققة؟")
        self.assertIn([AUDIT_TAG, AUDIT_FIELD], groups(report))

    def test_audited_replaces_the_models_own_tag_or_field(self):
        # The model's guess (the field alone: 0 documents) must not stay ANDed with the owner's OR.
        report = route("الوثائق اللي اتدققت", {"selection": {"requiresFilter": True, "filters": AUDIT_FIELD}})
        self.assertEqual([[AUDIT_TAG, AUDIT_FIELD]], groups(report))
        self.assertEqual(2, len(leaves(report["filters"])))

    def test_scanned_needs_the_word_optical(self):
        report = route("كم وثيقة ممسوحة ضوئيا؟")
        self.assertIn([{"tag": "تم المسح الضوئي", "operator": "has_tag"},
                       {"field": "إجراء مسح الوثيقة", "operator": "equals", "value": "تم مسح الوثيقة"}], groups(report))
        # «ممسوحة» alone means deleted in Egyptian speech: no scan condition.
        self.assertEqual([], glossary_conditions("الوثائق الممسوحة", CATALOG))

    def test_indexed_is_the_field(self):
        report = route("كم وثيقة مفهرسة؟")
        self.assertIn({"field": "إ جراء فهرسة الوثيقة", "operator": "equals", "value": "تم فهرسة الوثيقة"}, leaves(report["filters"]))

    def test_a_repository_without_the_tag_keeps_the_field(self):
        catalog = {**CATALOG, "tags": []}
        self.assertEqual(AUDIT_FIELD, applicable_condition(
            {"logic": "or", "conditions": [AUDIT_TAG, AUDIT_FIELD]}, catalog))


class PendingTests(unittest.TestCase):
    def test_pending_is_the_archive_field_only(self):
        # Matching the List choice alone ORs five fields, three of them «تحت الاجراء» on every document by default.
        report = route("كم وثيقة تحت الإجراء؟")
        self.assertEqual([ARCHIVE_PENDING], leaves(report["filters"]))

    def test_a_named_field_keeps_its_own_choice(self):
        report = route("كم وثيقة إجراء مسح الوثيقة فيها تحت الاجراء؟")
        self.assertNotIn(ARCHIVE_PENDING, leaves(report["filters"]))
        self.assertIn({"field": "إجراء مسح الوثيقة", "operator": "equals", "value": "تحت الاجراء"}, leaves(report["filters"]))

    def test_transaction_status_named_keeps_its_choice(self):
        self.assertEqual([], glossary_conditions("طلبات الترشيح اللي حالة المعاملة فيها تحت الإجراء", CATALOG))

    def test_negated_pending_is_left_to_the_planner(self):
        self.assertEqual([], glossary_conditions("الوثائق اللي مش تحت الإجراء", CATALOG))


class SecrecyTests(unittest.TestCase):
    SECRET = [{"field": "السرية", "operator": "equals", "value": "سري"},
              {"field": "مدى سرية الوثيقة", "operator": "equals", "value": "وثيقة سرية"}]

    def test_secret_documents_use_both_fields(self):
        self.assertIn(self.SECRET, groups(route("كم وثيقة سرية عندنا؟")))
        self.assertIn(self.SECRET, groups(route("وريني الوثائق السرية")))

    def test_top_secret_is_its_own_choice(self):
        report = route("كم وثيقة سري للغاية؟")
        self.assertEqual([{"field": "السرية", "operator": "equals", "value": "سري للغاية"}], leaves(report["filters"]))

    def test_a_value_said_with_its_field_searches_that_field_only(self):
        # The owner's test, 2026-12-31: 1 document instead of the 19 of «السرية» = «عامة».
        for question, value in (("كم وثيقة عامة في حقل السرية؟", "عامة"), ("كم وثيقة عامة في السرية؟", "عامة"), ("كم وثيقة السرية فيها عامة؟", "عامة"),
                                ("كم وثيقة السرية = عامة؟", "عامة"), ("كم وثيقة سرية في حقل السرية؟", "سري"), ("كم وثيقة السرية فيها سري للغاية؟", "سري للغاية")):
            with self.subTest(question):
                self.assertEqual({"field": "السرية", "operator": "equals", "value": value},
                                 ground_field_values({"operation": "search", "filters": None}, question, CATALOG)["filters"])
        either = ground_field_values({"operation": "search", "filters": None}, "الوثائق اللي السرية فيها عامة أو سري للغاية", CATALOG)["filters"]
        self.assertEqual(("or", [("السرية", "عامة"), ("السرية", "سري للغاية")]), (either["logic"], [(leaf["field"], leaf["value"]) for leaf in either["conditions"]]))
        either = ground_field_values({"operation": "search", "filters": None}, "الوثائق اللي السرية فيها عامة أو سري", CATALOG)["filters"]
        self.assertEqual(("or", [("السرية", "عامة"), ("السرية", "سري")]), (either["logic"], [(leaf["field"], leaf["value"]) for leaf in either["conditions"]]))
        # Without the field the owner's meaning stays: both secrecy fields.
        self.assertEqual({"logic": "or", "conditions": self.SECRET}, ground_field_values({"operation": "search", "filters": None}, "كم وثيقة سرية؟", CATALOG)["filters"])

    def test_secrecy_as_a_field_reference_adds_no_condition(self):
        for question in ("عدد الوثائق حسب السرية", "وش درجة السرية للوثائق", "عدد الوثائق حسب مدى سرية الوثيقة"):
            with self.subTest(question=question):
                self.assertEqual([], glossary_conditions(question, CATALOG))


class TemplateTermTests(unittest.TestCase):
    def test_invoices_are_both_invoice_templates(self):
        report = route("كم فاتورة عندنا؟")
        self.assertIn([{"field": "template", "operator": "equals", "value": "فاتورة _ isb"},
                       {"field": "template", "operator": "equals", "value": "فاتورة _ isb (2)"}], groups(report))
        self.assertIsNone(report.get("template"))

    def test_leave_is_the_used_template_only(self):
        report = route("كم طلب اجازة اتعمل الشهر ده؟", {"selection": {"requiresFilter": True, "template": "طلب اجازة"}})
        self.assertIn({"field": "template", "operator": "equals", "value": "طلبات الإجازة"}, leaves(report["filters"]))
        self.assertNotIn({"field": "template", "operator": "equals", "value": "طلب اجازة"}, leaves(report["filters"]))
        self.assertIsNone(report.get("template"))


class DepositTests(unittest.TestCase):
    def test_deposited_this_year_counts_by_creation_up_to_today(self):
        # The owner: «يشوف احنا ف سنة كام و يجيب كام وثيقة اتعملها create و اتودعت … لحد اليوم».
        report = route("كم وثيقة اتودعت في المركز الوطني السنة دي؟")
        found = leaves(report["filters"])
        self.assertIn({"field": "حالة الوثيقة", "operator": "equals", "value": "تم الايداع (المركز الوطني)"}, found)
        dates = [leaf for leaf in found if leaf.get("field") in ("created", "modified")]
        self.assertEqual(["created"], [leaf["field"] for leaf in dates])
        self.assertEqual({"year": 2026}, dates[0]["period"])


class GlossaryShapeTests(unittest.TestCase):
    def test_every_term_has_words_condition_and_note(self):
        from value_grounding import GLOSSARY
        for term in GLOSSARY:
            with self.subTest(term=term["words"][0]):
                self.assertTrue(term["words"])
                self.assertIsInstance(term["condition"], dict)
                self.assertTrue(term.get("note"))

    def test_the_planner_sees_only_the_parts_this_repository_has(self):
        catalog = {**CATALOG, "templates": ["فاتورة _ isb"]}
        condition = applicable_condition({"logic": "or", "conditions": [
            {"field": "template", "operator": "equals", "value": "فاتورة _ isb"},
            {"field": "template", "operator": "equals", "value": "فاتورة _ isb (2)"}]}, catalog)
        self.assertEqual({"field": "template", "operator": "equals", "value": "فاتورة _ isb"}, condition)



class BreakdownByFieldTests(unittest.TestCase):
    def test_count_by_secrecy_groups_by_the_field(self):
        # Replay 2026-12-20: the model searched «السرية = سري» for «عدد الوثائق حسب السرية».
        planned = {"operation": "search", "title": "تقرير", "countOnly": True,
                   "selection": {"requiresFilter": True, "filters": {"field": "السرية", "operator": "equals", "value": "سري"}}}
        model = FakeModel([json.dumps({"reports": [planned], "contextMode": "current"}, ensure_ascii=False)] * 2)
        report = plan_reports(model, {"question": "عدد الوثائق حسب السرية", "catalog": CATALOG, "today": "2026-12-20", "history": []})["reports"][0]
        self.assertEqual("group", report["operation"])
        self.assertEqual([{"field": "السرية"}], [{k: v for k, v in g.items() if v is not None} for g in report["groupFields"]])
        self.assertEqual([], leaves(report["filters"]))

    def test_count_by_secrecy_planned_as_two_searches_is_one_group(self):
        reports = [{"operation": "search", "title": "تقرير", "countOnly": True, "selection": {"requiresFilter": True,
                    "filters": {"field": field, "operator": "equals", "value": "سري"}}} for field in ("السرية", "مدى سرية الوثيقة")]
        model = FakeModel([json.dumps({"reports": reports, "contextMode": "current"}, ensure_ascii=False)] * 2)
        result = plan_reports(model, {"question": "عدد الوثائق حسب السرية", "catalog": CATALOG, "today": "2026-12-20", "history": []})["reports"]
        self.assertEqual(["group"], [r["operation"] for r in result])
        self.assertEqual([], leaves(result[0]["filters"]))


class ExplicitDayTests(unittest.TestCase):
    def test_day_month_year(self):
        from calendar_grounding import explicit_day
        from datetime import date
        self.assertEqual(date(2026, 10, 11), explicit_day("الوثائق اللتي تم انشائها 11/10/2026"))
        self.assertEqual(date(2026, 10, 25), explicit_day("created 10/25/2026"))
        self.assertIsNone(explicit_day("بين 1/10/2026 و 5/10/2026"))

    def test_created_on_a_written_day(self):
        # Replay 2026-12-20: qwen3:8b planned created = 2026-11-10 for «11/10/2026».
        planned = {"operation": "search", "title": "تقرير", "selection": {"requiresFilter": True,
                   "filters": {"field": "created", "operator": "equals", "value": "2026-11-10"}}}
        model = FakeModel([json.dumps({"reports": [planned], "contextMode": "current"}, ensure_ascii=False)] * 2)
        report = plan_reports(model, {"question": "اعطيني تقرير عن الوثائق اللتي تم انشائها 11/10/2026", "catalog": CATALOG,
                                      "today": "2026-12-20", "history": []})["reports"][0]
        self.assertEqual([{"field": "created", "operator": "in_period", "period": {"year": 2026, "month": 10, "day": 11}}],
                         leaves(report["filters"]))


if __name__ == "__main__":
    unittest.main()
