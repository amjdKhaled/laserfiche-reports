"""The last check before a plan runs: every condition the question states is in the plan, and every condition in the
plan comes from the question.

The owner's rule (2026-12-30): a right answer, or a clear «not available»; never a wrong number without a word. On the
first 100 new questions qwen3:8b answered «ابغى كل التعاميم» with the decisions and four more invented reports, «كم معاملة
مقبولة هالشهر؟» with Status = «I:1», and named a template that does not exist as if it did; the reviewer model accepted
all of them. So this check does not ask a model.
"""
import json
import re

from calendar_grounding import _CREATED_WORDS, _MODIFIED_WORDS, _MONTHS, normalize_arabic, passive_root, period_field, said_time, word_root, written_date_field
from catalog_grounding import (_TEMPLATE_CUE, mentioned_tags, template_mentions, unknown_variant, written_template, plural_template,
                               without_template)
from file_type_grounding import file_types
from month_grounding import month_numbers, states_period
from page_grounding import page_condition
from scope_grounding import folder_scope
from value_grounding import _blank, _field_name_spans, condition_leaves, glossary_conditions, negated_conditions, value_hits, GLOSSARY

_VARIANTS = {"ا": "[اأإآ]", "ه": "[هة]", "ي": "[يىئ]", "و": "[وؤ]"}


def _spelled(word):
    """A normalized word as the user may have written it."""
    return "".join(_VARIANTS.get(char, re.escape(char)) for char in word)


_W = r"(?<!\w)"
_E = r"(?!\w)"
_WHO = r"(?:مين|من|منو|منهو|who)"
# What Laserfiche holds but this product cannot read yet, and requests it never carries out. Each has its own answer:
# (pattern, words of a field name that make it an ordinary condition, reason).
_UNSUPPORTED = (
    # «وش تقدر تسوي؟» was answered «لم أستطع تطبيق: تقدر، تسوي» (2026-12-31).
    (r"^(?:(?:طيب|مرحبا|اهلا|السلام\s+عليكم|hi|hello)\s*[،,]?\s*)?(?:(?:وش|ايش|شو|ايه|ماذا|ما|بماذا|بايش|في\s+ايش|what)\s+(?:هي\s+|هو\s+)?(?:الاشياء\s+)?(?:اللي\s+|الذي\s+)?(?:ممكن\s+|بت?|can\s+you\s+)?(?:تقدر|تستطيع|يمكنك|تعرف|تسوي|تعمل|تفعل|تساعدني|do)(?:\s+(?:تسوي|تعمل|تفعل|تساعدني|تجاوب|تطلع|تقدم))?(?:\s*(?:لي|فيه|عليه|به))?|كيف\s+(?:تقدر\s+)?تساعدني|(?:مين|من)\s+انت|help|مساعده)\s*[؟?.!]*$",
     (), None, "أعرض وثائق المستودع وأعدادها، وأجمّعها وأرتّبها حسب القالب أو الحقول أو الوسوم أو المجلد أو التاريخ. أمثلة: كم وثيقة مؤرشفة هذا الشهر، الوثائق السرية هذه السنة، عدد الوثائق في كل قالب."),
    (r"^(?:(?:لو\s+سمحت|من\s+فضلك|ممكن|ابي|ابغي|عايز|please)\s+)?(?:احذف|احذفلي|امسح|امسحلي|انقل|انقللي|عدل|عدلي|اضف|ضيف|ارفع|اطبع|اعتمد|ارفض|وافق|delete|remove|move|rename|upload|approve|reject)" + _E,
     (), None, "التقارير للقراءة فقط: لا يمكنها حذف الوثائق أو نقلها أو تعديلها أو إضافتها أو طباعتها. نفّذ ذلك من Laserfiche مباشرة."),
    (_W + _WHO + r"\s+(?:اللي\s+|الذي\s+)?(?:فتح|فتحت|طبع|طبعت|نزل|حمل|شاف|اطلع|قرا|صدر|opened|printed|downloaded|viewed|exported)" + _E + r"|" +
     _W + r"(?:اتفتحت|انفتحت|اتطبعت|انطبعت|طبعها|فتحها|(?:تم|تمت)\s+(?:طباعتها|فتحها|تنزيلها|تحميلها|الاطلاع\s+عليها)|سجل\s+(?:ال)?تدقيق|audit\s+trail)" + _E,
     (), "audit",
     "معرفة من فتح الوثائق أو طبعها أو نزّلها تحتاج إلى سجل التدقيق، وهو غير مربوط بالتقارير حاليًا."),
    (_W + _WHO + r"\s+(?:اللي\s+|الذي\s+)?(?:عدل|عدلت|حدث|modified|edited|changed|updated)" + _E + r"|" +
     _W + r"(?<!محد )(?<!ماحد )(?<!احد )(?<!ما )(?<!لم )(?:عدلها|عدله|عدلهم|حدثها|(?:ال)?معدله\s+(?:بواسطه|من\s+قبل)|(?:تعديلها|تحديثها)\s+(?:بواسطه|من\s+قبل)|(?:modified|edited|updated)\s+by)" + _E,
     (), None,
     "اسم الشخص الذي عدّل الوثيقة غير متاح في التقارير حاليًا. المتاح: تاريخ آخر تعديل، واسم من أنشأ الوثيقة."),
    (_W + r"(?:ال)?(?:محجوزه|محجوز|محجوزين|مسحوبه\s+للتعديل|مقفوله\s+للتعديل|checked[\s-]*out)" + _E, (), None,
     "الوثائق المحجوزة للتعديل (Check Out) غير متاحة في التقارير حاليًا."),
    (_W + r"(?:[وفبل]?(?:ال)?(?:حجم|حجما|حجمها|حجمه|احجام|ميجا|ميجابايت|كيلوبايت|جيجا|جيجابايت|مساحه|مساحتها)|mb|gb|kb|megabytes?|file\s+size|largest\s+files?)" + _E,
     ("حجم", "مساحه", "size"), None,
     "حجم الملفات غير متاح في التقارير حاليًا. المتاح: عدد الصفحات ونوع الملف."),
    (_W + r"(?:حسب|بحسب|لكل|توزيع|by|per)\s+(?:ال)?(?:وسم|وسوم|تاج|تاغ|تاجات|tags?)" + _E + r"(?!\s+(?:تم|test|error)" + _E + r")|" + _W + r"(?:اكثر|اكتر)\s+(?:ال)?(?:وسم|وسوم|تاج|تاغ)" + _E,
     (), None, "التوزيع حسب الوسوم غير متاح في التقارير حاليًا. المتاح: السؤال عن وسم واحد، مثل: كم وثيقة عليها وسم تم الإعتماد؟"),
    (_W + r"(?:(?:ل|ب|بال|لل|ال)?(?:توقيع|تواقيع|امضاء)|(?:ت|ي)وقع|موقعه\s+من|signatures?|signed)" + _E,
     ("توقيع", "امضاء"), None, "حالة توقيع الوثائق غير متاحة في التقارير حاليًا."),
    (_W + r"(?:(?:غير\s+)?(?:ال)?(?:موقعه|موقع|موقعين)\s+(?:رقمي|رقميا|الكتروني|الكترونيا)|غير\s+(?:ال)?موقعه|(?:ال)?توقيع\s+(?:ال)?(?:رقمي|الكتروني)|unsigned|digitally\s+signed|digital\s+signatures?)" + _E,
     ("توقيع",), None, "حالة التوقيع الرقمي للوثائق غير متاحة في التقارير حاليًا."),
    (_W + r"(?:(?:اكثر|اكتر)\s+من\s+(?:نسخه|اصدار|اصداره|version)|(?:ال)?(?:نسخ|اصدارات)\s+(?:ال)?(?:سابقه|قديمه)|عدد\s+(?:ال)?(?:نسخ|اصدارات)|(?:more\s+than\s+one|previous)\s+versions?)" + _E,
     ("الاصدار السابق",), None, "إصدارات الوثيقة (Versions) غير متاحة في التقارير حاليًا."),
    (r"^(?!.*" + _W + r"(?:حسب|بحسب|لكل|توزيع|by|per)" + _E + r").*" + _W + r"[وب]?(?:ال)?(?:نسبه|نسب|كنسبه|percentage|percent)" + _E, ("نسبه",), None,
     "حساب النسبة المئوية غير متاح في التقارير حاليًا. اسأل عن العددين، مثل: كم وثيقة مؤرشفة وكم وثيقة في المستودع؟"),
    (_W + r"(?:حسب|بحسب|لكل|كل|توزيع|انواع|by|per)\s+(?:ال)?(?:(?:نوع|انواع|صيغه|صيغ)\s+(?:ال)?(?:ملف|ملفات)|امتداد|امتدادات|صيغه|file\s+types?|extensions?)" + _E,
     ("امتداد", "نوع الملف"), None,
     "التوزيع حسب نوع الملف غير متاح في التقارير حاليًا. المتاح: السؤال عن نوع واحد، مثل: كم وثيقة PDF؟"),
    (_W + _WHO + r"\s+(?:اللي\s+)?(?:يقدر|بيقدر|يقدرون|يستطيع|مسموح|مسموحله|له\s+صلاحيه|عنده\s+صلاحيه|can\s+(?:access|open|see|view|edit))" + _E + r"|" +
     _W + r"(?:ال)?(?:صلاحيات|permissions?|access\s+rights)" + _E, ("صلاحي",), None,
     "صلاحيات المستخدمين على الوثائق والمجلدات غير متاحة في التقارير. كل مستخدم يرى ما هو مسموح له فقط."),
    (_W + r"(?:(?:واقفه|واقف|متوقفه|متوقف|معلقه|متعطله|موجوده)\s+عند\s+(?:مين|من|منو)|عند\s+(?:مين|منو)|سير\s+العمل|workflows?|متوسط\s+(?:مده|وقت|زمن)\s+(?:ال)?(?:انجاز|معالجه|اعتماد))" + _E,
     (), None,
     "خطوات سير العمل، مثل من عنده المعاملة الآن أو مدة إنجازها، غير متاحة في التقارير حاليًا. المتاح: حالة المعاملة المحفوظة في حقول الوثيقة."),
    # «بدون وسوم» counted the whole repository (2026-12-30). «بدون وسم تم الإعتماد» names its tag and is searched.
    (_W + r"(?:(?:بدون|بلا|من\s+غير|مالها|ماعليها|ملهاش|معليهاش|بلاش|عليها|عليه|لها|فيها|without|no|any)\s+(?:اي\s+)?(?:وسوم|تاجات|تاغات|tags)|"
     r"(?:بدون|بلا|من\s+غير|مالها|ماعليها|عليها|لها|فيها|اي|without|any)\s+(?:اي\s+)?(?:وسم|تاج|تاغ|tag)(?=\W*$))" + _E + r"(?!\s+(?:تم|test)" + _E + r")",
     (), None, "البحث عن الوثائق التي بدون وسوم، أو التي عليها أي وسم، غير متاح في التقارير حاليًا. المتاح: السؤال عن وسم محدد، مثل: الوثائق التي ليس عليها وسم تم الإعتماد."),
    (r"^(?:\S+\s+){0,3}?(?:ارسل|ابعت|رسل|دز|حول|send|email|mail)(?:لي|لنا|له|لها|ها|ه)?\s.*(?:علي|عبر|ب|بال|الي|لل|to|by|via)\s*(?:ال)?(?:ايميل|ايميلي|بريد|بريدي|واتس|واتساب|whatsapp|e-?mail)" + _E,
     (), None, "إرسال التقارير بالبريد أو الواتساب غير متاح. اعرض التقرير هنا ثم صدّره من الصفحة وأرسله بنفسك."),
    (r"^(?!.*" + _W + r"(?:[وفبل]?(?:ال)?(?:وثيقه|وثائق|ملف|ملفات|طلب|طلبات|معامله|معاملات|قرار|قرارات|تعاميم)|رفع|اضاف|وقع|اعتمد)" + _E + r")"
     r"(?:طيب\s+)?(?:(?:مين|منو|من|من\s+هو|من\s+هي|(?:وش|ايش|شو|ايه|ما|ما\s+هو)\s+اسم|اسم|who\s+is(?:\s+the)?)\s+(?:هو\s+|هي\s+)?(?:ال)?(?:مدير|مديره|رئيس|نائب|وزير|سكرتير|manager|director|head)|"
     r"(?:وش|ايش|شو|ايه|كم|ما|ما\s+هو|what\s+is)\s+(?:هو\s+)?(?:رقم\s+(?:جوال|هاتف|موبايل|تليفون|تلفون|هويه)|ايميل|راتب|عمر))" + _E,
     (), None, "التقارير تعرض الوثائق وأعدادها، ولا تجيب عن معلومات الأشخاص مثل اسم المدير أو رقم الهاتف. يمكنك طلب الوثائق نفسها، مثل: وثائق الموارد البشرية."),
    (_W + r"(?:ال)?فرق\s+(?:بين|في)\s+(?:ال)?(?:عدد|اعداد)" + _E, (), None,
     "حساب الفرق بين عددين غير متاح في التقارير حاليًا. اسأل عن العددين، مثل: كم تعميم وكم قرار هذه السنة؟"),
    (r"^(?:طيب\s+)?(?:اشرح(?:لي)?\s+(?:لي\s+)?)?(?:(?:وش|ايش|شو|ايه|ما|ماهو|ماهي|يعني|what\s+is\s+the|what\s+does)\s+)?(?:هو\s+|هي\s+)?(?:(?:ال)?فرق\s+بين|(?:ال)?معني|تعريف|(?:ال)?مقصود|(?<=وش\s)يعني|(?<=ايش\s)يعني|(?<=شو\s)يعني|(?<=ايه\s)يعني|difference\s+between|meaning\s+of)" + _E + r"|"
     r"^(?:كيف|ازاي|how)\s+(?:(?:do|can|to)\s+)?(?:i\s+)?(?:اقدر\s+|ممكن\s+)?(?:اسوي|اضيف|ارفع|احذف|اعمل|استخدم|ارسل|اطبع|اعدل|انقل|ابحث|ادخل|add|upload|delete|use|print|move|edit)" + _E,
     (), None, "التقارير تعرض الوثائق وأعدادها، ولا تشرح المصطلحات أو طريقة استخدام النظام. اسأل عن الوثائق نفسها، مثل: كم تعميم وكم قرار هذه السنة؟"),
    (r"^(?!.*" + _W + r"(?:[وفبل]?(?:ال)?(?:وثيقه|وثائق|ملف|ملفات))" + _E + r").*" + _W + r"(?:ال)?(?:حقول|fields)\s+(?:\S+\s+){0,4}?(?:[وفبل]?(?:ال)?(?:قالب|تمبلت|كرت|template))" + _E, (), None,
     "حقول كل قالب على حدة غير متاحة في التقارير حاليًا. المتاح: كل حقول المستودع، أو قائمة القوالب، مثل: ما الحقول المتاحة؟"),
    # «وش أكثر أولوية متكررة؟» asks for a count per priority, not for duplicates.
    (r"^(?!.*" + _W + r"(?:ال)?(?:اكثر|اكتر|اقل)\s+(?:(?!(?:ال)?(?:وثيقه|وثائق|ملف|ملفات))\w+\s+){0,3}(?:متكرر|تكرار)).*" + _W + r"(?:ال)?(?:مكرره|مكرر|مكررات|متكرره|تكرار|duplicates?|duplicated)" + _E, ("تكرار", "مكرر"), None,
     "كشف الوثائق المكررة غير متاح في التقارير حاليًا."),
)


def unsupported_request(question, catalog):
    """The answer to a question this product cannot answer yet («مين فتح الوثيقة؟», «أكبر الملفات حجمًا»), or None.
    The model searched the repository for such questions and showed a number that answered something else."""
    text = normalize_arabic(question)
    fields = [normalize_arabic(f["name"]) for f in catalog.get("fields") or []]
    for pattern, field_words, source, answer in _UNSUPPORTED:
        if not re.search(pattern, text):
            continue
        if source == "audit" and (catalog.get("auditTrail") or {}).get("status") == "available":
            continue
        # A repository with such a field can answer: «حجم الملف» as a metadata field.
        if field_words and any(word in name for word in field_words for name in fields if name in text):
            continue
        return answer
    return None


def text_date_request(question, catalog, today):
    """The answer to a period on a date the repository keeps as text, or None: «طلبات الإجازة اللي نهايتها في أكتوبر»,
    whose «تاريخ نهاية الإجازة» is a text field, was answered by the creation date (2026-12-30)."""
    if not today or not states_period(question, today) or period_field(question) is not None:
        return None
    kinds = {f["name"]: (f.get("fieldType") or "").lower() for f in catalog.get("fields") or []}
    dates = [name for name, kind in kinds.items() if kind in ("date", "datetime")]
    if written_date_field(question, dates):
        return None
    named = written_date_field(question, [name for name, kind in kinds.items() if kind == "string" and
                                          normalize_arabic(name).startswith("تاريخ") and not re.search(r"هـ\W*$", name)])
    if not named:
        return None
    near = [name for name in dates if normalize_arabic(name).startswith("تاريخ") and
            _related(re.sub(r"تاريخ|بدايه|نهايه", " ", normalize_arabic(name)), re.sub(r"تاريخ|بدايه|نهايه", " ", normalize_arabic(named)))][:3]
    return ("الحقل " + named + " محفوظ في Laserfiche كنص وليس كتاريخ، فلا يمكن البحث فيه بفترة. المتاح بدلًا منه: " +
            "، ".join([*near, "تاريخ إضافة الوثيقة"]) + ".")


# The name after «قالب»: up to four words, until the question goes on.
_NAME_END = {normalize_arabic(word) for word in """اللي التي الذي في من على عن الموجودة الموجوده موجود المؤرشفة المضافة المنشأة المعدلة انضافت
             وعليها وعليه عليها و أو او مع بدون حسب لكل خلال قبل بعد بين هالسنة هالشهر هالأسبوع اليوم أمس هذا هذه ولسه لسه وما ما مو غير""".split()}
_NO_NAME = {normalize_arabic(word) for word in """معين محدد واحد مستخدم مستخدمة استخدام استخداما فهرسة ارشفة متاحة موجودة عندنا له لها هو هي اسمه وش كل اي نفس
            فاضي فارغ الفهرسة الارشفة""".split()}


def _asked_template(question):
    """The template name the question writes after «قالب», or None when it writes none."""
    text = normalize_arabic(question)
    cue = re.search(_TEMPLATE_CUE + r"\s*:?\s*(?:(?:اسمه|اسمها|هو|هي|بتاعها|بتاعه|بتاعهم|حقها|حقه|الخاص\s+بها)\s+)?", text)
    if not cue or re.search(r"(?<!\w)(?:غير|بدون|بلا|مو|مش|كل|اي|لكل|حسب|كم|كام|اكثر|اكتر|اقل)\s+$", text[:cue.start()]):
        return None
    words = []
    for word in re.findall(r"\w+|[^\w\s]", text[cue.end():]):
        if not re.match(r"\w", word) or word in _NAME_END or word in _TIME or len(words) == 4:
            break
        words.append(word)
    return " ".join(words) if words and words[0] not in _NO_NAME and re.search(r"[\u0600-\u06FF]{3,}", words[0]) else None


def unknown_template(plan, question, catalog):
    """The answer to a plan that names a template the repository does not have («قالب العقود السنوية»), or None. The
    search for it finds nothing, which reads as «no such documents»."""
    templates = {normalize_arabic(name): name for name in catalog.get("templates") or []}
    if not templates or not re.search(_TEMPLATE_CUE, normalize_arabic(question)):
        return None
    asked = _asked_template(question)
    planned = [plan["template"]] if plan.get("template") else [
        str(leaf.get("value") or "") for leaf in plan_leaves(plan.get("filters")) if leaf.get("field") == "template" and leaf.get("operator") == "equals"]
    known = [name for name, _ in template_mentions(question, catalog)] + [written_template(question, catalog), plural_template(question, catalog)]
    if asked and len(planned) == 1 and not any(known) and normalize_arabic(planned[0]) in templates and _ARABIC.search(planned[0]) and not (
            _related(planned[0], asked) or _related(planned[0], question)):
        # «قالب عقود الصيانة» was answered with the documents of «طلب تصليح» and no word about it (2026-12-30). A Latin
        # name («قالب الموظفين» = Employees) is a translation no spelling can check.
        written = re.search(r"\s+".join(_spelled(word) for word in asked.split()), question)
        return ("لا يوجد في المستودع قالب باسم " + (written.group(0) if written else asked) + ". أقرب قالب موجود: " + planned[0] +
                ". اكتب السؤال باسم القالب الموجود، أو اسأل: ما القوالب المتاحة؟")
    for leaf in plan_leaves(plan.get("filters")):
        value = str(leaf.get("value") or "")
        if leaf.get("field") == "template" and leaf.get("operator") in ("equals", "not_equals") and value and normalize_arabic(value) not in templates:
            near = [name for key, name in templates.items() if _related(value, name)][:4]
            return ("لا يوجد في المستودع قالب باسم " + value + "." + (" القوالب القريبة: " + "، ".join(near) + "." if near else "") +
                    " اسأل: ما القوالب المتاحة؟ لعرض كل القوالب.")
    return None


# A question about order, comparison or grouping needs the planner: the code reads conditions only.
_SHAPE = re.compile(_W + r"[وف]?(?:ال)?(?:ترتيب|مرتبه|مرتب|رتب|رتبهم|اقدم|احدث|اخر|اول|اكثر|اكتر|اقل|اكبر|اصغر|اعلي|ادني|متوسط|معدل|مقارنه|قارن|"
                    r"نسبه|حسب|بحسب|لكل|توزيع|بين|مين|منو|متي|بيانات|معلومات|تفاصيل|محتوي|مكتوب|لخص|ملخص|مسار)" + _E)


_GROUPING = re.compile(_W + r"[وف]?(?:ال)?(?:حسب|بحسب|لكل|توزيع)" + _E)


def answerable_by_code(plan, question, catalog, today, groups=False):
    """Whether the conditions the code grounded are the whole question: no word is left over, no period is missing.
    groups: the words of a breakdown count as read when the plan has one («عدد المعاملات المرفوضة حسب الشهر»)."""
    text = normalize_arabic(question)
    grouped = groups and plan.get("operation") == "group" and len(plan.get("groupFields") or []) == 1 and len(_GROUPING.findall(text)) == 1
    if grouped:
        text = _GROUPING.sub(" ", text)
    if _SHAPE.search(text) or not _asked_in_arabic(question, catalog):
        return False
    leaves = plan_leaves(plan.get("filters"))
    if not (leaves or plan.get("template") or plan.get("folderName") or grouped):
        return False
    if today and states_period(question, today) and not any(_is_date(leaf) for leaf in leaves):
        return False
    return not lost_conditions(question, catalog, plan) and not unexplained_words(question, catalog, plan)


def unknown_name(question, catalog):
    """The answer to a question about a template that does not exist, or None."""
    variant = unknown_variant(question, catalog)
    if variant:
        base = normalize_arabic(variant[0])
        others = [name for name in catalog.get("templates") or [] if normalize_arabic(name).startswith(base)]
        return (f"لا يوجد في المستودع قالب باسم {variant[0]} ({variant[1]}). الموجود: " + "، ".join(others) +
                ". اكتب السؤال باسم القالب الموجود.")
    return None


_OPEN_STATE = re.compile(_W + r"(?:ال)?(?P<noun>معامله|معاملات)\s+(?:(?:اللي|التي)\s+)?(?:(?:هي|لسه|لساها|مازالت|لازالت)\s+)?(?P<state>(?:ال)?(?:معلقه|مفتوحه))" + _E)


def unknown_state(question, catalog):
    """The answer to «المعاملات المعلقة» and «كم معاملة مفتوحة؟» where no status has that name, or None. Each run guessed
    another field: «قيد التدقيق», «تم رفع الطلب», «Tracking Status» (2026-12-31)."""
    match = _OPEN_STATE.search(normalize_arabic(question))
    if not match:
        return None
    root = re.sub(r"^ال|ه$", "", match.group("state"))
    fields = [f for f in catalog.get("fields") or [] if f.get("listValues") or f.get("usedValues")]
    values = [value for f in fields for value in [*(f.get("listValues") or []), *(f.get("usedValues") or [])]] + [tag["name"] if isinstance(tag, dict) else tag for tag in catalog.get("tags") or []]
    if any(root in normalize_arabic(value) for value in values):
        return None
    field = next((f for f in fields if normalize_arabic(f["name"]).replace("_", " ") in ("حاله المعامله", "حاله المعاملات")), None)
    if field is None:
        return None
    states = [value.split("/")[0].strip() for value in dict.fromkeys([*(field.get("listValues") or []), *(field.get("usedValues") or [])])][:8]
    word = re.search(r"\S*" + root + r"\S*", question)
    word = re.sub(r"[؟?.!،]+$", "", word.group(0)) if word else match.group("state")
    return f"لا توجد حالة باسم {word} في حقل {field['name']}. الحالات الموجودة: " + "، ".join(states) + f". اكتب السؤال بواحدة منها، مثل: المعاملات {states[0]}."


# Words that ask, connect or name documents in general; they state no condition.
_PLAIN = set("""
وش ايش شو شنو ايه ماذا ما ماهي ماهو هي هو هم كم كام عدد اعداد اجمالي مجموع مين من منو اي هل وين فين اين متي ليه كيف
ابي ابغي ابغا ابا اريد عايز عاوز عاوزه عايزه ودي اعطني عطني اعطيني عطيني جيب جيبلي هات هاتلي طلع طلعلي وريني ورني ورينا شف شفلي دور دورلي اعرض اعرضلي عرض
ارسل ارسلي ابعت ابعتلي قائمه قايمه لسته جدول تقرير كشف بيان احصائيه احصائيات ممكن لو سمحت فضلك رجاء بس فقط كمان ايضا طيب الحين الان حاليا دلوقتي
اللي التي الذي اللتي اللذي الذين الي في على علي عن مع عند عندنا عندي لنا لي لها له لهم تعطيني تعطينا يعطيني تطلع تطلعلي تجيب تجيبلي توريني توريها تعرض تعرضلي اشوف نشوف شوف اطالع نطالع اطلع اراجع نراجع اعرفلي ودي نبغي نبي ناحيه حيث جهه عدا ماعدا باستثناء الا بخلاف استثناء مرفوع مرفوعه انرفعت انرفع اترفعت مضاف مضافه مضافين مستوي مستواها درجه درجتها فيها فيه فيهم عليها عليه منها منهم حقها حقه حق حقت بتاعها بتاعه بتاع بتاعت بتاعتها تبع الخاصه الخاص
كل جميع كافه بعض او و ان انه اذا قد لقد تم تمت يتم كان كانت يكون تكون لسه لازال لاتزال مازال ماتزال بعد حتي حتى هذا هذه هذي هاذي هاذا ذا ذي ده دي دا دول تلك ذلك
وثيقه وثائق وثايق مستند مستندات ملف ملفات ورق اوراق معامله معاملات طلب طلبات عنصر عناصر محتويات محتوي نتائج نتيجه سجل سجلات
مستودع المستودع مخزن المخزن ريبو نظام النظام لايزرفيش لايزرفيتش موجود موجوده موجودين الموجوده الموجود يوجد توجد متاحه متاح المتاحه
قالب قوالب تمبلت تمبليت تيمبلت كرت كارت كروت بطاقه فهرسه ارشفه وسم وسوم تاج تاغ مجلد مجلدات فولدر فولدرات دوسيه حقل حقول خانه قيمه قيمته قيمتها حاله حالتها حالته نوع نوعها نوعه اسم اسمها اسمه بعنوان رقم رقمها رقمه برقم رقمي
داخل بداخل جوا جوه تحته تحتها تحت وما فرعيه الفرعيه تخص يخص تتبع يتبع متعلقه المتعلقه بخصوص
غير مش مو مب موب لا لم لن ليس ليست بدون بلا ماعليها مالها ملهاش مالهاش مفيهاش فاضي فاضيه فارغ فارغه ناقص ناقصه
حسب بحسب لكل توزيع توزيعها مقارنه قارن بين مقابل نسبه نسبتها متوسط معدل اكثر اكتر اقل اكبر اصغر اعلي ادني يساوي بين اخر احدث اقدم اول كبير صغير قديم حديث زمان ارشيف تتراوح يتراوح تقل يقل تزيد يزيد تنتمي ينتمي تتكرر يتكرر مره مرات اولا اما طول طولها مجتمعه باقي طاغي تغير ال ترتيب مرتبه مرتب رتب رتبهم الاقدم الاحدث للاحدث للاقدم تنازلي تصاعدي زياده
مستخدم مستخدمه استخدام واحد شخص رفع رفعها رفعت اضاف اضافها انشا انشاها انشاء انشئ منشئ منشي المنشئ عمل عملها سوي سواها دخل دخلها
صفحه صفحات صفحاتها صفحه
عد احسب احص احصي ابحث اجمع اعرف صنف استبعد جهز جهزلي لخص لخصلي ملخص خل خلي خليني سرد سردها تعداد تفاصيل تفصيل واحده نفس شيء شي حاجه حاجات اسماء باسماء اسامي كميه وفق
مسجل مسجله مسجلين دخلت دخولها دخول وصلت وصلتنا وصلنا زال امامنا الكل كلها كله كلهم احتاج نحتاج ابين بين بيان عما عنها تماما جديد جديده اضافات انواع لدي لدينا
صدر صدرت صادر صادره صدرها يصدر جانا جاتنا جتنا جاء جاءت جاءنا جاءتنا ورد وردت وردنا وردتنا استلمنا استلمناها ضاف ضافت ضافوا ضافها ضافه رفعوا رفعوها اتعمل اتعملوا انعمل اتسجل اتسجلت انسجل اتحفظ محفوظ محفوظه وبنفس الشروط بنفس
كلمه كلمات لفظ عباره يحتوي تحتوي بيحتوي مكتوب مكتوبه بصيغه صيغه امتداد امتدادها ذات ذو انا احنا نحن بحث للبحث هوا هيا انشائها انشائه لين متكرره متكرر تكرارا تكرار شيوعا استخداما انتشارا كاتب كاتبين تعاد
the a an of in on is are was were be been with and or to for from that which who what how many much all any documents document files file show me list give get find there do we have has had please
""".split())
# Number words: «خمس وثائق», «أربع صفحات».
_NUMBER_WORDS = {"صفر": 0, "واحد": 1, "واحده": 1, "وحده": 1, "اثنين": 2, "اتنين": 2, "ثنتين": 2, "ثلاث": 3, "ثلاثه": 3, "تلات": 3, "تلاته": 3,
                 "اربع": 4, "اربعه": 4, "خمس": 5, "خمسه": 5, "ست": 6, "سته": 6, "سبع": 7, "سبعه": 7, "ثمان": 8, "ثمانيه": 8, "تمن": 8,
                 "تمنيه": 8, "تسع": 9, "تسعه": 9, "عشر": 10, "عشره": 10, "عشرين": 20, "ثلاثين": 30, "تلاتين": 30, "اربعين": 40,
                 "خمسين": 50, "ستين": 60, "سبعين": 70, "ثمانين": 80, "تسعين": 90, "ميه": 100, "مئه": 100, "مائه": 100, "الف": 1000}
_TIME = set("""
اليوم يوم ايام يومين النهارده انهارده امس امبارح البارح البارحه بكره بكرا غدا الغد اسبوع اسابيع اسبوعين الاسبوع هالاسبوع شهر شهور اشهر شهرين الشهر هالشهر سنه سنوات سنين سنتين السنه هالسنه السنادي عام اعوام العام
ربع الربع نصف النصف الاول الاولي الاخير الاخيره الثاني الثانيه الثالث الرابع الماضي الماضيه السابق السابقه الفائت الفائته اللي فات فاتت راح راحت الجاي الجايه القادم القادمه المقبل المقبله الحالي الحاليه الجاري الجاريه
انحفظت انحفظ اتحفظت حفظت بعدها بعده قبلها قبله انضافت انضاف اضيفت اتضافت اتعملت انعملت انشئت انشات اتنشات منشاه المنشاه المنشاة اتعدلت انعدلت تعدلت تعديلها تعديل معدله المعدله عدلت حدثت تحديثها اتحدثت تاريخ تاريخها بتاريخ التاريخ فتره الفتره خلال اثناء منذ قبل بعد لغايه الي الى هجري ميلادي
بدايه نهايه تبدا يبدا تنتهي ينتهي انتهي ينتهون
today yesterday week month year day days weeks months years last this past previous next current created modified added updated since before after between during
محرم صفر ربيع جمادي رجب شعبان رمضان شوال القعده الحجه ذو الاخر الاخره
السبت الاحد الاثنين الثلاثاء الاربعاء الخميس الجمعه
""".split()) | {normalize_arabic(month) for month in _MONTHS}


def _number_words(text):
    return {_NUMBER_WORDS[form] for word in re.findall(r"\w+", normalize_arabic(text)) for form in (word, _bare(word)) if form in _NUMBER_WORDS}


def _bare(word):
    return re.sub(r"^[وف]?(?:[بلك]?ال|لل)(?=\w{2})", "", word)


def _plain(word):
    stem = re.sub(r"(?:ها|هم|ه|نا)$", "", word)
    forms = {word, _bare(word), word[1:] if word[:1] in "وفبل" else word, stem, stem[:-1] + "ه" if stem.endswith("ت") else stem}
    return any(form in _PLAIN or form in _TIME or form in _NUMBER_WORDS or "ال" + form in _TIME for form in forms if form)


def _roots(text):
    found = set()
    for word in re.findall(r"\w+", normalize_arabic(text)):
        found.add(_bare(word))
        # With and without its pronoun: «أولويته» and «الأولوية», «تصنيفها» and «التصنيف».
        stem = re.sub(r"(?<=\w{3})(?:ها|هم|ه)$", "", word)
        for form in {word, stem, stem[:-1] + "ه" if stem.endswith("ت") and (len(stem) > 4 or stem != word and len(stem) > 2) else stem}:
            found.add(_bare(form))
            root = word_root(re.sub(r"^[وف](?=ال)", "", form))
            if len(root) >= 2:
                found.add(root)
        if passive_root(word):
            found.add(passive_root(word))
    return found


_GENERIC_ROOTS = _roots("تم وثيقة وثائق طلب طلبات معاملة معاملات حالة ملف نوع هل الوثيقة")


def _related(first, second):
    """Whether two texts share a telling word or its root: «المرفوضة» and «تم رفض الطلب»."""
    return bool((_roots(first) - _GENERIC_ROOTS) & (_roots(second) - _GENERIC_ROOTS))


def plan_leaves(node):
    if not isinstance(node, dict):
        return []
    return [leaf for child in node["conditions"] for leaf in plan_leaves(child)] if node.get("conditions") is not None else [node]


# What an English field name says in Arabic.
_NOUNS = {"supplier": "المورد الموردين", "vendor": "المورد الموردين", "employee": "الموظف الموظفين", "customer": "العميل العملاء", "client": "العميل العملاء",
          "department": "الادارة القسم", "manager": "المدير", "priority": "الاولوية", "status": "الحالة", "amount": "المبلغ", "total": "المبلغ الاجمالي",
          "project": "المشروع", "invoice": "الفاتورة الفواتير", "country": "الدولة البلد", "company": "الشركة", "subject": "الموضوع", "reason": "السبب"}


def _derived(roots):
    """roots with the bare three letters of «ترشيح» and «مرشح» beside them."""
    return roots | {root[1:] for root in roots if len(root) == 4 and root[0] in "مت"}


def unexplained_words(question, catalog, plan):
    """The words of the question that neither the catalog, the fixed vocabulary nor the plan accounts for."""
    text = normalize_arabic(question)
    names = [name for name, _ in template_mentions(question, catalog)] + [name for name, _ in mentioned_tags(question, catalog)]
    names += [written_template(question, catalog), plan.get("folderName"), plan.get("name")]
    text = _blank(text, names)
    for low, high in _field_name_spans(text, catalog):
        text = text[:low] + " " * (high - low) + text[high:]
    for hit in value_hits(question, catalog, names):
        text = _blank(text, [hit["asked"]])
    for _, _, asked in glossary_conditions(question, catalog) + negated_conditions(question, catalog):
        text = re.sub(_W + re.escape(normalize_arabic(asked)) + _E, lambda m: " " * len(m.group(0)), text)
    if plan.get("operation") == "group":
        text = re.sub(_W + r"[وف]?(?:وزع|قسم|صنف|رتب)(?:ها|هم|لي)?" + _E, " ", text)  # said by the groups themselves
    if plan.get("template") and plural_template(question, catalog) == plan["template"]:
        # «التعاميم» is «التعميم»; the word alone decides it, not the rest of the question.
        text = _blank(text, [word for word in re.findall(r"\w+", text) if plural_template(word, catalog) == plan["template"]])
    used = [plan.get("template") or "", plan.get("name") or ""]
    for leaf in plan_leaves(plan.get("filters")):
        used += [str(leaf.get("value") or ""), leaf.get("tag") or "", leaf.get("field") or ""]
    if any(part.get("field") == "creator" for part in [*(plan.get("groupFields") or []), *plan_leaves(plan.get("filters"))]):
        used.append("موظف موظفين مستخدم مستخدمين يوزر")
    if plan.get("folderName"):
        # «الوثائق المحفوظة في مركز الوثائق»: kept there, which the folder says.
        used.append("محفوظ محفوظه الحفظ")
    used += [g.get("field") or "" for g in (plan.get("groupFields") or []) + (plan.get("metrics") or [])] + [plan.get("sortField") or "", plan.get("groupBy") or ""]
    # «المورد» is «Supplier_Name», «المرشحين» is «طلب ترشيح لدورة تدريبية».
    latin = set(re.findall(r"[a-z]+", " ".join(used).lower().replace("_", " ")))
    used += [arabic for english, arabic in _NOUNS.items() if english in latin]
    covered = _derived(_roots(" ".join(used)))
    left = []
    for word in re.findall(r"[^\W\d_]{2,}", text):
        # «يبدأ بمحضر»: the word with its attached preposition.
        # «انحلت مشكلتها» is «هل تم حل المشكلة؟»: the passive verb without its letters.
        verb = re.fullmatch(r"ا[نت](\w{2,3}?)(?:ت|وا)?", word)
        roots = _roots(word) | (_roots(verb.group(1)) if verb else set()) | (_roots(word[1:]) if word[0] in "وفبلك" and len(word) > 4 else set())
        if not _plain(word) and not (_derived(roots) & covered) and not file_types(word):
            left.append(word)
    return left


_ARABIC = re.compile(r"[\u0600-\u06FF]")
_COUNTS = re.compile(_W + r"(?:[وف]?(?:كم|كام)|[وفب]?(?:ال)?(?:عدد|اعداد|احصائيه|احصائيات|احصاء|اجمالي|مجموع|تعداد)|عد|عدد?(?:هم|ها)|عدلي|احصي?|احسب|احسبلي|قد\s+ايه|count|counts|how\s+many|number\s+of|totals?)" + _E)
_EMPTY = re.compile(_W + r"(?:فاضي|فاضيه|فارغ|فارغه|ناقص|ناقصه|بدون|من\s+غير|بلا|غير|مش|مو|ما|لا|لم|مالها|مالهاش|ملهاش|empty|missing|without|blank|no|not)" + _E)
# Latin words that name no document: file types, product words.
_LATIN_PLAIN = set("template templates tag tags folder folders document documents file files laserfiche dashboard report reports field fields "
                   "metadata workflow kpi list count total id repository repo top".split())


def _asked_in_arabic(question, catalog):
    """Whether the question itself is Arabic: «documents with the القرار template» is English around an Arabic name."""
    names = [name for name, _ in template_mentions(question, catalog)] + [name for name, _ in mentioned_tags(question, catalog)]
    text = _blank(normalize_arabic(question), names)
    latin = [word for word in re.findall(r"(?<![\w@.-])[a-z]{2,}(?![\w@.-])", text)]
    english = sum(word in _PLAIN or word in _TIME or word in _LATIN_PLAIN for word in latin)
    return len(re.findall(r"[\u0600-\u06FF]{2,}", text)) > len(latin) or (bool(_ARABIC.search(text)) and english == 0)


def _values_text(plan, question):
    used = [str(plan.get(key) or "") for key in ("template", "folderName", "folderId", "name", "limit", "field", "value", "from", "to")]
    used += [str(number) for number in plan.get("entryIds") or []] if not page_condition(question) else []
    return used + [json.dumps(plan.get(key) or "", ensure_ascii=False) for key in ("filters", "having", "groupFields", "metrics", "sortField")]


def _squash(text):
    return re.sub(r"[\s_]+", "", normalize_arabic(text))


_DENIED = _W + r"[وفلب]{0,2}(?:بدون|بلا|من\s+غير|غير|ليس|ليست|مو|مب|موب|مش|عدا|ماعدا|باستثناء|without|except|excluding)\s+(?:(?:اللي|عن|في|علي|عليها|لها|فيها|اي)\s+)*(?!(?:ال)?(?:سرد|تفصيل|تفاصيل|قائم|عرض|ذكر|تكرار|اسماء|شرح|details|listing))\w+"
_AVERAGE = _W + r"[وب]?(?:ال)?(?:متوسط|معدل(?=\s+(?:عدد|ال))|average)" + _E
_SUM_OF = (_W + r"[وب]?(?:ال)?(?:اجمالي|مجموع|total|sum\s+of)\s+(?:(?:عدد|قيمه|قيم|the)\s+)?(?:ال)?(?:مبلغ|مبالغ|قيمه|قيم|سعر|اسعار|راتب|رواتب|تكلفه|تكاليف|مصاريف|مصروفات|ضريبه|ضرائب|"
           r"كميه|كميات|ايام|ساعات|فلوس|فاتوره(?!\w)|amounts?|prices?|salar(?:y|ies)|days)" + _E)


def lost_conditions(question, catalog, plan):
    """The certain conditions of the question the plan does not hold, as the user wrote them: a named value, term, tag or
    template with its negation, a number, a Latin name («admin»، «12-54-89») or a quoted text."""
    leaves = plan_leaves(plan.get("filters"))
    text = normalize_arabic(question)
    names = [name for name, _ in template_mentions(question, catalog)] + [name for name, _ in mentioned_tags(question, catalog)]
    lost = []
    opposite = ("not_equals", "not_tag")
    holds = lambda value, negated: any(
        _squash(str(leaf.get("value") or leaf.get("tag") or "")) == _squash(value) and (leaf.get("operator") in opposite) == negated for leaf in leaves)
    if plan.get("operation") in ("search", "group", "content"):
        for name, negated in template_mentions(question, catalog):
            if not holds(name, negated) and (negated or _squash(plan.get("template") or "") != _squash(name)):
                lost.append(("غير " if negated else "") + "قالب " + name)
        for name, negated in mentioned_tags(question, catalog):
            if not holds(name, negated):
                lost.append(("بدون " if negated else "") + "وسم " + name)
        terms = glossary_conditions(_blank(text, names), catalog), negated_conditions(_blank(text, names), catalog)
        # «كم وثيقة مؤرشفة وغير مؤرشفة؟» counted by that field says both.
        fields = [{leaf.get("field") for condition, _, _ in side for leaf in condition_leaves(condition)} for side in terms]
        both = fields[0] & fields[1] & {group.get("field") for group in plan.get("groupFields") or []}
        for condition, _, asked in terms[0] + terms[1]:
            wanted = list(condition_leaves(condition))
            if both and {leaf.get("field") for leaf in wanted} <= both:
                continue
            values = [leaf.get("tag") or leaf.get("value") for leaf in wanted]
            # «سري للغاية» holds «سري»: a longer value of the same field is the same condition, stated closer.
            closer = any(leaf.get("field") == want.get("field") and want.get("value") and leaf.get("operator") == want["operator"] and
                         _squash(want["value"]) in _squash(str(leaf.get("value") or "")) for leaf in leaves for want in wanted)
            if not closer and not any(holds(leaf.get("tag") or leaf.get("value"), leaf["operator"] in opposite) for leaf in wanted) and not any(
                    _squash(plan.get("template") or "") == _squash(value or "") for value in values):
                lost.append(asked)
        taken = [asked for _, _, asked in terms[0] + terms[1]]
        for hit in value_hits(question, catalog, [*names, written_template(question, catalog), plan.get("folderName"), plan.get("name")]):
            if any(hit["asked"] in asked or asked in hit["asked"] for asked in taken):
                continue
            if not any(holds(value, bool(hit["negated"])) or (hit["negated"] is None and holds(value, True)) for _, value in hit["pairs"]) and not any(
                    _squash(hit["asked"]) in _squash(str(leaf.get("value") or "")) for leaf in leaves):
                lost.append(("غير " if hit["negated"] else "") + hit["asked"])
    metrics = {metric.get("function") for metric in plan.get("metrics") or []} | {plan.get("rollup")}
    if plan.get("operation") in ("search", "group", "content"):
        # A count is no answer to an average or a sum of money: said, not shown as if it were (2026-12-31).
        if "average" not in metrics and (asked := re.search(_AVERAGE, text)):
            lost.append(asked.group(0).strip())
        if "sum" not in metrics and (asked := re.search(_SUM_OF, text)):
            lost.append(asked.group(0).strip())
        # «بدون X» shown as if the question had no «بدون» is the opposite answer (2026-12-31).
        denied = re.search(_DENIED, text)
        split = {group.get("field") for group in plan.get("groupFields") or []} & {leaf.get("field") for condition, _, _ in negated_conditions(question, catalog) for leaf in condition_leaves(condition)}
        if denied and not split and not any(leaf.get("operator") in ("not_equals", "not_tag", "is_empty", "not_contains", "before_period", "less_than") for leaf in leaves) and not any(
                _squash(denied.group(0)) in _squash(str(leaf.get("value") or "")) for leaf in leaves) and _squash(denied.group(0)) not in _squash(
                " ".join(str(plan.get(name) or "") for name in ("folderName", "template", "name"))):
            lost.append(denied.group(0).strip())
    texts = _values_text(plan, question)
    joined = _squash(" ".join(texts))
    numbers = {int(number) for number in re.findall(r"\d+", normalize_arabic(" ".join(texts))) if len(number) < 19}
    dated = any(leaf.get("period") or leaf.get("relative") or re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(leaf.get("value") or "")) for leaf in leaves) or plan.get("from")
    if plan.get("operation") in ("search", "group", "content") and not dated and not any(_is_date(leaf) for leaf in leaves) and (
            said := said_time(_blank(text, [*names, plan.get("folderName"), plan.get("name")]))) and _squash(said) not in joined:
        lost.append(said)
    if plan.get("operation") in ("search", "group", "content"):
        # «انضافت في نوفمبر وما تعدلت», «المضافة والمعدلة هالشهر»: each date the question names is in the plan (2026-12-31).
        used = {leaf.get("field") for leaf in leaves} | {group.get("field") for group in plan.get("groupFields") or []} | {
            {"creationTime": "created", "lastModifiedTime": "modified"}.get((plan.get("sort") or "").split(" ")[0]), plan.get("sortField")}
        made, changed = _CREATED_WORDS.search(text), _MODIFIED_WORDS.search(text)
        if made and changed and (used & {"created", "modified"}) and not {"created", "modified"} <= used:
            lost.append((changed if "created" in used else made).group(0).strip())
        # «شهر 12 يوم 5» is that day, not the month.
        days = {(leaf.get("period") or {}).get("day") for leaf in leaves} | {int(d) for leaf in leaves for d in re.findall(r"\d{4}-\d{2}-(\d{2})", str(leaf.get("value") or ""))}
        for match in re.finditer(_W + r"[وفبل]{0,2}يوم\s+(\d{1,2})(?![\d/.-])", text):
            if int(match.group(1)) not in days:
                lost.append(match.group(0).strip())
    units = r"\s*(?:يوم|ايام|يوما|شهر|شهور|اشهر|شهرا|اسبوع|اسابيع|سنه|سنوات|سنين|عام|اعوام|days?|weeks?|months?|years?)" + _E
    for match in re.finditer(r"(?<![\w-])\d+(?:[-/.]\d+)*(?![\w-])", text):
        token = match.group(0)
        if _squash(token) in joined or (token.isdigit() and int(token) in numbers):
            continue
        date_like = re.fullmatch(r"\d{1,4}[-/.]\d{1,2}(?:[-/.]\d{1,4})?|\d{1,2}[-/.]\d{4}", token) or re.match(units, text[match.end():]) or (
            token.isdigit() and (int(token) in month_numbers(question) or 1300 <= int(token) <= 2100))
        if not (date_like and dated):
            lost.append(token)
    if _asked_in_arabic(question, catalog):
        for token in re.findall(r"(?<![\w@.-])[a-z][a-z0-9@._-]{2,}(?![\w])", text):
            token = token.strip(".")
            if token not in _LATIN_PLAIN and not file_types(token) and _squash(token) not in joined:
                lost.append(token)
    for quoted in re.findall(r"[«“\"]\s*([^»”\"]{2,80}?)\s*[»”\"]", text):
        if _squash(quoted) not in joined and not any(_squash(quoted) in _squash(name) for name in names):
            lost.append(quoted)
    return list(dict.fromkeys(lost))


_DOCUMENTS = re.compile(_W + r"[وفبل]{0,2}(?:ال)?(?:وثيقه|وثائق|وثايق|ملف|ملفات|مستند|مستندات|معامله|معاملات|طلب|طلبات|سجلات|فاتوره|فواتير|قرارات|تعاميم|documents?|files?)" + _E)
_FILLED = re.compile(_W + r"(?:(?:ل|ب|في|علي|عند)(?:ها|ه|هم)|فيها|فيه|عليها|عليه|عندها|لها|له|معبا|معبي|معباه|مليان|مليانه|مكتوب|مكتوبه|مسجل|مسجله|موجود|موجوده|محدد|محدده|"
                     r"فاضي|فاضيه|فارغ|فارغه|خالي|خاليه|يوجد|توجد|ذات|بها|به|حقل|with|has|have|having|filled|empty|blank|not)" + _E)


def _founded(leaf, context, catalog, certain):
    """Whether a planned condition comes from the conversation: its value or its root is written there, or the catalog,
    the glossary or the code put it there."""
    if leaf.get("tag") is not None:
        return _related(leaf["tag"], context) or (leaf.get("tag"), None) in certain
    field, value = leaf.get("field"), leaf.get("value")
    if value is None or leaf.get("period") or leaf.get("relative"):
        # A date is checked by require_stated_period; «empty» needs the field or a word for it.
        if leaf.get("operator") == "is_not_empty" and field != "template" and not (
                _FILLED.search(normalize_arabic(context)) or _DOCUMENTS.search(normalize_arabic(context))):
            # «وش اسم مدير الشركة؟» came back as every document whose «اسم المدير» is filled (2026-12-30).
            return False
        return (leaf.get("operator") not in ("is_empty", "is_not_empty") or field == "template" or _related(field, context) or
                bool(_EMPTY.search(normalize_arabic(context))))
    if field == "template" and leaf.get("operator") == "equals" and catalog.get("templates") and normalize_arabic(str(value)) not in {
            normalize_arabic(name) for name in catalog["templates"]}:
        return False  # «الشكاوى» planned as a template that does not exist finds nothing (2026-12-31).
    if (field, value) in certain or field in ("extension", "created", "modified") or re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value)):
        return True
    if _squash(str(value)) in _squash(context) or any(_squash(part) and _squash(part) in _squash(context) for part in str(value).split("/")):
        return True
    if re.fullmatch(r"[\d.,]+", str(value)):
        return bool(_number_words(context)) or bool(re.search(r"\d", context))
    if normalize_arabic(str(value)) in ("نعم", "لا", "yes", "no"):
        return _related(field, context)
    return _related(str(value), context)


def _is_date(leaf):
    return bool(leaf.get("period") or leaf.get("relative") or leaf.get("field") in ("created", "modified") or
                re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(leaf.get("value") or "")))


def _without(node, dropped):
    if node.get("conditions") is None:
        return None if any(node is leaf for leaf in dropped) else node
    kept = [child for child in (_without(c, dropped) for c in node["conditions"]) if child is not None]
    return None if not kept else kept[0] if len(kept) == 1 else {**node, "conditions": kept}


def check_plan(plan, question, catalog, history="", today=None, readings=None):
    """(changes to the plan, invented leaves, lost conditions, unexplained words) of one planned report. A template the
    question never names is an invented condition too.

    Words are unexplained only when the plan holds nothing the code cannot place: «تجاوزت أجلها» planned as a date
    before today is the model's reading of them, and stays."""
    # The report's own template as one more condition, so one rule judges both.
    template = {"field": "template", "operator": "equals", "value": plan["template"]} if plan.get("template") else None
    leaves = plan_leaves(plan.get("filters")) + ([template] if template else [])
    arabic = _asked_in_arabic(question, catalog)

    def kept_plan(dropped):
        changes = {}
        if any(leaf is template for leaf in dropped):
            changes["template"] = None
        if any(leaf is not template for leaf in dropped):
            changes["filters"] = _without(plan["filters"], dropped)
        return changes, {**plan, **changes}
    certain = {(leaf.get("tag") or leaf.get("field"), leaf.get("value")) for condition, _, _ in
               glossary_conditions(question + " " + history, catalog) + negated_conditions(question, catalog) for leaf in condition_leaves(condition)}
    certain |= {pair for hit in value_hits(question, catalog) for pair in hit["pairs"]}
    certain |= {("template", name) for name in [*(name for name, _ in template_mentions(question, catalog)),
                                                written_template(question, catalog), plural_template(question, catalog)] if name}
    # An English question names Arabic values by translation, which no spelling can check.
    invented = [leaf for leaf in leaves if not _founded(leaf, question + " " + history, catalog, certain)] if arabic else []
    changes, checked = kept_plan(invented)
    unexplained = [word for word in unexplained_words(question, catalog, checked) if _ARABIC.search(word)] if arabic else []
    if invented and unexplained:
        # The model may have read a synonym the code does not know («المنتهية» = «مغلق»): keep it, its words stay on the
        # report. A value without a word in it («I:1») is a copied sample.
        reading = [leaf for leaf in invented if leaf.get("field") != "template" and re.search(r"[^\W\d_]{3,}", str(leaf.get("value") or leaf.get("tag") or ""))]
        if reading:
            invented = [leaf for leaf in invented if not any(leaf is kept for kept in reading)]
            changes, checked = kept_plan(invented)
            if readings is not None:
                # Said in the title: the user sees how the word was understood.
                readings += [(" ".join(unexplained[:4]), str(leaf.get("tag") or leaf.get("field")), str(leaf.get("value") or "")) for leaf in reading[:1]]
            print("Stage=READING_KEPT Words=" + json.dumps(unexplained, ensure_ascii=False) + " As=" + json.dumps(reading, ensure_ascii=False)[:300], flush=True)
            unexplained = []
    if unexplained and any(_is_date(leaf) for leaf in plan_leaves(checked.get("filters"))) and not (today and states_period(question, today)):
        unexplained = []
    return changes, invented, lost_conditions(question, catalog, checked), unexplained
