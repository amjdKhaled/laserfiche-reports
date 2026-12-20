"""Hijri periods converted in code (owner decision 2026-12-20). Today 2026-12-20 is 11 Rajab 1448 (Umm al-Qura)."""
import json
import unittest
from datetime import date

from hijri_grounding import hijri_field, hijri_period, hijri_today
from server import plan_reports
from test_graph import FakeModel

TODAY = date(2026, 12, 20)
CATALOG = {"templates": [], "tags": [], "fields": [
    {"name": "تاريخ المعاملة - هـ*", "fieldType": "String"},
    {"name": "تاريخ المعاملة - م*", "fieldType": "Date"},
    {"name": "تاريخ الإتلاف/الترحيل -هـ", "fieldType": "String"},
    {"name": "تاريخ الإتلاف/الترحيل - م", "fieldType": "Date"},
    {"name": "رقم الهوية", "fieldType": "String"},
]}


def route(question, report=None):
    planned = {"operation": "search", "title": "تقرير", "selection": {"requiresFilter": False}, "countOnly": True, **(report or {})}
    model = FakeModel([json.dumps({"reports": [planned], "contextMode": "current"}, ensure_ascii=False)] * 2)
    return plan_reports(model, {"question": question, "catalog": CATALOG, "today": "2026-12-20", "history": []})["reports"][0]


def bounds(report):
    found = {}
    stack = [report["filters"]]
    while stack:
        node = stack.pop()
        if node.get("conditions"):
            stack.extend(node["conditions"])
        elif node.get("operator") in ("from_period", "through_period"):
            period = node["period"]
            found[node["operator"]] = (node["field"], date(period["year"], period["month"], period["day"]).isoformat())
    return found


class ConversionTests(unittest.TestCase):
    def test_today_matches_the_repository(self):
        # The repository's own «تاريخ المعاملة - هـ*» for a 2026-12-20 document is «11/07/1448».
        self.assertEqual((1448, 7, 11), hijri_today(TODAY))

    def test_month_with_year(self):
        self.assertEqual((date(2026, 12, 10), date(2027, 1, 9), "رجب 1448 هـ"), hijri_period("المعاملات في رجب 1448", TODAY))

    def test_year_needs_a_cue(self):
        self.assertEqual(date(2026, 6, 16), hijri_period("كم وثيقة سنة 1448", TODAY)[0])
        self.assertEqual(date(2027, 6, 6), hijri_period("الوثائق 1448 هـ", TODAY)[1])
        self.assertIsNone(hijri_period("افتح الوثيقة 1448", TODAY))

    def test_month_alone_is_the_latest_that_began(self):
        self.assertEqual("رمضان 1447 هـ", hijri_period("كم معاملة في شهر رمضان", TODAY)[2])
        self.assertEqual("محرم 1448 هـ", hijri_period("وثائق شهر محرم", TODAY)[2])
        self.assertEqual("رجب 1448 هـ", hijri_period("شهر رجب", TODAY)[2])
        self.assertEqual("رجب 1447 هـ", hijri_period("رجب الماضي", TODAY)[2])

    def test_a_first_name_is_no_month(self):
        self.assertIsNone(hijri_period("الوثائق اللي أنشأها رمضان", TODAY))
        self.assertIsNone(hijri_period("عدد الوثائق صفر؟", TODAY))

    def test_current_and_last_hijri_year(self):
        self.assertEqual("سنة 1448 هـ", hijri_period("كم وثيقة السنة الهجرية الحالية", TODAY)[2])
        self.assertEqual("سنة 1447 هـ", hijri_period("كم وثيقة السنة الهجرية الماضية", TODAY)[2])

    def test_two_periods_are_left_to_the_planner(self):
        self.assertIsNone(hijri_period("قارن رجب 1448 وشعبان 1448", TODAY))

    def test_named_hijri_field_uses_its_gregorian_twin(self):
        self.assertEqual(("تاريخ المعاملة - م*", "تاريخ المعاملة - هـ*"), hijri_field("تاريخ المعاملة هـ في رجب 1448", CATALOG))
        self.assertEqual(("تاريخ الإتلاف/الترحيل - م", "تاريخ الإتلاف/الترحيل -هـ"),
                         hijri_field("تاريخ الإتلاف/الترحيل سنة 1449", CATALOG))


class PlanTests(unittest.TestCase):
    def test_created_in_rajab(self):
        report = route("كم وثيقة اتعملت في رجب 1448؟")
        self.assertEqual({"from_period": ("created", "2026-12-10"), "through_period": ("created", "2027-01-08")}, bounds(report))
        self.assertIn("رجب 1448 هـ", report["title"])

    def test_transaction_date_replaces_the_models_text_condition(self):
        report = route("المعاملات اللي تاريخ المعاملة فيها سنة 1447 هـ", {"selection": {"requiresFilter": True, "filters":
                       {"field": "تاريخ المعاملة - هـ*", "operator": "contains", "value": "1447"}}})
        self.assertEqual({"from_period": ("تاريخ المعاملة - م*", "2025-06-26"),
                          "through_period": ("تاريخ المعاملة - م*", "2026-06-15")}, bounds(report))
        self.assertNotIn("1447", json.dumps(report["filters"], ensure_ascii=False).replace("2025", "").replace("2026", "").replace("hijri", ""))

    def test_planner_sees_the_converted_period_and_no_personal_samples(self):
        catalog = {**CATALOG, "fieldSamples": {"رقم الهوية": ["1012345678"], "تاريخ المعاملة - هـ*": ["11/07/1448"]}}
        planned = {"operation": "search", "title": "تقرير", "selection": {"requiresFilter": False}, "countOnly": True}
        model = FakeModel([json.dumps({"reports": [planned], "contextMode": "current"}, ensure_ascii=False)] * 2)
        plan_reports(model, {"question": "كم معاملة في رجب 1448", "catalog": catalog, "today": "2026-12-20", "history": []})
        sent = json.loads(model.calls[0][1].content)
        self.assertEqual("2026-12-10", sent["hijriPeriod"]["gregorianFrom"])
        self.assertNotIn("رقم الهوية", sent["catalog"]["fieldSamples"])
        self.assertIn("تاريخ المعاملة - هـ*", sent["catalog"]["fieldSamples"])


class HijriCustomFieldTests(unittest.TestCase):
    def test_unnamed_custom_date_field_falls_back_to_created(self):
        from hijri_grounding import hijri_grounding
        from datetime import date
        today = date(2026, 12, 20)
        g = hijri_grounding("كم عدد الوثائق في رجب 1448؟", today, {"fields": []}, planned_field="Date")
        self.assertEqual("created", g["field"])
        g = hijri_grounding("الوثائق حسب حقل Date في رجب 1448", today, {"fields": []}, planned_field="Date")
        self.assertEqual("Date", g["field"])


if __name__ == "__main__":
    unittest.main()
