"""The plan reviewer gets the backend's fixed dates in words, and its own date arithmetic cannot reject them.

On 2026-12-03 the reviewer said «اليوم 2026-12-03 (جمعة)» (a Thursday) and called 30/11–6/12 last week, then rejected
plans whose week 22/11–28/11 the backend had computed correctly.
"""
import json
import unittest
from pathlib import Path

from server import PlanIntentReview, review_accepts, system_verified

CATALOG = {"fields": [{"name": "هل تريد ارشفة الوثيقة؟", "fieldType": "List", "listValues": ["نعم", "لا"]}], "templates": []}


def review(**checks):
    values = {"outputMatches": True, "scopeMatches": True, "conditionsMatch": True, "fieldsMatch": True, "datesMatch": True}
    issues = checks.pop("issues", [])
    return PlanIntentReview(**{**values, **checks}, issues=issues, clarification=None)


class SystemVerifiedTests(unittest.TestCase):
    def test_archived_last_week_is_described_with_real_weekdays(self):
        verified, dates = system_verified("ماهي الوثائق اللتي تم ارشفتها في الاسبوع الماضي؟", "2026-12-03", CATALOG)
        self.assertTrue(dates)
        text = " ".join(verified)
        for part in ("الأحد 2026-11-22", "السبت 2026-11-28", "الخميس 2026-12-03", "modified", "نعم"):
            self.assertIn(part, text)

    def test_a_named_date_field_wins_over_the_glossary(self):
        verified, dates = system_verified("وثائق أُنشئت في الأسبوع الماضي وحالة الأرشفة فيها «نعم»", "2026-12-03", CATALOG)
        self.assertTrue(dates)
        self.assertIn("created", " ".join(verified))

    def test_without_a_named_field_only_the_bounds_are_fixed(self):
        verified, dates = system_verified("اعرض الوثائق الأسبوع الماضي", "2026-12-03", CATALOG)
        self.assertFalse(dates)
        self.assertIn("2026-11-22", " ".join(verified))

    def test_no_period_no_dates(self):
        self.assertEqual(([], False), system_verified("كم عدد الوثائق؟", "2026-12-03", CATALOG))


class ReviewAcceptsTests(unittest.TestCase):
    def test_clean_review_passes(self):
        self.assertTrue(review_accepts(review(), False)[0])

    def test_date_only_complaint_is_overridden_when_the_backend_fixed_the_dates(self):
        wrong = review(conditionsMatch=False, datesMatch=False, issues=[
            "شرط «الأسبوع الماضي» غير صحيح: اليوم 2026-12-03 (جمعة) يعني أن الأسبوع المنصرم هو من 2026-11-30 إلى 2026-12-06"])
        self.assertTrue(review_accepts(wrong, True)[0])
        self.assertFalse(review_accepts(wrong, False)[0])

    def test_other_complaints_still_reject(self):
        for wrong in (review(outputMatches=False, issues=["count requested, plan lists documents"]),
                      review(fieldsMatch=False, issues=["created is not the archive date"]),
                      review(conditionsMatch=False, issues=["the negation «غير» was dropped"]),
                      review(datesMatch=False, issues=["تاريخ: wrong date", "the folder «الوارد» is missing"])):
            with self.subTest(issues=wrong.issues):
                self.assertFalse(review_accepts(wrong, True)[0])


if __name__ == "__main__":
    unittest.main()
