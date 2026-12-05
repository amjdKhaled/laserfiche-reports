import unittest
from clarification_options import selected_option, clarification

class SelectionTests(unittest.TestCase):
    context = {'question': 'كم وثيقة حتى 2036؟', 'prompt': 'هل تقصد؟\n1. حقل «الأول»\n2. حقل «الثاني»'}

    def test_arabic_and_western_menu_numbers(self):
        for text in ('2', '٢', '۲', ' 2 '):
            self.assertEqual(selected_option(text, self.context), 'حقل «الثاني»')

    def test_full_question_is_not_replaced(self):
        for text in ('اعرض 2 وثيقة', '2036', 'الثاني حتى 2036', '0', '3'):
            self.assertIsNone(selected_option(text, self.context))

    def test_no_pending_menu_or_duplicate_number(self):
        self.assertIsNone(selected_option('2', None))
        self.assertIsNone(selected_option('2', {'prompt': '2. one\n2. two'}))

    def test_generated_choices_are_selectable(self):
        prompt = clarification('تاريخ العقد', {'fields': [{'name': 'تاريخ العقد'}]})
        self.assertEqual(selected_option('١', {'prompt': prompt}), 'حقل «تاريخ العقد»')
        self.assertIn('اكتب رقم الخيار', prompt)

class InlineOptionTests(unittest.TestCase):
    # The model's own clarification on 2026-12-03; the reply «أ» was taken as a new question.
    prompt = ('لا يوجد حقل «تاريخ الأرشفة» في المستودع. هل تقصد: (أ) وثائق **أُنشئت** في الأسبوع الماضي وحالة الأرشفة فيها «نعم»، '
              'أم (ب) وثائق **عُدِّلت** (آخر تعديل) في الأسبوع الماضي وحالة الأرشفة فيها «نعم»؟')

    def test_letters_ordinals_and_numbers_select_an_option(self):
        context = {'question': 'ماهي الوثائق اللتي تم ارشفتها في الاسبوع الماضي؟', 'prompt': self.prompt}
        for reply in ('أ', 'ا', '(أ)', 'الأول', 'الخيار الأول', '1', '١'):
            self.assertIn('أُنشئت', selected_option(reply, context))
        for reply in ('ب', 'الثانية', 'التاني', '2', 'second'):
            self.assertIn('عُدِّلت', selected_option(reply, context))

    def test_other_replies_are_no_selection(self):
        context = {'question': 'س', 'prompt': self.prompt}
        for reply in ('ج', '3', 'وثائق الأسبوع الماضي', 'أنشئت'):
            self.assertIsNone(selected_option(reply, context))

    def test_letters_also_pick_from_a_numbered_menu(self):
        self.assertEqual('حقل «الثاني»', selected_option('ب', SelectionTests.context))


if __name__ == '__main__':
    unittest.main()
