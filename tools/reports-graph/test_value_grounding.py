import unittest

from value_grounding import ground_field_values, mentioned_value, value_hits

ACTION = ["تم فهرسة الوثيقة", "تم رفض فهرسة الوثيقة", "تحت الاجراء"]
CATALOG = {
    "templates": ["القرار", "المركز الوطني للوثائق و المحفوظات"],
    "tags": [{"name": "تم القبول"}],
    "fields": [
        {"name": "إ جراء الوثيقة", "fieldType": "List", "listValues": ACTION},
        {"name": "إجراء   الوثيقة", "fieldType": "List", "listValues": ACTION},
        {"name": "هل تريد ارشفة الوثيقة؟", "fieldType": "List", "listValues": ["تحت الإجراء", "نعم", "لا"]},
        {"name": "حالة المعاملة", "fieldType": "List", "listValues": ["تحت الإجراء / In Progress", "قبول / Approved"]},
        {"name": "حالة الطلب", "fieldType": "String"},
        {"name": "التصنيف", "fieldType": "List", "listValues": ["الواردة", "قبول"]},
    ],
}
GLOSSARY = [{"words": ["مؤرشفة", "مؤرشف", "اتأرشفت", "archived"],
             "condition": {"field": "هل تريد ارشفة الوثيقة؟", "operator": "equals", "value": "نعم"}}]
UNDER_ACTION = {"logic": "or", "conditions": [
    {"field": "إ جراء الوثيقة", "operator": "equals", "value": "تحت الاجراء"},
    {"field": "إجراء   الوثيقة", "operator": "equals", "value": "تحت الاجراء"},
    {"field": "هل تريد ارشفة الوثيقة؟", "operator": "equals", "value": "تحت الإجراء"},
    {"field": "حالة المعاملة", "operator": "equals", "value": "تحت الإجراء / In Progress"},
]}
ARCHIVED = {"field": "هل تريد ارشفة الوثيقة؟", "operator": "equals", "value": "نعم"}


def plan(filters=None, **extra):
    return {"operation": "search", "folderName": None, "requiresFilter": False, "filters": filters, **extra}


def ground(question, planned=None):
    return ground_field_values(planned or plan(), question, CATALOG, GLOSSARY)


class ListChoiceTests(unittest.TestCase):
    def test_value_selects_every_list_field_offering_it(self):
        self.assertEqual(UNDER_ACTION, ground("ما هي الوثائق التي حالتها تحت الاجراء")["filters"])

    def test_spelling_and_attached_letters_do_not_matter(self):
        self.assertEqual(UNDER_ACTION, ground("كام وثيقة لسه تحت الإجراء؟")["filters"])
        self.assertEqual(UNDER_ACTION, ground("ماهي الوثائق اللتي لاتزال تحت الاجراء")["filters"])

    def test_english_part_of_a_bilingual_choice(self):
        self.assertEqual({"field": "حالة المعاملة", "operator": "equals", "value": "تحت الإجراء / In Progress"},
                         ground("documents in progress")["filters"])

    def test_replaces_the_models_guess_and_keeps_its_date(self):
        month = {"field": "created", "operator": "in_period", "value": "2026-10"}
        guessed = {"logic": "and", "conditions": [
            {"field": "إجراء   الوثيقة", "operator": "equals", "value": "تحت الاجراء"},
            {"field": "حالة الطلب", "operator": "contains", "value": "تحت الاجراء"}, month]}
        grounded = ground("الوثائق اللي تحت الاجراء في أكتوبر 2026", plan(guessed))
        self.assertEqual({"logic": "and", "conditions": [month, UNDER_ACTION]}, grounded["filters"])
        self.assertTrue(grounded["requiresFilter"])

    def test_negated_value_stays_with_the_planner(self):
        planned = plan()
        self.assertIs(planned, ground_field_values(planned, "الوثائق اللي مش تحت الاجراء", CATALOG, GLOSSARY))
        self.assertIsNone(mentioned_value("documents that are not in progress", CATALOG))

    def test_folder_and_tag_names_are_not_values(self):
        planned = plan(folderName="الواردة")
        self.assertIs(planned, ground_field_values(planned, "الوثائق في مجلد الواردة", CATALOG, GLOSSARY))
        planned = plan({"tag": "تم القبول", "operator": "has_tag"})
        self.assertIs(planned, ground_field_values(planned, "الوثائق اللي عليها وسم تم القبول", CATALOG, GLOSSARY))

    def test_name_after_a_folder_or_template_word_is_no_value(self):
        self.assertIsNone(mentioned_value("اعطيني تقرير عن الوثائق الموجودة في مجلد الوارد", CATALOG))
        self.assertIsNone(mentioned_value("الوثائق اللي قالبها قبول", CATALOG))

    def test_feminine_ending_matches_the_choice(self):
        catalog = {"fields": [{"name": "حالة الوثيقة", "listValues": ["جاهز للاتلاف"]}]}
        self.assertEqual(("جاهز للاتلاف", [("حالة الوثيقة", "جاهز للاتلاف")]), mentioned_value("كم وثيقة جاهزة للإتلاف؟", catalog))
        guessed = plan({"field": "اجراء الوثيقة", "operator": "equals", "value": "إتلاف"})
        self.assertEqual({"field": "حالة الوثيقة", "operator": "equals", "value": "جاهز للاتلاف"},
                         ground_field_values(guessed, "كم وثيقة جاهزة للإتلاف؟", catalog, [])["filters"])

    def test_generic_yes_is_no_value(self):
        self.assertIsNone(mentioned_value("هل يوجد وثائق نعم", CATALOG))

    def test_two_different_values_stay_with_the_planner(self):
        self.assertIsNone(mentioned_value("الوثائق تحت الاجراء او قبول", CATALOG))

    def test_two_values_of_one_field_are_either_value(self):
        catalog = {"fields": [{"name": "الأولوية", "fieldType": "List", "listValues": ["منخفضة", "عالية", "حرجة"]},
                              {"name": "البلد المستضيفة", "fieldType": "List", "listValues": ["قطر / Qatar", "تركيا / Türkiye"]}]}
        either = lambda field, *values: {"logic": "or", "conditions": [{"field": field, "operator": "equals", "value": v} for v in values]}
        self.assertEqual(either("الأولوية", "حرجة", "عالية"),
                         ground_field_values(plan(), "الطلبات الحرجة أو العالية الأولوية", catalog, [])["filters"])
        self.assertEqual(either("البلد المستضيفة", "تركيا / Türkiye", "قطر / Qatar"),
                         ground_field_values(plan(), "البلد المستضيفة فيها تركيا أو قطر", catalog, [])["filters"])
        # A three-letter value counts only beside its field's name.
        self.assertIsNone(ground_field_values(plan(), "وثائق عن قطر", catalog, [])["filters"])
        self.assertEqual({"field": "الأولوية", "operator": "not_equals", "value": "منخفضة"},
                         ground_field_values(plan(), "الطلبات اللي أولويتها مو منخفضة", catalog, [])["filters"])

    def test_the_field_the_question_names(self):
        catalog = {"fields": [{"name": name, "fieldType": "List", "listValues": ["المشتريات", "وثائق الإسكان"]}
                              for name in ("الإدارة", "الإدارة المالكة للوثيقة", "التصنيف الرئيسي للوثيقة*", "التصنيف الفرعي للوثيقة*")]}
        fields = lambda question: sorted({leaf["field"] for leaf in (lambda f: f.get("conditions") or [f])(
            ground_field_values(plan(), question, catalog, [])["filters"])})
        self.assertEqual(["الإدارة المالكة للوثيقة"], fields("الوثائق اللي الإدارة المالكة لها المشتريات"))
        self.assertEqual(["التصنيف الرئيسي للوثيقة*"], fields("الوثائق اللي التصنيف الرئيسي حقها وثائق الإسكان"))
        self.assertEqual(["التصنيف الرئيسي للوثيقة*", "التصنيف الفرعي للوثيقة*"], fields("كم وثيقة تصنيفها وثائق الإسكان؟"))

    def test_only_document_searches(self):
        planned = plan(operation="folders")
        self.assertIs(planned, ground_field_values(planned, "مجلدات تحت الاجراء", CATALOG, GLOSSARY))


class GlossaryTests(unittest.TestCase):
    def test_archived_means_the_archive_field_is_yes(self):
        self.assertEqual(ARCHIVED, ground("الوثائق المؤرشفة")["filters"])
        self.assertEqual(ARCHIVED, ground("how many archived documents are there?")["filters"])

    def test_what_are_is_a_question_not_a_negation(self):
        self.assertEqual(ARCHIVED, ground("ما هي الملفات المؤرشفة ؟")["filters"])
        self.assertEqual(ARCHIVED, ground("ما هى الوثائق المؤرشفة")["filters"])
        self.assertEqual(ARCHIVED, ground("ما هو الملف المؤرشف")["filters"])
        self.assertEqual(UNDER_ACTION, ground("ما هي الملفات تحت الاجراء")["filters"])

    def test_archived_keeps_the_template(self):
        template = {"field": "template", "operator": "equals", "value": "القرار"}
        guessed = {"logic": "and", "conditions": [template, {"field": "حالة الطلب", "operator": "equals", "value": "مؤرشفة"}]}
        self.assertEqual({"logic": "and", "conditions": [template, ARCHIVED]},
                         ground("القرارات المؤرشفة", plan(guessed))["filters"])

    def test_unasked_model_condition_goes(self):
        guessed = {"logic": "and", "conditions": [{"field": "Status", "operator": "equals", "value": "تم الارشفة"}]}
        self.assertEqual(ARCHIVED, ground("الوثائق المؤرشفة", plan(guessed))["filters"])

    def test_plural_noun_names_its_template(self):
        glossary = GLOSSARY + [{"words": ["القرارات"], "condition": {"field": "template", "operator": "equals", "value": "القرار"}}]
        template = {"field": "template", "operator": "equals", "value": "القرار"}
        grounded = ground_field_values(plan(ARCHIVED), "ارسلي لي قائمة في القرارات المؤرشفة", CATALOG, glossary)
        self.assertEqual({"logic": "and", "conditions": [template, ARCHIVED]}, grounded["filters"])
        grounded = ground_field_values(plan(template=None), "كم عدد القرارات؟", {**CATALOG, "templates": ["التعميم"]}, glossary)
        self.assertIsNone(grounded["filters"])

    def test_negated_term_is_the_opposite_condition(self):
        # 2026-12-30: «ومو مؤرشفة» was answered with the archived documents.
        opposite = {**ARCHIVED, "operator": "not_equals"}
        for question in ("الوثائق اللي مش مؤرشفة", "ما هي الوثائق اللي مش مؤرشفة", "الملفات اللي ما اتأرشفت",
                         "كم وثيقة ومو مؤرشفة؟", "الوثائق غير المؤرشفة", "الوثائق اللي ما اتأرشفتش"):
            with self.subTest(question):
                self.assertEqual(opposite, ground(question, plan(ARCHIVED))["filters"])

    def test_conditions_joined_by_or_are_alternatives(self):
        status = {"field": "حالة المعاملة", "operator": "equals", "value": "قبول / Approved"}
        catalog = {**CATALOG, "fields": [f for f in CATALOG["fields"] if f["name"] != "التصنيف"]}
        planned = plan({"logic": "and", "conditions": [ARCHIVED, status]})
        self.assertEqual({"logic": "or", "conditions": [ARCHIVED, status]},
                         ground_field_values(planned, "الوثائق المؤرشفة أو اللي عليها قبول", catalog, GLOSSARY)["filters"])

    def test_term_needs_its_field(self):
        catalog = {**CATALOG, "fields": [f for f in CATALOG["fields"] if f["name"] != "هل تريد ارشفة الوثيقة؟"]}
        planned = plan()
        self.assertIs(planned, ground_field_values(planned, "الوثائق المؤرشفة", catalog, GLOSSARY))


class PassiveTagTests(unittest.TestCase):
    CATALOG = {"tags": [{"name": "تم الإعتماد"}, {"name": "تم القبول"}, {"name": "تم نشر الوثيقة"}],
               "fields": [{"name": "حالة المعاملة", "fieldType": "List", "listValues": ["قبول / Approved"]}]}

    def ground(self, question):
        return ground_field_values({"operation": "search", "filters": None}, question, self.CATALOG).get("filters")

    def test_a_passive_word_is_its_tag(self):
        self.assertEqual({"tag": "تم الإعتماد", "operator": "has_tag"}, self.ground("الوثائق المعتمدة"))
        self.assertEqual({"tag": "تم الإعتماد", "operator": "not_tag"}, self.ground("الوثائق غير المعتمدة"))
        self.assertEqual({"tag": "تم نشر الوثيقة", "operator": "has_tag"}, self.ground("القرارات المنشورة"))

    def test_an_attached_and_is_no_part_of_the_word(self):
        self.assertEqual(["حالة المعاملة"], [hit["pairs"][0][0] for hit in value_hits("المعاملات العاجلة ومقبولة", self.CATALOG)])
        self.assertEqual("تم الإعتماد", self.ground("الوثائق القديمة ومعتمدة")["tag"])

    def test_a_list_value_comes_first(self):
        self.assertEqual("حالة المعاملة", self.ground("المعاملات المقبولة")["field"])
        self.assertIsNone(self.ground("كل الوثائق"))


class PluralValueTests(unittest.TestCase):
    CATALOG = {"fields": [{"name": "نوع الطلب", "fieldType": "List", "listValues": ["مشكلة دفع", "شكوى"]}, {"name": "التصنيف", "fieldType": "List", "listValues": ["وثائق المستودعات"]},
                          {"name": "مكان الاستلام", "fieldType": "List", "listValues": ["الوارده"]}, {"name": "السرية", "fieldType": "List", "listValues": ["سري", "سري للغاية"]}]}

    def test_a_plural_is_its_value(self):
        self.assertEqual([[("نوع الطلب", "مشكلة دفع")]], [hit["pairs"] for hit in value_hits("مشاكل الدفع اللي وصلتنا هالأسبوع", self.CATALOG)])
        self.assertEqual([], value_hits("وثائق المستودع", self.CATALOG))

    def test_received_from_someone_is_no_place(self):
        self.assertEqual([], value_hits("المعاملات الواردة من الموظف أمير", self.CATALOG))
        self.assertEqual(1, len(value_hits("وثائق مكان الاستلام الواردة", self.CATALOG)))

    def test_top_secret_beside_its_field_name_is_one_condition(self):
        plan = ground_field_values({"operation": "search", "filters": None}, "كم وثيقة مستوى سريتها سري للغاية؟", self.CATALOG)
        self.assertEqual({"field": "السرية", "operator": "equals", "value": "سري للغاية"}, plan["filters"])


class DoneToItTests(unittest.TestCase):
    FIELDS = {"fields": [{"name": "حالة المعاملة", "fieldType": "List", "listValues": ["قبول / Approved", "رفض / Rejected"]}]}

    def test_done_to_it_says_the_same_as_the_passive_word(self):
        # Live model: «كم معاملة تمت الموافقة عليها؟» planned Status = «موافق» (2026-12-30).
        for question, value, negated in (("كم معاملة تمت الموافقة عليها؟", "قبول / Approved", False), ("المعاملات اللي تم رفضها", "رفض / Rejected", False),
                                         ("المعاملات الموافق عليها", "قبول / Approved", False), ("المعاملات اللي ما تمت الموافقة عليها", "قبول / Approved", True)):
            with self.subTest(question=question):
                hits = value_hits(question, self.FIELDS)
                self.assertEqual([([("حالة المعاملة", value)], negated)], [(hit["pairs"], hit["negated"]) for hit in hits])

    def test_added_or_tagged_is_no_value(self):
        for question in ("الوثائق اللي تم إنشاؤها أمس", "وثائق عليها وسم تم الرفض", "الوثائق اللي تم رفعها"):
            with self.subTest(question=question):
                self.assertEqual([], value_hits(question, self.FIELDS))


if __name__ == "__main__":
    unittest.main()
