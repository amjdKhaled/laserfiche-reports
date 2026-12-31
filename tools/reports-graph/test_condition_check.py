"""The last check of a plan: nothing the question states is lost, nothing it does not state is added (2026-12-30)."""
import json
import unittest

from calendar_grounding import said_time, untouched_since, written_date_field
from catalog_grounding import plural_template
from file_type_grounding import file_types
from condition_check import check_plan, plan_leaves, text_date_request, unknown_name, unknown_state, unknown_template, unsupported_request
from server import continues_earlier, earlier_question, plan_reports, repeats_earlier
from scope_grounding import folder_scope
from value_grounding import ground_field_values, known_field, sample_condition, value_hits
from test_graph import FakeModel

STATUS = "حالة المعاملة"
CATALOG = {
    "fields": [{"name": "هل تريد ارشفة الوثيقة؟", "fieldType": "List", "listValues": ["نعم", "تحت الإجراء"]},
               {"name": STATUS, "fieldType": "List", "listValues": ["تم قبول المعاملة / Accepted", "رفض المعاملة / Rejected"]},
               {"name": "الأولوية", "fieldType": "List", "listValues": ["عالية", "حرجة", "منخفضة"]},
               {"name": "الاسم", "fieldType": "String"}, {"name": "Status", "fieldType": "String"}],
    "templates": ["القرار", "التعميم", "وثيقة شراء", "المركز الوطني للوثائق و المحفوظات"],
    "tags": [{"name": "تم الإعتماد"}, {"name": "المراجعة اليدوية"}], "tagStatus": "complete",
    "entryProperties": ["entryId", "name", "created", "modified", "template", "creator", "pageCount", "extension"]}
TODAY = "2026-12-30"


def leaf(field, value, operator="equals"):
    return {"field": field, "operator": operator, "value": value}


def report(filters=None, **options):
    selection = {"requiresFilter": bool(filters or options.get("template") or options.get("entryIds"))}
    if filters:
        selection["filters"] = filters
    for name in ("template", "entryIds", "name"):
        if options.get(name):
            selection[name] = options.pop(name)
    return {"operation": "search", "title": "تقرير", "selection": selection, **options}


def ask(question, *drafts, history=None):
    """(result, model calls): each draft is one reply of the model."""
    model = FakeModel([json.dumps({"reports": draft if isinstance(draft, list) else [draft]}, ensure_ascii=False) for draft in drafts])
    result = plan_reports(model, {"question": question, "catalog": CATALOG, "today": TODAY, "history": history or []})
    return result, len(model.calls)


class UnsupportedTests(unittest.TestCase):
    def test_what_the_product_cannot_read_is_said_without_a_search(self):
        for question, word in (("مين فتح الوثيقة رقم 1997؟", "التدقيق"), ("مين طبع وثائق قالب القرار الأسبوع الماضي؟", "التدقيق"),
                               ("الوثائق اللي عدلها أمير", "عدّل"), ("وش الوثائق المحجوزة حاليًا؟", "المحجوزة"),
                               ("وش أكبر الملفات حجمًا؟", "حجم"), ("الوثائق غير الموقعة رقميًا", "التوقيع"),
                               ("الوثائق اللي لها أكثر من نسخة", "إصدارات"), ("مين يقدر يفتح مجلد الوارد؟", "صلاحيات"),
                               ("المعاملات متوقفة عند مين الحين؟", "سير العمل"), ("هل فيه وثائق مكررة؟", "المكررة"),
                               ("احذف الوثيقة رقم 1997", "للقراءة فقط")):
            with self.subTest(question=question):
                result, calls = ask(question)
                self.assertEqual("clarify", result["reports"][0]["operation"])
                self.assertIn(word, result["clarification"])
                self.assertEqual(0, calls)

    def test_ordinary_questions_are_not_refused(self):
        for question in ("أبي الملفات اللي محد عدلها من أكثر من شهر", "الوثائق اللي ما عدلها أحد من سنة", "الوثائق المعدلة هذا الأسبوع",
                         "مين رفع وثائق أكثر هالشهر؟", "الوثائق المحذوفة", "كم وثيقة أكثر من 10 صفحات؟", "عدد الوثائق حسب المنشئ",
                         "الوثائق المعتمدة", "أكبر عدد صفحات", "وثائق قالب القرار من عند أمير"):
            with self.subTest(question=question):
                self.assertIsNone(unsupported_request(question, CATALOG))

    def test_a_field_of_that_meaning_is_searched(self):
        catalog = {**CATALOG, "fields": [*CATALOG["fields"], {"name": "حجم الملف", "fieldType": "Number"}]}
        self.assertIsNone(unsupported_request("الوثائق اللي حجم الملف فيها 10", catalog))


class UnknownTemplateTests(unittest.TestCase):
    def test_a_variant_that_does_not_exist_names_what_does(self):
        self.assertIn("المركز الوطني للوثائق و المحفوظات (احمر)",
                      unknown_name("وثائق قالب المركز الوطني للوثائق و المحفوظات (احمر)", CATALOG))
        self.assertIsNone(unknown_name("وثائق قالب المركز الوطني للوثائق و المحفوظات", CATALOG))

    def test_a_template_that_does_not_exist_is_never_the_whole_repository(self):
        result, calls = ask("وثائق قالب العقود السنوية", report(), report())
        self.assertEqual("clarify", result["reports"][0]["operation"])
        self.assertIn("العقود", result["clarification"])
        self.assertEqual(2, calls)


    def test_another_template_is_not_shown_in_its_place(self):
        # Live model: «قالب عقود الصيانة» came back as the documents of «وثيقة شراء» with no word about it (2026-12-30).
        result, _ = ask("وثائق قالب عقود الصيانة", report(leaf("template", "وثيقة شراء")))
        self.assertEqual("clarify", result["reports"][0]["operation"])
        self.assertIn("لا يوجد في المستودع قالب باسم عقود الصيانة", result["clarification"])
        self.assertIn("وثيقة شراء", result["clarification"])
        self.assertNotIn("«", result["clarification"])

    def test_a_template_written_another_way_is_answered(self):
        for question, template in (("وثائق قالب القرارات", "القرار"), ("الملفات اللي التمبلت بتاعها القرار", "القرار"), ("كم وثيقة لكل قالب", "القرار"),
                                   ("وش أكثر قالب مستخدم؟", "القرار")):
            with self.subTest(question=question):
                self.assertIsNone(unknown_template({"template": template}, question, CATALOG))


class TextDateTests(unittest.TestCase):
    LEAVE = {**CATALOG, "fields": [*CATALOG["fields"], {"name": "تاريخ بداية الإجازة", "fieldType": "Date"}, {"name": "تاريخ نهاية الإجازة", "fieldType": "String"}]}

    def test_a_date_kept_as_text_is_said(self):
        for question in ("طلبات الإجازة اللي نهايتها في أكتوبر", "طلبات الإجازة اللي تنتهي هالشهر", "طلبات الإجازة اللي تاريخ نهاية الإجازة فيها في نوفمبر"):
            with self.subTest(question=question):
                answer = text_date_request(question, self.LEAVE, "2026-12-30")
                self.assertIn("تاريخ نهاية الإجازة", answer)
                self.assertIn("تاريخ بداية الإجازة", answer)

    def test_a_real_date_or_no_period_is_an_ordinary_question(self):
        for question in ("طلبات الإجازة اللي بدايتها في أكتوبر", "طلبات الإجازة اللي انضافت في أكتوبر", "وثائق تنتهي هالسنة", "طلبات الإجازة", "الوثائق من بداية السنة"):
            with self.subTest(question=question):
                self.assertIsNone(text_date_request(question, self.LEAVE, "2026-12-30"))
        self.assertEqual("تاريخ بداية الإجازة", written_date_field("طلبات الإجازة اللي بدايتها في أكتوبر", ["تاريخ بداية الإجازة"]))


class SecondUnseenSetTests(unittest.TestCase):
    """What the model got wrong in the second unseen questions (2026-12-30)."""
    def test_signatures_and_counts_per_tag_are_said(self):
        for question, word in (("الوثائق اللي تحتاج توقيع", "توقيع"), ("عدد الوثائق لكل وسم", "الوسوم"), ("توزيع الوثائق حسب الوسم", "الوسوم")):
            with self.subTest(question=question):
                self.assertIn(word, unsupported_request(question, CATALOG))
        self.assertIsNone(unsupported_request("كم وثيقة عليها وسم تم الإعتماد؟", CATALOG))

    def test_a_filled_field_is_no_answer_to_a_fact(self):
        catalog = {**CATALOG, "fields": [*CATALOG["fields"], {"name": "اسم المدير", "fieldType": "String"}]}
        filled = {"operation": "search", "filters": {"field": "اسم المدير", "operator": "is_not_empty"}}
        self.assertEqual(1, len(check_plan(filled, "وش اسم مدير الشركة؟", catalog)[1]))
        self.assertEqual([], check_plan(filled, "الوثائق اللي لها اسم مدير", catalog)[1])

    def test_a_list_beside_the_group_goes_and_a_group_beside_the_list(self):
        group = {"operation": "group", "title": "توزيع", "selection": {"requiresFilter": False}, "groupFields": [{"field": "الأولوية"}],
                 "metrics": [{"function": "count", "field": "entryId"}]}
        result, _ = ask("توزيع الطلبات على مستويات الأولوية", [report(), group])
        self.assertEqual(["group"], [r["operation"] for r in result["reports"]])
        result, _ = ask("وثائق قالب القرار", [report(template="القرار"), group])
        self.assertEqual(["search"], [r["operation"] for r in result["reports"]])

    def test_a_follow_up_about_them_keeps_the_period(self):
        history = [{"role": "user", "text": "الوثائق المؤرشفة هالسنة"}, {"role": "assistant", "text": "عدد النتائج: 29 وثيقة."}]
        group = {"operation": "group", "title": "توزيع", "selection": {"requiresFilter": True, "filters": leaf("هل تريد ارشفة الوثيقة؟", "نعم")},
                 "groupFields": [{"field": "الأولوية"}], "metrics": [{"function": "count", "field": "entryId"}]}
        plan = ask("وزعها لي حسب الأولوية", [group], history=history)[0]["reports"][0]
        self.assertEqual({"modified", "هل تريد ارشفة الوثيقة؟"}, {c["field"] for c in plan["filters"]["conditions"]})

    def test_a_broken_title_becomes_the_question(self):
        for title in ("عدد الوثائق مع الفolders", "distribution_of_requests"):
            self.assertEqual("وثائق قالب القرار", ask("وثائق قالب القرار", report(template="القرار") | {"title": title})[0]["reports"][0]["title"])
        self.assertEqual("ملفات PDF", ask("وثائق قالب القرار", report(template="القرار") | {"title": "ملفات PDF"})[0]["reports"][0]["title"])


class ThirdUnseenSetTests(unittest.TestCase):
    """What the model got wrong in the third unseen questions (2026-12-30), fixed 2026-12-31."""
    LIVE = {**CATALOG, "fields": [*CATALOG["fields"], {"name": "السرية", "fieldType": "List", "listValues": ["سري", "سري للغاية"]},
                                  {"name": "حالة المعالجة", "fieldType": "List", "listValues": ["مغلق"]}, {"name": "اسم الموظف", "fieldType": "List", "listValues": ["أمير"]},
                                  {"name": "اسم_الموظف", "fieldType": "String"}, {"name": "رقم المعاملة", "fieldType": "Number"}, {"name": "رقم_الطلب", "fieldType": "String"},
                                  {"name": "عدد الصفحات", "fieldType": "Number"}],
            "templates": [*CATALOG["templates"], "طلبات الإجازة"], "fieldSamples": {"اسم_الموظف": ["amjd khaled"], "رقم المعاملة": ["111"]}}

    def ask(self, question, *drafts, history=None):
        model = FakeModel([json.dumps({"reports": draft if isinstance(draft, list) else [draft]}, ensure_ascii=False) for draft in drafts])
        return plan_reports(model, {"question": question, "catalog": self.LIVE, "today": TODAY, "history": history or []})

    def test_questions_the_reports_do_not_answer_are_said(self):
        for question, word in (("كم وثيقة في المستودع بدون وسوم؟", "وسوم"), ("الوثائق اللي ما عليها أي وسم", "وسوم"), ("ارسل لي تقرير الوثائق على الايميل", "إرسال"),
                               ("مين مدير الموارد البشرية؟", "الأشخاص"), ("وش اسم مدير الشركة؟", "الأشخاص"), ("وش الفرق بين التعميم والقرار؟", "تشرح"),
                               ("كم الفرق بين عدد القرارات والتعاميم؟", "عددين"), ("كيف اضيف وثيقة؟", "طريقة")):
            with self.subTest(question=question):
                self.assertIn(word, unsupported_request(question, self.LIVE) or "")
        for question in ("الوثائق بدون وسم تم الإعتماد", "وش أكثر أولوية متكررة في الطلبات؟", "ارسل لي قائمة القرارات", "كيف توزيع الوثائق حسب القالب؟", "من رفع الوثائق؟",
                         "وثائق من مدير المشتريات", "يعني كم وثيقة عندنا؟", "اشرح لي وش مكتوب في المستند 618", "مين المدير اللي رفع أكثر وثائق؟"):
            with self.subTest(question=question):
                self.assertIsNone(unsupported_request(question, self.LIVE))

    def test_an_average_is_never_a_count(self):
        plan = self.ask("متوسط عدد صفحات الوثائق", report(countOnly=True))["reports"][0]
        self.assertEqual([("average", "pageCount")], [(m["function"], m["field"]) for m in plan["metrics"]])
        plan = self.ask("كم صفحة عندنا في قالب القرار؟", report(template="القرار", countOnly=True))["reports"][0]
        self.assertEqual([("sum", "pageCount")], [(m["function"], m["field"]) for m in plan["metrics"]])
        result = self.ask("متوسط رواتب الموظفين", report(countOnly=True), report(countOnly=True))
        self.assertEqual("clarify", result["reports"][0]["operation"])
        self.assertIn("متوسط", result["clarification"])
        result = self.ask("إجمالي مبالغ الفواتير", report(countOnly=True), report(countOnly=True))
        self.assertEqual("clarify", result["reports"][0]["operation"])

    def test_a_lost_negation_is_said(self):
        result = self.ask("الوثائق بدون باركود", report(), report())
        self.assertEqual("clarify", result["reports"][0]["operation"])
        self.assertIn("بدون باركود", result["clarification"])
        plan = self.ask("الوثائق غير المؤرشفة", report())["reports"][0]
        self.assertEqual("not_equals", plan["filters"]["operator"])

    def test_untouched_is_before_the_day_not_after_it(self):
        for question, field, day in (("وثائق ما تعدلت من 6 شهور", "modified", (2026, 6, 30)), ("وش الوثائق اللي ما تعدلت من سنة؟", "modified", (2025, 12, 30)),
                                     ("الوثائق اللي لم تعدل منذ 3 أشهر", "modified", (2026, 9, 30)), ("الوثائق اللي ما اتعدلت خلال آخر شهرين", "modified", (2026, 10, 30)),
                                     ("الوثائق اللي ما احد عدلها من 90 يوم", "modified", (2026, 10, 1)), ("الوثائق اللي ما تحدثت هالسنة", "modified", (2026, 1, 1)),
                                     ("الوثائق اللي ما تعدلت من شهر 6", "modified", (2026, 6, 1)), ("الوثائق اللي ما انضافت هالشهر", "created", (2026, 12, 1))):
            with self.subTest(question=question):
                planned = {"field": "modified", "operator": "after_period", "period": {"year": 2026, "month": 6, "day": 30}}
                found = self.ask(question, report(planned))["reports"][0]["filters"]
                self.assertEqual((field, "before_period", day), (found["field"], found["operator"], tuple(found["period"][k] for k in ("year", "month", "day"))))
        for question in ("الوثائق اللي اتعدلت من 6 شهور", "وثائق قالب القرار", "الوثائق اللي ما اتعدلت في نوفمبر", "ما الوثائق المعدلة هالشهر؟", "ما هي الوثائق التي تم تعديلها هذا الشهر؟"):
            with self.subTest(question=question):
                self.assertIsNone(untouched_since(question, TODAY))

    def test_groups(self):
        group = lambda *fields: {"operation": "group", "title": "توزيع", "selection": {"requiresFilter": False}, "groupFields": [{"field": f} for f in fields],
                                 "metrics": [{"function": "count", "field": "entryId"}]}
        for question, draft, fields in (("توزيع حالات المعاملات", group(STATUS, "حالة المعالجة"), [STATUS]), ("عدد الوثائق حسب مستوى السرية", report(leaf("السرية", "سري"), countOnly=True), ["السرية"]),
                                        ("وش أكثر أولوية متكررة في الطلبات؟", report(), ["الأولوية"]), ("كم طلب إجازة لكل موظف؟", report(template="طلبات الإجازة", countOnly=True), ["اسم الموظف", "اسم_الموظف"])):
            with self.subTest(question=question):
                plan = self.ask(question, draft)["reports"][0]
                self.assertEqual(("group", fields), (plan["operation"], [g["field"] for g in plan["groupFields"]]))
        self.assertEqual("metric desc", self.ask("وش أكثر أولوية متكررة في الطلبات؟", report())["reports"][0]["aggregateSort"])
        two = group("template")
        two["groupFields"].append({"field": "created", "bucket": "month"})
        self.assertEqual(2, len(self.ask("عدد الوثائق حسب القالب والشهر", two)["reports"][0]["groupFields"]))

    def test_the_period_next_to_the_earlier_one(self):
        history = [{"role": "user", "text": "كم وثيقة PDF انضافت هالشهر؟"}, {"role": "assistant", "text": "العدد: 17 وثيقة."}]
        plan = self.ask("والشهر اللي قبله؟", report(leaf("extension", "pdf"), countOnly=True), history=history)["reports"][0]
        self.assertTrue(plan["countOnly"])
        self.assertEqual([{"year": 2026, "month": 11}], [{k: v for k, v in c["period"].items() if v} for c in plan["filters"]["conditions"] if c.get("period")])
        self.assertIn("pdf", [c.get("value") for c in plan["filters"]["conditions"]])
        plan = self.ask("اعرضها لي حسب القالب", report(leaf("extension", "pdf")), history=history)["reports"][0]
        self.assertEqual(("group", ["template"]), (plan["operation"], [g["field"] for g in plan["groupFields"]]))
        self.assertEqual({"created", "extension"}, {c["field"] for c in plan["filters"]["conditions"]})
        unclear = self.ask("والشهر اللي قبله؟", report(), history=[{"role": "user", "text": "كل وثائق قالب القرار"}, {"role": "assistant", "text": "27 وثيقة"}])
        self.assertEqual("clarify", unclear["reports"][0]["operation"])

    def test_a_few_words_change_one_condition(self):
        history = [{"role": "user", "text": "كم وثيقة قالب القرار انضافت هالشهر؟"}, {"role": "assistant", "text": "العدد: 3 وثائق."}]
        plan = self.ask("طيب وفي 2025؟", report(countOnly=False), history=history)["reports"][0]
        self.assertTrue(plan["countOnly"])
        self.assertEqual([{"year": 2025}], [{k: v for k, v in c["period"].items() if v} for c in plan_leaves(plan["filters"]) if c.get("period")])
        self.assertIn("القرار", json.dumps(plan, ensure_ascii=False))
        for question, period in (("والشهر الماضي؟", {"year": 2026, "month": 11}), ("وكم في شهر 9؟", {"year": 2026, "month": 9})):
            with self.subTest(question=question):
                plan = self.ask(question, report(), history=history)["reports"][0]
                self.assertTrue(plan["countOnly"])
                self.assertEqual([period], [{k: v for k, v in c["period"].items() if v} for c in plan_leaves(plan["filters"]) if c.get("period")])
        archived = [{"role": "user", "text": "كم وثيقة مؤرشفة هالسنة؟"}, {"role": "assistant", "text": "29"}]
        plan = self.ask("وفي 2025؟", report(countOnly=True), history=archived)["reports"][0]
        self.assertEqual({"modified", "هل تريد ارشفة الوثيقة؟"}, {c["field"] for c in plan_leaves(plan["filters"])})
        self.assertFalse(continues_earlier("وكم وثيقة في المستودع؟") or continues_earlier("وريني القرارات") or continues_earlier("والباقي؟"))

    def test_folder_qualifiers_numbers_and_guesses(self):
        self.assertEqual("المسودات", folder_scope("كم ملف في فولدر المسودات من نوع وورد؟")[0])
        self.assertEqual("الوارد", folder_scope("وثائق مجلد الوارد من قالب القرار")[0])
        folders = {"operation": "folders", "title": "المجلدات", "countOnly": True, "resultType": "count", "selection": {"requiresFilter": True, "folderName": "الوارد"}}
        plan = self.ask("وش المجلدات الموجودة داخل مجلد الوارد؟", folders)["reports"][0]
        self.assertEqual(("folders", False), (plan["operation"], bool(plan.get("countOnly"))))
        plan = self.ask("المعاملة 2011", report(leaf("رقم_الطلب", "2011")))["reports"][0]
        self.assertEqual(("رقم المعاملة", "2011"), (plan["filters"]["field"], plan["filters"]["value"]))
        both = {"logic": "and", "conditions": [leaf(STATUS, "رفض المعاملة / Rejected"), leaf("الأولوية", "عالية")]}
        result = self.ask("الأولوية عالية والحالة رفض المعاملة / Rejected", [report(leaf("الأولوية", "عالية")), report(both)])
        self.assertEqual(1, len(result["reports"]))

    def test_saved_in_a_year_is_its_creation(self):
        plan = self.ask("الوثائق اللي انحفظت في 2025", report(leaf("حالة المعالجة", "مغلق")))["reports"][0]
        self.assertEqual("created", plan["filters"]["field"])


class KnownFieldTests(unittest.TestCase):
    def test_a_value_goes_to_the_field_that_has_it(self):
        catalog = {**CATALOG, "fields": [*CATALOG["fields"], {"name": "Priority", "fieldType": "List", "listValues": ["High", "Low"]}]}
        self.assertEqual("الأولوية", known_field(leaf("Priority", "عالية"), catalog)["field"])
        for kept in (leaf("Priority", "High"), leaf("الأولوية", "عالية"), leaf("Priority", "Unknown")):
            self.assertIsNone(known_field(kept, catalog))

    def test_a_field_never_filled_is_searched_beside_the_one_that_is(self):
        catalog = {"fields": [{"name": "Supplier_Name", "fieldType": "String"}, {"name": "ISB SIA - Supplier Name", "fieldType": "String"},
                              {"name": "Employee Name", "fieldType": "String"}], "fieldSamples": {"ISB SIA - Supplier Name": ["amir"], "Employee Name": ["amir"]}}
        self.assertEqual(["Supplier_Name", "ISB SIA - Supplier Name"], [c["field"] for c in known_field(leaf("Supplier_Name", "amir"), catalog)["conditions"]])
        self.assertIsNone(known_field(leaf("Supplier_Name", "sara"), catalog))


class InventedConditionTests(unittest.TestCase):
    def test_a_copied_sample_is_dropped(self):
        filters = {"logic": "and", "conditions": [leaf("الأولوية", "عالية"), leaf("Status", "I:1")]}
        result, _ = ask("كم طلب أولويته عالية؟", report(filters, countOnly=True))
        self.assertEqual("الأولوية", result["reports"][0]["filters"]["field"])

    def test_an_unasked_tag_and_template_are_dropped(self):
        filters = {"logic": "and", "conditions": [leaf("الأولوية", "عالية"), {"tag": "المراجعة اليدوية", "operator": "has_tag"}]}
        result, _ = ask("كم طلب أولويته عالية؟", report(filters, template="القرار", countOnly=True))
        self.assertEqual("الأولوية", result["reports"][0]["filters"]["field"])
        self.assertIsNone(result["reports"][0]["template"])

    def test_the_kind_of_document_right_after_a_count_or_an_order(self):
        for question, name in (("كم قرار صدر في 2026؟", "القرار"), ("آخر تعميم", "التعميم"), ("أحدث 3 قرارات", "القرار"),
                               ("موضوع القرار فيه ميزانية", None), ("كم وثيقة عن قرار الميزانية؟", None)):
            with self.subTest(question=question):
                self.assertEqual(name, plural_template(question, CATALOG))

    def test_five_reports_for_one_question_become_one(self):
        drafts = [report(template=name) for name in ("القرار", "التعميم", "وثيقة شراء")]
        result, _ = ask("ابغى كل التعاميم", drafts)
        self.assertEqual(["التعميم"], [r["template"] for r in result["reports"]])

    def test_the_whole_repository_beside_a_condition_stays_when_asked(self):
        drafts = [report(countOnly=True), report(leaf("الأولوية", "عالية"), countOnly=True)]
        result, _ = ask("كم وثيقة عندنا وكم وثيقة أولويتها عالية؟", drafts)
        self.assertEqual(2, len(result["reports"]))

    def test_a_synonym_the_code_does_not_know_stays(self):
        # The question's own word is unaccounted for, so the condition may be how the model read it.
        changes, invented, _, words = check_plan({"operation": "search", "filters": leaf(STATUS, "تم قبول المعاملة / Accepted")},
                                                 "المعاملات الناجحة", CATALOG)
        self.assertEqual(({}, [], []), (changes, invented, words))

    def test_a_reading_of_an_unknown_word_is_said(self):
        result, _ = ask("المعاملات الناجحة", report(leaf(STATUS, "تم قبول المعاملة / Accepted")))
        self.assertIn("فُهمت الناجحة على أنها: " + STATUS, result["reports"][0]["title"])

    def test_the_history_founds_a_follow_up(self):
        history = [{"role": "user", "text": "وثائق الأولوية فيها عالية"}, {"role": "assistant", "text": "12 وثيقة"}]
        result, _ = ask("طيب كم عددها؟", report(leaf("الأولوية", "عالية"), countOnly=True), history=history)
        self.assertEqual("عالية", result["reports"][0]["filters"]["value"])
        self.assertTrue(result["reports"][0]["countOnly"])


class LostConditionTests(unittest.TestCase):
    def test_a_dropped_condition_is_asked_for_again(self):
        whole = report(leaf("Status", "12-54-89"), template="القرار")
        result, calls = ask("وثائق قالب القرار اللي موقعها 12-54-89", report(template="القرار"), whole)
        self.assertEqual(2, calls)
        self.assertEqual("Status", result["reports"][0]["filters"]["field"])

    def test_a_dropped_creator_is_put_back_by_the_code(self):
        result, calls = ask("وثائق قالب القرار اللي أنشأها admin", report(template="القرار"))
        self.assertEqual((1, "القرار", leaf("creator", "admin")),
                         (calls, result["reports"][0]["template"], {k: v for k, v in result["reports"][0]["filters"].items() if v is not None}))

    def test_a_condition_lost_twice_is_said_and_shows_no_number(self):
        result, calls = ask("وثائق قالب القرار اللي موقعها 12-54-89", report(template="القرار"), report(template="القرار"))
        self.assertEqual((2, "clarify"), (calls, result["reports"][0]["operation"]))
        self.assertIn("12-54-89", result["clarification"])

    def test_codes_and_latin_names_are_conditions(self):
        for question, token in (("الوثائق اللي موقعها 12-54-89", "12-54-89"), ("الوثائق اللي أنشأها admin", "admin")):
            with self.subTest(question=question):
                _, _, lost, _ = check_plan({"operation": "search"}, question, CATALOG)
                self.assertEqual([token], lost)

    def test_dates_and_counts_in_the_plan_are_not_lost(self):
        period = {"field": "created", "operator": "in_period", "period": {"year": 2026, "month": 9}}
        for question, plan in (("الوثائق المنشأة في شهر 9", {"filters": period}), ("الوثائق المنشأة في 9/2026", {"filters": period}),
                               ("آخر 5 وثائق", {"limit": 5, "sort": "creationTime desc"})):
            with self.subTest(question=question):
                self.assertEqual([], check_plan({"operation": "search", **plan}, question, CATALOG, today=TODAY)[2])

    def test_words_left_out_of_a_narrower_answer_are_named(self):
        result, _ = ask("قرارات مجلس الإدارة", report(template="القرار"))
        self.assertIn("لم يُطبَّق من السؤال: مجلس", result["reports"][0]["title"])
        self.assertLessEqual(len(result["reports"][0]["title"]), 120)


class GroupTests(unittest.TestCase):
    def test_a_distribution_is_a_group_even_when_planned_twice(self):
        # Live model: the documents whose priority is not empty, then the same as a group.
        search = report({"field": "الأولوية", "operator": "is_not_empty"})
        group = {**search, "operation": "group", "groupFields": [{"field": "الأولوية"}], "metrics": [{"function": "count", "field": "entryId"}]}
        for drafts in ([search], [search, group]):
            with self.subTest(reports=len(drafts)):
                result, _ = ask("توزيع الطلبات حسب الأولوية", drafts)
                self.assertEqual([("group", ["الأولوية"], None)],
                                 [(r["operation"], [g["field"] for g in r["groupFields"]], r["filters"]) for r in result["reports"]])

    def test_who_uploaded_most_is_a_group_of_creators(self):
        for question in ("مين أكثر واحد رفع وثائق؟", "منو اللي ضاف وثائق أكثر؟", "أكثر موظف رفع ملفات هالشهر", "عدد الوثائق حسب المستخدم"):
            with self.subTest(question=question):
                result, _ = ask(question, report(sort="creationTime desc", limit=1))
                self.assertEqual(("group", "creator"), (result["reports"][0]["operation"], result["reports"][0]["groupFields"][0]["field"]))
        self.assertEqual("metric desc", ask("مين أكثر واحد رفع وثائق؟", report())[0]["reports"][0]["aggregateSort"])

    def test_a_field_named_in_short_after_each(self):
        fields = CATALOG["fields"]
        CATALOG["fields"] = [*fields, {"name": "التصنيف الرئيسي للوثيقة*", "fieldType": "List", "listValues": ["عقود", "سياسات"]}]
        try:
            result, _ = ask("كم وثيقة لكل تصنيف رئيسي؟", report({"field": "التصنيف الرئيسي للوثيقة*", "operator": "is_not_empty"}, countOnly=True))
            self.assertEqual(("group", "التصنيف الرئيسي للوثيقة*", None), (result["reports"][0]["operation"],
                             result["reports"][0]["groupFields"][0]["field"], result["reports"][0]["filters"]))
        finally:
            CATALOG["fields"] = fields

    def test_a_group_by_file_type_is_said_to_be_missing(self):
        for question in ("عدد الوثائق حسب نوع الملف", "توزيع الوثائق حسب الامتداد"):
            self.assertIn("نوع الملف", unsupported_request(question, CATALOG))
        self.assertIsNone(unsupported_request("كم وثيقة PDF؟", CATALOG))

    def test_a_percentage_is_not_answered_with_a_count(self):
        self.assertIn("النسبة المئوية", unsupported_request("كم نسبة الوثائق المؤرشفة؟", CATALOG))
        self.assertIsNone(unsupported_request("نسبة الوثائق حسب القالب", CATALOG))

    def test_the_most_used_template_is_a_group(self):
        result, _ = ask("وش أكثر قالب مستخدم؟", report(sort="creationTime desc"))
        self.assertEqual(("group", "template", "metric desc"),
                         (result["reports"][0]["operation"], result["reports"][0]["groupFields"][0]["field"], result["reports"][0]["aggregateSort"]))

    def test_a_named_number_field_is_added_up(self):
        catalog_fields = CATALOG["fields"]
        CATALOG["fields"] = [*catalog_fields, {"name": "عدد أيام الإجازة", "fieldType": "Number"}, {"name": "Leave Days", "fieldType": "Number"}]
        try:
            for question, function in (("إجمالي عدد أيام الإجازة", "sum"), ("متوسط عدد أيام الإجازة لقالب القرار", "average")):
                with self.subTest(question=question):
                    result, _ = ask(question, report({"field": "Leave Days", "operator": "is_not_empty"}, countOnly=True))
                    self.assertEqual([(function, "عدد أيام الإجازة")], [(m["function"], m["field"]) for m in result["reports"][0]["metrics"]])
                    self.assertEqual("القرار" if "القرار" in question else None, result["reports"][0]["template"])
            self.assertTrue(ask("إجمالي وثائق قالب القرار", report(template="القرار", countOnly=True))[0]["reports"][0]["countOnly"])
        finally:
            CATALOG["fields"] = catalog_fields

    def test_who_uploaded_one_document_is_no_group(self):
        result, _ = ask("مين رفع الوثيقة 1997؟", {"operation": "metadata", "title": "بيانات", "selection": {"requiresFilter": True, "entryIds": [1997]}})
        self.assertEqual("metadata", result["reports"][0]["operation"])


class TextValueTests(unittest.TestCase):
    def setUp(self):
        self.fields = CATALOG["fields"]
        CATALOG["fields"] = [*self.fields, {"name": "جهة التعميم", "fieldType": "String"}]
        CATALOG["fieldSamples"] = {"جهة التعميم": ["البنك المركزي السعودي"], "الاسم": ["عقد"]}

    def tearDown(self):
        CATALOG["fields"] = self.fields
        del CATALOG["fieldSamples"]

    def test_a_value_written_in_full_is_its_field(self):
        result, calls = ask("تعاميم البنك المركزي السعودي", report(leaf("template", "التعميم")))
        self.assertEqual((1, "التعميم", leaf("جهة التعميم", "البنك المركزي السعودي")),
                         (calls, result["reports"][0]["template"], {k: v for k, v in result["reports"][0]["filters"].items() if v is not None}))
        self.assertNotIn("لم يُطبَّق", result["reports"][0]["title"])

    def test_one_word_a_folder_or_a_negation_decides_nothing(self):
        for question in ("وثائق فيها عقد", "وثائق مجلد البنك المركزي السعودي", "تعاميم غير البنك المركزي السعودي"):
            with self.subTest(question=question):
                self.assertIsNone(sample_condition(question, CATALOG))


class DocumentNumberTests(unittest.TestCase):
    def test_the_document_number_is_its_id(self):
        for draft in (report(leaf("entryId", "1997")), report(entryIds=[1997]), report()):
            result, _ = ask("اعرض الوثيقة رقم 1997", draft)
            plan = result["reports"][0]
            self.assertTrue(plan["entryIds"] == [1997] or (plan["filters"]["field"], plan["filters"]["value"]) == ("entryId", "1997"), plan)


class FollowUpTests(unittest.TestCase):
    def test_a_narrower_follow_up_keeps_the_conditions_before_it(self):
        # Live model: planned as a new question, with the period only.
        history = [{"role": "user", "text": "وثائق قالب القرار"}, {"role": "assistant", "text": "عدد النتائج: 12 وثيقة."}]
        month = {"field": "created", "operator": "in_period", "period": {"year": 2026, "month": 11}}
        for question in ("طيب اللي انضافت الشهر الماضي بس", "كم منها انضافت الشهر الماضي؟"):
            with self.subTest(question=question):
                plan = ask(question, report(month), history=history)[0]["reports"][0]
                self.assertEqual(("القرار", 11), (plan["template"], plan["filters"]["period"]["month"]))

    def test_show_them_is_the_question_before_as_a_list(self):
        # Live model: another count, on the field Priority.
        history = [{"role": "user", "text": "كم وثيقة أولويتها عالية؟"}, {"role": "assistant", "text": "العدد: 31 وثيقة."}]
        for question in ("طيب اعرضها لي", "اعرضهم", "وريني اياهم"):
            with self.subTest(question=question):
                plan = ask(question, report(countOnly=True), history=history)[0]["reports"][0]
                self.assertEqual((False, "الأولوية", "عالية"), (plan["countOnly"], plan["filters"]["field"], plan["filters"]["value"]))

    def test_how_many_are_they_is_the_question_before_as_a_count(self):
        history = [{"role": "user", "text": "وثائق قالب القرار"}, {"role": "assistant", "text": "12"}, {"role": "user", "text": "اعرضها"}, {"role": "assistant", "text": "12"}]
        plan = ask("طيب كم عددها؟", report(), history=history)[0]["reports"][0]
        self.assertEqual((True, "القرار"), (plan["countOnly"], plan["template"] or plan["filters"]["value"]))

    def test_only_a_bare_repeat_repeats(self):
        for question in ("اعرضها حسب الإدارة", "اعرض وثائق قالب القرار", "كم وثيقة أولويتها عالية؟", "طيب", "رتبها بالأقدم"):
            with self.subTest(question=question):
                self.assertIsNone(repeats_earlier(question))
        # The question before builds on another one: the code alone cannot repeat it.
        self.assertIsNone(earlier_question([{"role": "user", "text": "وثائق قالب القرار"}, {"role": "user", "text": "طيب اللي انضافت الشهر الماضي بس"}]))

    def test_a_new_question_keeps_nothing(self):
        history = [{"role": "user", "text": "وثائق قالب القرار"}, {"role": "assistant", "text": "عدد النتائج: 12 وثيقة."}]
        plan = ask("كم وثيقة أولويتها عالية؟", report(leaf("الأولوية", "عالية"), countOnly=True), history=history)[0]["reports"][0]
        self.assertIsNone(plan["template"])

    def test_the_period_of_archived_documents_is_their_last_change(self):
        history = [{"role": "user", "text": "اعرض الوثائق المؤرشفة"}, {"role": "assistant", "text": "عدد النتائج: 29 وثيقة."}]
        plan = ask("كم منها في ديسمبر؟", report(leaf("هل تريد ارشفة الوثيقة؟", "نعم"), countOnly=True), history=history)[0]["reports"][0]
        self.assertIn("modified", [c.get("field") for c in plan["filters"]["conditions"]])

    def test_a_period_is_no_part_of_a_folder_name(self):
        for question, folder in (("كم وثيقة انضافت في مجلد الوارد اليوم؟", "الوارد"), ("وثائق مجلد الوارد هذا الشهر", "الوارد"),
                                 ("وثائق مجلد تقارير الشهر", "تقارير الشهر"), ("وثائق مجلد تقارير الشهر الماضي", "تقارير")):
            with self.subTest(question=question):
                self.assertEqual(folder, folder_scope(question)[0])


class ListOrCountTests(unittest.TestCase):
    def test_a_question_without_a_count_word_lists_the_documents(self):
        result, _ = ask("ابغى كل التعاميم", report(template="التعميم", countOnly=True))
        self.assertEqual((False, "documents"), (result["reports"][0]["countOnly"], result["reports"][0]["resultType"]))

    def test_every_count_word_keeps_the_count(self):
        for words in ("كم", "كام", "عد لي", "أحصِ", "إجمالي", "أحتاج تعداد"):
            with self.subTest(words=words):
                result, _ = ask(words + " وثائق قالب التعميم", report(template="التعميم", countOnly=True))
                self.assertTrue(result["reports"][0]["countOnly"])


class FourthUnseenSetTests(unittest.TestCase):
    """What was wrong in the fourth unseen questions (2026-12-31)."""
    LIVE = {**ThirdUnseenSetTests.LIVE,
            "fields": [*(field for field in ThirdUnseenSetTests.LIVE["fields"] if field["name"] != STATUS),
                       {"name": STATUS, "fieldType": "List", "listValues": ["قبول / Approved", "رفض / Rejected"]}, {"name": "نوع الطلب", "fieldType": "List", "listValues": ["شكوى", "طلب دعم تقني", "طلب ترشيح لدورة"]},
                       {"name": "البلد المستضيفة", "fieldType": "List", "listValues": ["تركيا"]}, {"name": "مستوى الوثيقة", "fieldType": "List", "listValues": ["مستوى عادي", "مستوى عالي"]},
                       {"name": "الإدارة المالكة للوثيقة", "fieldType": "List", "listValues": ["الشؤون القانونية"]}, {"name": "حالة الطلب", "fieldType": "String"},
                       {"name": "Priority Level", "fieldType": "String"}, {"name": "Employee Name", "fieldType": "String"},
                       {"name": "الموظف", "fieldType": "List", "listValues": ["eyad"]}, {"name": "هل تم حل المشكلة؟", "fieldType": "List", "listValues": ["نعم", "لا"]}],
            "templates": [*ThirdUnseenSetTests.LIVE["templates"], "طلب ترشيح لدورة تدريبية"],
            "tags": [*CATALOG.get("tags", []), {"name": "متأخرة"}, {"name": "متأخرة (2)"}]}

    def ask(self, question, *drafts, history=None, code_first=False):
        model = FakeModel([json.dumps({"reports": draft if isinstance(draft, list) else [draft]}, ensure_ascii=False) for draft in drafts])
        result = plan_reports(model, {"question": question, "catalog": self.LIVE, "today": TODAY, "history": history or []}, code_first=code_first)
        return result, len(model.calls)

    def leaves(self, result):
        plan = result["reports"][0]
        clean = lambda node: {k: v for k, v in node.items() if v is not None}
        return [clean(node) for node in ((plan["filters"] or {}).get("conditions") or ([plan["filters"]] if plan["filters"] else []))]

    def test_a_question_the_code_reads_whole_needs_no_model(self):
        for question, field in (("الوثائق اللي انضافت يوم 15 نوفمبر", "created"), ("كم وثيقة مؤرشفة؟", "هل تريد ارشفة الوثيقة؟")):
            with self.subTest(question=question):
                result, calls = self.ask(question, code_first=True)
                self.assertEqual((0, field), (calls, result["reports"][0]["filters"]["field"]))
        # A word the code does not know, a comparison and a date the repository keeps in its own field go to the model.
        archived = report(leaf("هل تريد ارشفة الوثيقة؟", "نعم"))
        for question in ("الوثائق المهمة المؤرشفة", "قارن الوثائق المؤرشفة وغير المؤرشفة"):
            with self.subTest(question=question):
                self.assertGreater(self.ask(question, archived, archived, code_first=True)[1], 0)

    def test_the_level_is_its_own_field(self):
        result, _ = self.ask("الوثائق اللي مستواها عادي", report(leaf("الأولوية", "عادية")))
        self.assertEqual([leaf("مستوى الوثيقة", "مستوى عادي")], self.leaves(result))

    def test_a_long_template_name_without_its_last_word(self):
        result, _ = self.ask("كم طلب ترشيح لدورة في تركيا؟", report(leaf("نوع الطلب", "طلب ترشيح لدورة"), countOnly=True))
        self.assertEqual("طلب ترشيح لدورة تدريبية", result["reports"][0]["template"])
        self.assertIn(leaf("البلد المستضيفة", "تركيا"), self.leaves(result))

    def test_a_negation_belongs_to_its_own_word(self):
        hits = lambda question: [(hit["asked"], hit["negated"]) for hit in value_hits(question, self.LIVE)]
        self.assertEqual([("الشؤون القانونيه", False)], hits("الوثائق غير السرية حقت الشؤون القانونية"))
        self.assertEqual([("الشؤون القانونيه", True)], hits("الوثائق مو للشؤون القانونية"))

    def test_a_plural_choice_and_the_field_to_group_by(self):
        draft = report(leaf("template", "شكوى"), operation="group", resultType="statistics", groupFields=[{"field": "Priority Level"}],
                       metrics=[{"function": "count", "field": "entryId"}], sortField="Priority Level")
        result, _ = self.ask("توزيع الشكاوى حسب الأولوية", draft)
        self.assertEqual(["الأولوية"], [group["field"] for group in result["reports"][0]["groupFields"]])
        self.assertEqual([leaf("نوع الطلب", "شكوى")], self.leaves(result))

    def test_a_name_part_is_not_the_whole_name(self):
        result, _ = self.ask("وثائق قالب القرار اللي اسمها فيه ميزانية", report(template="القرار", name="ميزانية"))
        self.assertIsNone(result["reports"][0]["name"])
        self.assertEqual([{"field": "name", "operator": "contains", "value": "ميزانية"}], self.leaves(result))

    def test_an_adjective_that_is_a_tag(self):
        result, _ = self.ask("طلبات الدعم التقني المتأخرة", report(leaf("حالة الطلب", "متأخرة")))
        self.assertCountEqual([{"tag": "متأخرة", "operator": "has_tag"}, leaf("نوع الطلب", "طلب دعم تقني")], self.leaves(result))

    def test_a_translated_name_is_the_stored_one(self):
        result, _ = self.ask("وثائق الموظف إياد", report({"field": "Employee Name", "operator": "contains", "value": "eiad"}))
        self.assertEqual([leaf("الموظف", "eyad")], self.leaves(result))

    def test_the_latest_document_has_no_period(self):
        draft = report({"field": "modified", "operator": "greater_than", "value": TODAY}, sort="lastModifiedTime desc", limit=1)
        result, _ = self.ask("وش آخر وثيقة تعدلت؟", draft)
        self.assertEqual((None, "lastModifiedTime desc", 1), tuple(result["reports"][0][key] for key in ("filters", "sort", "limit")))
        # A period beside the order stays.
        kept, _ = self.ask("آخر وثيقة تعدلت هالشهر", draft)
        self.assertIsNotNone(kept["reports"][0]["filters"])

    def test_how_many_templates_are_there(self):
        for question, operation in (("كم قالب عندنا؟", "templates"), ("كم حقل في المستودع؟", "schema")):
            with self.subTest(question=question):
                self.assertEqual(operation, self.ask(question, report(countOnly=True))[0]["reports"][0]["operation"])

    def test_fields_of_one_template_are_not_available(self):
        result, calls = self.ask("وش الحقول الموجودة في قالب التعميم؟")
        self.assertEqual((0, "clarify"), (calls, result["reports"][0]["operation"]))

    def test_the_format_to_export_to_is_no_condition(self):
        self.assertEqual([], file_types("صدر لي القرارات إكسل"))
        self.assertEqual(["Excel"], [found[0] for found in file_types("صدر لي وثائق إكسل")])

    def test_a_document_by_its_number_alone(self):
        result, _ = self.ask("هات الوثيقة 2100", report({"field": "name", "operator": "contains", "value": "2100"}))
        self.assertEqual([leaf("entryId", "2100")], self.leaves(result))

    def test_a_follow_up_keeps_the_groups(self):
        history = [{"role": "user", "text": "عدد المعاملات المرفوضة حسب الشهر"}, {"role": "assistant", "text": "| created / month | العدد |"}]
        result, _ = self.ask("والمقبولة؟", report(leaf(STATUS, "قبول / Approved"), countOnly=True), history=history)
        plan = result["reports"][0]
        self.assertEqual(("group", [("created", "month")]), (plan["operation"], [(g["field"], g["bucket"]) for g in plan["groupFields"]]))
        self.assertEqual([leaf(STATUS, "قبول / Approved")], self.leaves(result))

    def test_a_count_without_the_list_is_no_lost_negation(self):
        result, calls = self.ask("عطني إجمالي المستندات بدون سردها", report(countOnly=True))
        self.assertEqual((1, "search"), (calls, result["reports"][0]["operation"]))

    def test_who_made_it_is_not_the_employee_field(self):
        for question, login in (("الوثائق اللي أنشأها eyad", "eyad"), ("وثائق رفعها الموظف Eyad", "Eyad")):
            with self.subTest(question=question):
                result, calls = self.ask(question, code_first=True)
                self.assertEqual((0, [leaf("creator", login)]), (calls, self.leaves(result)))

    def test_uploaded_documents_are_no_raised_requests(self):
        result, calls = self.ask("الوثائق المرفوعة أمس", code_first=True)
        self.assertEqual((0, ["created"]), (calls, [c.get("field") for c in self.leaves(result)]))

    def test_the_tray_is_a_folder(self):
        for question in ("كم وثيقة في الوارد؟", "وثائق مجلد الوارد السرية"):
            with self.subTest(question=question):
                self.assertEqual("الوارد", folder_scope(question)[0])

    def test_what_is_not_after_the_documents(self):
        for question, operator in (("كم وثيقة ما هي PDF؟", "not_equals"), ("ما هي وثائق PDF؟", "equals")):
            with self.subTest(question=question):
                self.assertEqual([{"field": "extension", "operator": operator, "value": "pdf"}], self.leaves(self.ask(question, code_first=True)[0]))

    def test_a_term_and_its_negation_are_counted_apart(self):
        result, _ = self.ask("كم وثيقة مؤرشفة وغير مؤرشفة؟", report(leaf("هل تريد ارشفة الوثيقة؟", "نعم"), countOnly=True))
        plan = result["reports"][0]
        self.assertEqual(("group", ["هل تريد ارشفة الوثيقة؟"], None), (plan["operation"], [g["field"] for g in plan["groupFields"]], plan["filters"]))

    def test_a_time_the_question_says_is_never_dropped(self):
        # That month's documents, read by the code.
        dated = self.ask("التعاميم السرية من الشهر الماضي بصيغة PDF", code_first=True)[0]["reports"][0]
        self.assertIn({"year": 2026, "month": 11}, [{k: v for k, v in (c.get("period") or {}).items() if v} for c in plan_leaves(dated["filters"])])
        # A time the code cannot date: asked for again, then said.
        for question in ("وثائق يوم الأحد القادم", "الوثائق خلال آخر 3 أسابيع", "وثائق الأسبوع المنصرم", "وثائق نهاية السنة", "وثائق رمضان"):
            with self.subTest(question=question):
                self.assertIsNotNone(said_time(question))
                self.assertEqual("clarify", self.ask(question, report(), report())[0]["reports"][0]["operation"])
        for question in ("طلبات الإجازة لأكثر من 10 أيام", "الوثائق اللي مدة حفظها 10 سنوات", "عدد الوثائق كل شهر"):
            with self.subTest(question=question):
                self.assertIsNone(said_time(question))

    def test_a_term_said_both_ways_is_never_half_an_answer(self):
        for question in ("الوثائق المؤرشفة وغير المؤرشفة", "الوثائق غير المؤرشفة والمؤرشفة"):
            with self.subTest(question=question):
                half = report(leaf("هل تريد ارشفة الوثيقة؟", "نعم"))
                self.assertEqual("clarify", self.ask(question, half, half, code_first=True)[0]["reports"][0]["operation"])

    def test_a_department_is_every_field_that_holds_it(self):
        catalog = {"fields": [{"name": "الإدارة", "fieldType": "List", "listValues": ["المشتريات / Procurement", "المبيعات / Sales"]},
                              {"name": "الإدارة المالكة للوثيقة", "fieldType": "List", "listValues": ["المشتريات"]}], "templates": [], "tags": []}
        both = ground_field_values({"operation": "search"}, "وثائق المشتريات والمبيعات", catalog)["filters"]
        self.assertEqual(("or", 3), (both["logic"], len(both["conditions"])))
        none = ground_field_values({"operation": "search"}, "كم وثيقة لغير المشتريات؟", catalog)["filters"]
        self.assertEqual(("and", {"not_equals"}), (none["logic"], {c["operator"] for c in none["conditions"]}))

    def test_a_choice_written_with_its_preposition(self):
        catalog = {**self.LIVE, "fields": [*self.LIVE["fields"], {"name": "حالة الوثيقة", "fieldType": "List", "listValues": ["جاهز للاتلاف"]},
                                          {"name": "اجراء الوثيقة", "fieldType": "List", "listValues": ["إتلاف"]}]}
        self.assertEqual(["جاهز للاتلاف"], [hit["key"] for hit in value_hits("الوثائق الجاهزة للإتلاف", catalog)])

    def test_a_passive_verb_is_explained_by_its_field(self):
        result, _ = self.ask("كم وثيقة انحلت مشكلتها؟", report(leaf("هل تم حل المشكلة؟", "نعم"), countOnly=True))
        self.assertNotIn("لم يُطبَّق", result["reports"][0]["title"])


class FifthUnseenSetTests(FourthUnseenSetTests):
    """What was wrong in the fifth unseen questions (2026-12-31)."""
    LIVE = {**FourthUnseenSetTests.LIVE, "fields": [
        *(field for field in FourthUnseenSetTests.LIVE["fields"] if field["name"] != "البلد المستضيفة"),
        {"name": "البلد المستضيفة", "fieldType": "List", "listValues": ["تركيا", "قطر / Qatar"]},
        {"name": "هل تم مراجعة الوثيقة؟", "fieldType": "List", "listValues": ["نعم", "لا"]},
        {"name": "حالة الوثيقة", "fieldType": "List", "listValues": ["نشط", "تم الاتلاف"]}]}

    def alone(self, question):
        """The conditions of a question the code answers without the model."""
        result, calls = self.ask(question, code_first=True)
        self.assertEqual(0, calls)
        return self.leaves(result)

    def test_a_yes_no_field(self):
        field = "هل تم مراجعة الوثيقة؟"
        for question, operator in (("الوثائق اللي تمت مراجعتها", "equals"), ("الوثائق اللي ما تمت مراجعتها", "not_equals"), ("كم وثيقة لم تتم مراجعتها؟", "not_equals")):
            with self.subTest(question=question):
                self.assertEqual([leaf(field, "نعم", operator)], self.alone(question))
        for question, operator in (("الوثائق المحلولة", "equals"), ("الوثائق غير المحلولة", "not_equals")):
            with self.subTest(question=question):
                self.assertEqual([leaf("هل تم حل المشكلة؟", "نعم", operator)], self.alone(question))

    def test_a_status_that_is_done(self):
        live = {**self.LIVE, "fields": [*self.LIVE["fields"], {"name": "اجراء الوثيقة", "fieldType": "List", "listValues": ["إتلاف"]}]}
        for question, operator in (("الوثائق اللي تم إتلافها", "equals"), ("الوثائق اللي ما تم إتلافها", "not_equals")):
            with self.subTest(question=question):
                model = FakeModel([])
                result = plan_reports(model, {"question": question, "catalog": live, "today": TODAY, "history": []}, code_first=True)
                self.assertEqual([leaf("حالة الوثيقة", "تم الاتلاف", operator)], self.leaves(result))

    def test_a_word_in_the_name(self):
        self.assertEqual([leaf("name", "تقرير", "contains")], self.alone("الوثائق اللي في اسمها كلمة تقرير"))

    def test_a_short_value_in_its_place(self):
        self.assertEqual([leaf("حالة الوثيقة", "نشط")], self.alone("الوثائق النشطة"))
        self.assertIn(leaf("البلد المستضيفة", "قطر / Qatar"), self.leaves(self.ask("طلبات ترشيح للدورات في قطر", code_first=True)[0]))
        self.assertEqual([], value_hits("كم قطر الدائرة؟", self.LIVE))

    def test_the_first_documents_keep_their_order(self):
        draft = report({"field": "created", "operator": "greater_than", "value": TODAY}, sort="creationTime desc")
        for mode in ("current", "followup"):
            with self.subTest(mode=mode):
                model = FakeModel([json.dumps({"reports": [draft], "contextMode": mode}, ensure_ascii=False)])
                plan = plan_reports(model, {"question": "أول 5 وثائق انضافت للنظام", "catalog": self.LIVE, "today": TODAY, "history": []})["reports"][0]
                self.assertEqual((None, "creationTime asc", 5), (plan["filters"], plan["sort"], plan["limit"]))

    def test_the_longest_documents(self):
        plan = self.ask("أكبر 3 وثائق من ناحية الصفحات", report())[0]["reports"][0]
        self.assertEqual(("search", "pageCount", "desc", 3), tuple(plan[key] for key in ("operation", "sortField", "sortDirection", "limit")))

    def test_the_most_frequent_value_comes_first(self):
        draft = report(operation="group", resultType="statistics", groupFields=[{"field": "البلد المستضيفة"}], metrics=[{"function": "count", "field": "entryId"}])
        self.assertEqual("metric desc", self.ask("وش أكثر بلد مستضيف للدورات؟", draft)[0]["reports"][0]["aggregateSort"])

    def test_which_ones_after_a_count(self):
        history = [{"role": "user", "text": "كم وثيقة مؤرشفة؟"}, {"role": "assistant", "text": "عدد النتائج: 9 وثائق."}]
        for question in ("وش هي؟", "طيب ايش هي", "ما هي؟"):
            with self.subTest(question=question):
                plan = self.ask(question, report(leaf("الاسم", "نعم"), countOnly=True), history=history)[0]["reports"][0]
                self.assertEqual((False, "هل تريد ارشفة الوثيقة؟"), (plan["countOnly"], plan["filters"]["field"]))
        self.assertIsNone(repeats_earlier("ما هي الوثائق السرية؟"))

    def test_a_distribution_over_the_months(self):
        draft = report(operation="group", resultType="statistics", groupFields=[{"field": "الاسم"}], metrics=[{"function": "count", "field": "entryId"}])
        for question in ("وزع الوثائق المؤرشفة على الأشهر", "توزيع الوثائق المؤرشفة على الشهور"):
            with self.subTest(question=question):
                plan = self.ask(question, draft)[0]["reports"][0]
                self.assertEqual([("modified", "month")], [(group["field"], group["bucket"]) for group in plan["groupFields"]])
                self.assertNotIn("لم يُطبَّق", plan["title"])

    def test_joined_negations(self):
        for question in ("الوثائق اللي مالها وسم تم الإعتماد", "الوثائق اللي ماعليها وسم تم الإعتماد", "الوثائق اللي ما لها وسم تم الإعتماد"):
            with self.subTest(question=question):
                self.assertEqual([{"tag": "تم الإعتماد", "operator": "not_tag"}], self.alone(question))
        self.assertEqual([{"tag": "تم الإعتماد", "operator": "has_tag"}], self.alone("الوثائق اللي لها وسم تم الإعتماد"))

    def test_every_date_the_question_names(self):
        created = {"field": "created", "operator": "in_period", "period": {"year": 2026, "month": 11}}
        for question in ("الوثائق اللي انضافت في نوفمبر وما تعدلت", "الوثائق المضافة والمعدلة في نوفمبر"):
            with self.subTest(question=question):
                self.assertEqual("clarify", self.ask(question, report(created), report(created), code_first=True)[0]["reports"][0]["operation"])
        month = {"field": "created", "operator": "in_period", "period": {"year": 2026, "month": 12}}
        self.assertIn("يوم 5", check_plan({"operation": "search", "filters": month}, "وثائق شهر 12 يوم 5", self.LIVE, today=TODAY)[2])


class SixthUnseenSetTests(FifthUnseenSetTests):
    """What was wrong in the sixth unseen questions (2026-12-31)."""
    LIVE = {**FifthUnseenSetTests.LIVE, "fieldSamples": {"اسم_الموظف": ["أمير"]}, "fields": [*FifthUnseenSetTests.LIVE["fields"],
        *({"name": name, "fieldType": "List", "listValues": ["المالية"]} for name in ("الإدارة", "الادارة", "الإدارة المالكة للوثيقة")),
        {"name": "Date", "fieldType": "Date"}]}
    KINDS = {"logic": "or", "conditions": [{"field": "template", "operator": "equals", "value": name} for name in ("القرار", "التعميم")]}

    def test_two_kinds_of_document(self):
        for question in ("القرارات والتعاميم", "القرارات أو التعاميم", "التعاميم والقرارات"):
            with self.subTest(question=question):
                self.assertCountEqual(self.KINDS["conditions"], self.alone(question))
        guess = report({"logic": "and", "conditions": [{"tag": "تم الإعتماد", "operator": "has_tag"}, leaf("template", "القرار")]})
        plan = self.ask("القرارات والتعاميم المؤرشفة", guess, code_first=True)[0]["reports"][0]
        self.assertEqual(("and", self.KINDS), (plan["filters"]["logic"], {key: [{k: v for k, v in c.items() if v is not None} for c in value] if key == "conditions" else value
                                                                        for key, value in plan["filters"]["conditions"][0].items() if value is not None}))

    def test_an_exception_covers_every_word_after_it(self):
        archived, kind = leaf("هل تريد ارشفة الوثيقة؟", "نعم", "not_equals"), leaf("template", "القرار", "not_equals")
        self.assertEqual([archived], self.alone("الوثائق ما عدا المؤرشفة"))
        self.assertCountEqual([leaf("template", "القرار"), archived], self.alone("القرارات إلا المؤرشفة"))
        self.assertCountEqual([kind, archived], self.alone("كل الوثائق باستثناء القرارات والمؤرشفة"))
        from catalog_grounding import spread_exception
        self.assertEqual("ما عندنا إلا القرارات", spread_exception("ما عندنا إلا القرارات"))

    def test_the_template_word_is_no_second_condition(self):
        plan = self.ask("آخر تعميم نزل", report(leaf("الموضوع", "تعميم", "contains"), template="التعميم", sort="creationTime desc", limit=1, allResults=False))[0]["reports"][0]
        self.assertEqual(("التعميم", None, 1), (plan["template"], plan["filters"], plan["limit"]))

    def test_the_employee_field_of_this_repository(self):
        live = {**self.LIVE, "fields": [*(field for field in self.LIVE["fields"] if "الموظف" not in field["name"]), {"name": "Employee_Name", "fieldType": "String"},
                                        {"name": "اسم الموظف", "fieldType": "List", "listValues": ["أمير"]}, {"name": "اسم_الموظف", "fieldType": "String"}]}
        draft = report(operation="group", resultType="statistics", groupFields=[{"field": "Employee_Name"}], metrics=[{"function": "count", "field": "entryId"}])
        plan = plan_reports(FakeModel([json.dumps({"reports": [draft]}, ensure_ascii=False)] * 2), {"question": "مين أكثر موظف عنده قرارات؟", "catalog": live, "today": TODAY, "history": []})["reports"][0]
        self.assertEqual(["اسم الموظف", "اسم_الموظف"], [group["field"] for group in plan["groupFields"]])

    def test_the_leave_of_an_employee(self):
        live = {**self.LIVE, "templates": [*self.LIVE["templates"], "طلبات الإجازة"], "fields": [*(field for field in self.LIVE["fields"] if "الموظف" not in field["name"]),
            {"name": "اسم الموظف", "fieldType": "List", "listValues": ["أمير"]}, {"name": "اسم_الموظف", "fieldType": "String"}, {"name": "رقم الموظف", "fieldType": "Number"},
            {"name": "نوع الطلب", "fieldType": "List", "listValues": ["طلب موظف"]}]}
        flat = lambda result: [{key: item[key] for key in ("field", "operator", "value")} for item in plan_leaves(result["reports"][0]["filters"])]
        found = flat(plan_reports(FakeModel([]), {"question": "إجازات أمير", "catalog": live, "today": TODAY, "history": []}, code_first=True))
        self.assertCountEqual([leaf("template", "طلبات الإجازة"), leaf("اسم الموظف", "أمير"), leaf("اسم_الموظف", "أمير", "contains")], found)
        self.assertEqual([leaf("اسم الموظف", "أمير")], self.leaves(plan_reports(FakeModel([]), {"question": "طلبات الموظف أمير", "catalog": live, "today": TODAY, "history": []}, code_first=True)))

    def test_a_range_of_days(self):
        for question, first, last in (("وثائق من 5 إلى 10 ديسمبر", (12, 5), (12, 10)), ("القرارات اللي انضافت بين 1 نوفمبر و 15 نوفمبر", (11, 1), (11, 15)),
                                      ("وثائق من 20 نوفمبر لـ 5 ديسمبر", (11, 20), (12, 5)), ("وثائق من يوم 3 إلى يوم 9 شهر 12", (12, 3), (12, 9))):
            with self.subTest(question=question):
                planned = {"field": "created", "operator": "in_period", "period": {"year": 2026, "month": 12, "day": 10}}
                found = [item for item in self.leaves(self.ask(question, report(planned), code_first=True)[0]) if item.get("field") == "created"]
                self.assertEqual([("from_period", *first), ("through_period", *last)], [(item["operator"], item["period"]["month"], item["period"]["day"]) for item in found])

    def test_which_of_two_kinds_is_more(self):
        for question in ("القرارات ولا التعاميم أكثر؟", "وش أكثر عندنا، القرارات ولا التعاميم؟"):
            with self.subTest(question=question):
                plan = self.ask(question, report(leaf("template", "القرار")))[0]["reports"][0]
                self.assertEqual(("group", ["template"], "metric desc"), (plan["operation"], [g["field"] for g in plan["groupFields"]], plan["aggregateSort"]))
                self.assertEqual({"القرار", "التعميم"}, {item["value"] for item in plan_leaves(plan["filters"]) if item["operator"] == "equals"})
        from catalog_grounding import spread_choice
        for question in ("الوثائق اللي مو سرية ولا مؤرشفة", "الوثائق اللي مالها أولوية ولا هي مؤرشفة", "الوثائق اللي ما فيها أكثر من صفحة ولا مؤرشفة"):
            self.assertEqual(question, spread_choice(question))

    def test_a_year_is_no_secrecy(self):
        live = {**self.LIVE, "fields": [*self.LIVE["fields"], {"name": "درجة السرية", "fieldType": "List", "listValues": ["عامة", "وثيقة عامة"]}]}
        ask = lambda question: self.leaves(plan_reports(FakeModel([]), {"question": question, "catalog": live, "today": TODAY, "history": []}, code_first=True))
        for question in ("وثائق عام 2025", "وثائق العام الماضي", "ملفات عام 2025"):
            with self.subTest(question=question):
                self.assertEqual(["created"], [item.get("field") for item in ask(question)])
        self.assertEqual([leaf("درجة السرية", "عامة")], ask("الوثائق العامة"))

    def test_only_this_year_keeps_the_groups(self):
        history = [{"role": "user", "text": "كم وثيقة لكل قالب؟"}, {"role": "assistant", "text": "عدد النتائج: 12 مجموعة."}]
        for question in ("طيب بس هالسنة", "بس هالسنة"):
            with self.subTest(question=question):
                plan = self.ask(question, report({"field": "created", "operator": "in_period", "period": {"year": 2026}}, countOnly=True, resultType="count"), history=history)[0]["reports"][0]
                self.assertEqual(("group", ["template"]), (plan["operation"], [g["field"] for g in plan["groupFields"]]))

    def test_a_status_that_does_not_exist_is_not_guessed(self):
        ask = lambda question: plan_reports(FakeModel([]), {"question": question, "catalog": self.LIVE, "today": TODAY, "history": []}, code_first=True)["clarification"]
        for question in ("المعاملات المعلقة", "كم معاملة مفتوحة؟"):
            with self.subTest(question=question):
                self.assertIn("لا توجد حالة باسم", ask(question))
                self.assertIn("حالة المعاملة", ask(question))
        named = {**self.LIVE, "fields": [*self.LIVE["fields"], {"name": "الوضع", "fieldType": "List", "listValues": ["معلق"]}]}
        self.assertIsNone(unknown_state("المعاملات المعلقة", named))
        self.assertIsNone(unknown_state("المعاملات المرفوضة", self.LIVE))

    def test_what_the_reports_can_do(self):
        for question, word in (("وش تقدر تسوي؟", "أمثلة"), ("كيف تساعدني؟", "أمثلة"), ("احذف الوثائق المكررة", "للقراءة فقط")):
            with self.subTest(question=question):
                self.assertIn(word, plan_reports(FakeModel([]), {"question": question, "catalog": self.LIVE, "today": TODAY, "history": []}, code_first=True)["clarification"])
        self.assertIsNone(unsupported_request("وش تعرف عن القرارات؟", self.LIVE))

    def test_who_of_two_uploaded_more(self):
        draft = report({"logic": "and", "conditions": [leaf("creator", "admin"), leaf("الموظف", "eyad", "not_equals")]})
        plan = self.ask("مين رفع وثائق أكثر، admin ولا eyad؟", draft)[0]["reports"][0]
        self.assertEqual(("group", ["creator"], "metric desc"), (plan["operation"], [g["field"] for g in plan["groupFields"]], plan["aggregateSort"]))
        self.assertEqual([("creator", "equals", "admin"), ("creator", "equals", "eyad")], [(item["field"], item["operator"], item["value"]) for item in plan_leaves(plan["filters"])])

    def test_a_field_with_no_value(self):
        self.assertEqual([{"field": "الأولوية", "operator": "is_empty"}], self.alone("الوثائق اللي مالها أولوية"))
        self.assertCountEqual([{"field": "الأولوية", "operator": "is_empty"}, leaf("هل تريد ارشفة الوثيقة؟", "نعم", "not_equals")],
                              self.alone("الوثائق اللي مالها أولوية ولا هي مؤرشفة"))

    def test_the_top_month_and_the_status_of_transactions(self):
        plan = self.ask("أي شهر انضاف فيه أكثر وثائق هالسنة؟", report())[0]["reports"][0]
        self.assertEqual(("group", [("created", "month")], "metric desc"), (plan["operation"], [(g["field"], g["bucket"]) for g in plan["groupFields"]], plan["aggregateSort"]))
        plan = self.ask("وزع لي المعاملات حسب الحالة", report())[0]["reports"][0]
        self.assertEqual(("group", ["حالة المعاملة"]), (plan["operation"], [g["field"] for g in plan["groupFields"]]))

    def test_two_values_of_one_field(self):
        self.assertCountEqual([leaf("حالة المعاملة", "قبول / Approved"), leaf("حالة المعاملة", "رفض / Rejected")], self.alone("المعاملات المقبولة والمرفوضة"))
        self.assertCountEqual([leaf("حالة المعاملة", "قبول / Approved"), leaf("حالة المعاملة", "رفض / Rejected")], self.alone("الوثائق المقبولة والمرفوضة"))

    def test_excluded_kinds(self):
        self.assertEqual([leaf("template", "القرار", "not_equals")], self.alone("كل الوثائق ما عدا القرارات"))
        self.assertCountEqual([leaf("template", "القرار", "not_equals"), leaf("هل تريد ارشفة الوثيقة؟", "نعم")], self.alone("الوثائق المؤرشفة ما عدا القرارات"))
        self.assertCountEqual([leaf("template", name, "not_equals") for name in ("القرار", "التعميم")], self.alone("كل الوثائق غير القرارات والتعاميم"))

    def test_the_top_groups(self):
        draft = report(leaf("حالة المعاملة", "رفض / Rejected"))
        for question, fields, order in (("أكثر موظف عنده معاملات مرفوضة", ["الموظف"], "metric desc"), ("مين اللي رفع أقل وثائق؟", ["creator"], "metric asc"),
                                        ("أكثر إدارة عندها وثائق مؤرشفة", ["الإدارة المالكة للوثيقة"], "metric desc")):
            with self.subTest(question=question):
                plan = self.ask(question, draft)[0]["reports"][0]
                self.assertEqual(("group", fields, order), (plan["operation"], [g["field"] for g in plan["groupFields"]], plan["aggregateSort"]))
        self.assertIn("الإدارة المالكة للوثيقة", self.ask("كم وثيقة لكل إدارة هالشهر؟", report())[0]["reports"][0]["title"])

    def test_a_period_without_a_date_word_is_the_creation(self):
        for question, planned in (("وثائق قبل 2026", {"field": "Date", "operator": "before_period", "period": {"year": 2026}}),
                                  ("وثائق آخر 3 أيام", {"field": "Date", "operator": "between", "value": "2026-12-27", "upper": "2026-12-30"})):
            with self.subTest(question=question):
                self.assertEqual({"created"}, {item["field"] for item in self.leaves(self.ask(question, report(planned))[0])})

    def test_a_part_of_a_month(self):
        for question, month, first, last in (("وثائق أول أسبوع في ديسمبر", 12, 1, 7), ("وثائق آخر أسبوع في نوفمبر", 11, 24, 30), ("وثائق أول 10 أيام من ديسمبر", 12, 1, 10),
                                             ("وثائق الأسبوع الثاني من نوفمبر", 11, 8, 14)):
            with self.subTest(question=question):
                planned = {"field": "created", "operator": "in_period", "period": {"year": 2026, "month": month}}
                self.assertEqual([("from_period", first), ("through_period", last)], [(item["operator"], item["period"]["day"]) for item in self.leaves(self.ask(question, report(planned))[0])])

    def test_a_weekday_and_tomorrow(self):
        # 2026-12-30 is a Wednesday.
        for question, day in (("الوثائق المضافة يوم الاثنين", 28), ("الوثائق المضافة يوم الأربعاء", 30), ("الوثائق المضافة يوم الأربعاء الماضي", 23), ("وثائق الخميس اللي فات", 24)):
            with self.subTest(question=question):
                planned = {"field": "created", "operator": "between", "value": "2026-12-27", "upper": "2026-12-31"}
                self.assertEqual([day], [item["period"]["day"] for item in self.leaves(self.ask(question, report(planned))[0])])
        self.assertEqual("clarify", self.ask("كم وثيقة انضافت بكرة؟", report(countOnly=True), report(countOnly=True))[0]["reports"][0]["operation"])

    def test_two_dates(self):
        found = self.leaves(self.ask("الوثائق اللي انضافت في نوفمبر وتعدلت في ديسمبر", report())[0])
        self.assertEqual([("created", 11), ("modified", 12)], [(item["field"], item["period"]["month"]) for item in found])

    def test_groups_of_a_text_field(self):
        live = {**self.LIVE, "templates": [*self.LIVE["templates"], "طلبات الإجازة"], "fields": [*self.LIVE["fields"], {"name": "نوع الإجازة", "fieldType": "String"},
                                                                                             {"name": "نوع الوثيقة*", "fieldType": "List", "listValues": ["إجازة"]}]}
        plan = plan_reports(FakeModel([json.dumps({"reports": [report(leaf("نوع الوثيقة*", "إجازة"), countOnly=True)]}, ensure_ascii=False)] * 2),
                            {"question": "كم طلب إجازة لكل نوع إجازة؟", "catalog": live, "today": TODAY, "history": []})["reports"][0]
        self.assertEqual(("group", ["نوع الإجازة"]), (plan["operation"], [g["field"] for g in plan["groupFields"]]))
        self.assertNotIn("نوع الوثيقة*", [item.get("field") for item in self.leaves({"reports": [plan]})])

    def test_how_old_a_document_is(self):
        for question in ("وثائق أقدم من سنة", "الوثائق اللي لها أكثر من سنة"):
            with self.subTest(question=question):
                found = self.leaves(self.ask(question, report({"field": "modified", "operator": "less_than", "value": "2025-12-30"}))[0])
                self.assertEqual(["created"], [item["field"] for item in found])

    def test_what_we_did(self):
        for question, field, value, operator in (("كم وثيقة أتلفناها؟", "حالة الوثيقة", "تم الاتلاف", "equals"), ("الوثائق اللي ما تأرشفت", "هل تريد ارشفة الوثيقة؟", "نعم", "not_equals")):
            with self.subTest(question=question):
                self.assertEqual([leaf(field, value, operator)], self.alone(question))


if __name__ == "__main__":
    unittest.main()
