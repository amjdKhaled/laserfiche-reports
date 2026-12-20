"""Deterministic field conditions from List-field choices and the repository glossary.

«ما هي الوثائق التي حالتها تحت الاجراء» names a value, not a field: the Demo repository offers «تحت الاجراء» in five
List fields («إ جراء الوثيقة» and its two look-alikes, «هل تريد ارشفة الوثيقة؟», «حالة المعاملة»). The model planned
no condition, or one of the look-alikes only (2026-10-29). A value that is a choice of List fields selects documents
with that choice in any of them. The glossary (glossary.json, edited by the repository owner) maps business words
that are no field value, such as «مؤرشفة» = «هل تريد ارشفة الوثيقة؟» is «نعم».
"""
import json
import os
import re
from pathlib import Path

from calendar_grounding import normalize_arabic
from catalog_grounding import _LINK, _NEGATION, _TAG_CUE, _TEMPLATE_CUE, _and, mentioned_tags, template_mentions
from scope_grounding import _FOLDER_WORD, without_unasked_fields

_LEAD = r"(?<!\w)[وفبل]{0,2}"
_NEGATED = r"(?<!\w)" + _NEGATION
# A name right after «مجلد»، «وسم» or «قالب» is that folder, tag or template even when a field offers it as a choice.
_NAMED = r"(?:" + r"(?<!\w)[وفبل]{0,2}(?:ال)?" + _FOLDER_WORD + r"|" + _TAG_CUE + r"|" + _TEMPLATE_CUE + r")" + _LINK + r"$"
# Choices too common to mean a field value on their own («نعم» answers many questions).
_GENERIC = {"نعم", "لا", "yes", "no", "نشط", "اخري", "اخرى", "other", "none"}


def _key(text):
    return normalize_arabic(text)


def _word(word):
    """A word with or without the feminine ending: choice «جاهز للاتلاف» answers «جاهزة للإتلاف»."""
    return re.escape(word[:-1]) + "ه?" if word.endswith("ه") and len(word) > 3 else re.escape(word) + "ه?"


def _pattern(phrase):
    return _LEAD + r"(?:ال)?" + r"\s+".join(_word(word) for word in _key(phrase).split()) + r"(?!\w)"


def _choices(catalog):
    """{normalized choice: [(field, choice as stored)]}; a bilingual «تحت الإجراء / In Progress» also answers to each part.

    usedValues are the values documents actually carry (the site reads them, 2026-12-20): a workflow fills
    «التصنيف الرئيسي للوثيقة*» with «وثائق الإسكان» from Dynamic Fields while the template list holds test values."""
    found = {}
    for field in catalog.get("fields") or []:
        for value in list(dict.fromkeys((field.get("usedValues") or []) + (field.get("listValues") or []))):
            parts = [value] + ([part.strip() for part in value.split("/")] if "/" in value else [])
            for part in parts:
                key = _key(part)
                if len(key.replace(" ", "")) < 4 or key in _GENERIC or key.isdigit():
                    continue
                pairs = found.setdefault(key, [])
                if (field["name"], value) not in pairs:
                    pairs.append((field["name"], value))
    return found


def _blank(text, names):
    for name in sorted({n for n in names if n}, key=len, reverse=True):
        text = re.sub(r"\s*".join(re.escape(c) for c in _key(name).replace(" ", "")), " ", text)
    return text


def mentioned_value(question, catalog, grounded_names=()):
    """(phrase, [(field, value)]) for the one List choice the question names, otherwise None."""
    found = _value(question, catalog, grounded_names)
    return found and found[:2]


def _value(question, catalog, grounded_names=()):
    """(phrase, [(field, value)], words as asked) for the one List choice the question names, otherwise None.

    Template, tag and folder names are removed first: «وسم تم نشر الوثيقة» is a tag even if a field offers that choice.
    A negated value («مش تحت الاجراء») stays with the planner."""
    text = _blank(_key(question), grounded_names)
    hits = []
    for key, pairs in _choices(catalog).items():
        for match in re.finditer(_pattern(key), text):
            if re.search(_NAMED, text[:match.start()]):
                continue
            hits.append((match.start(), match.end(), key, pairs, match.group(0)))
    # The longest phrase wins over a phrase inside it.
    hits.sort(key=lambda hit: hit[0] - hit[1])
    kept = []
    for hit in hits:
        if not any(hit[0] < other[1] and other[0] < hit[1] for other in kept):
            kept.append(hit)
    if len({hit[2] for hit in kept}) != 1:
        return None
    start, _, key, pairs, asked = kept[0]
    if re.search(_NEGATED, text[:start]):
        return None
    return key, pairs, asked


_QUOTED = re.compile(r"[«“\"]\s*([^»”\"]{1,60}?)\s*[»”\"]")
# Words in many field names that name no field on their own.
_COMMON = {"وثيقه", "وثائق", "مستند", "ملف", "حاله", "نوع", "تاريخ", "رقم", "اسم", "document", "status", "type", "date", "name"}


def _content_words(text):
    words = set()
    for word in re.findall(r"\w+", _key(text).lower()):
        word = re.sub(r"^[وفبل]{0,2}ال(?=\w{3})", "", word)
        if len(word) >= 4 and word not in _COMMON:
            words.add(word)
    return words


def _quoted_field_value(question, catalog):
    """(choice, [(field, value)], quoted text) for a quoted choice («نعم») of the one List field whose name shares a
    word with the rest of the question: «وحالة الأرشفة فيها «نعم»» is «هل تريد ارشفة الوثيقة؟» = «نعم». Such
    choices are too common to ground alone, and the model dropped this one (2026-12-05). Negated: left to the planner."""
    text = _key(question)
    quotes = list(_QUOTED.finditer(text))
    if len(quotes) != 1 or re.search(_NEGATED, text[:quotes[0].start()]):
        return None
    quoted = quotes[0].group(1).strip()
    words = _content_words(text[:quotes[0].start()] + " " + text[quotes[0].end():])
    pairs = [(field["name"], value) for field in catalog.get("fields") or []
             for value in dict.fromkeys((field.get("listValues") or []) + (field.get("usedValues") or []))
             if _key(value) == quoted and _content_words(field["name"]) & words]
    if len({field for field, _ in pairs}) != 1:
        return None
    return quoted, pairs[:1], quotes[0].group(0)


def _load_glossary():
    path = Path(os.environ.get("REPORTS_GLOSSARY") or Path(__file__).with_name("glossary.json"))
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("terms") or []
    except (OSError, ValueError):
        return []


GLOSSARY = _load_glossary()


def applicable_condition(condition, catalog):
    """The term's condition kept to the fields, templates and tags this repository has, or None.

    A condition is a leaf ({field, operator, value}, {field: "template", ...} or {tag, operator: has_tag}) or a group
    {logic, conditions}: «مدققة» is tag «تم التدقيق» OR field «إجراء تدقيق الوثيقة» = «تم اجراء التدقيق» (2026-12-20)."""
    if not isinstance(condition, dict):
        return None
    if condition.get("conditions") is not None:
        kept = [child for child in (applicable_condition(c, catalog) for c in condition["conditions"]) if child]
        return None if not kept else kept[0] if len(kept) == 1 else {**condition, "conditions": kept}
    if condition.get("tag") is not None:
        return condition if condition["tag"] in {t.get("name") for t in catalog.get("tags") or []} else None
    if condition.get("field") == "template":
        return condition if condition.get("value") in set(catalog.get("templates") or []) else None
    return condition if condition.get("field") in {f["name"] for f in catalog.get("fields") or []} else None


def condition_leaves(condition):
    if condition.get("conditions") is not None:
        for child in condition["conditions"]:
            yield from condition_leaves(child)
    else:
        yield condition


def describe_condition(condition):
    """A term's condition in words for the plan reviewer: «وسم «تم التدقيق» أو إجراء تدقيق الوثيقة equals «…»»."""
    if condition.get("conditions") is not None:
        joiner = " أو " if condition.get("logic") == "or" else " و "
        return "(" + joiner.join(describe_condition(c) for c in condition["conditions"]) + ")"
    if condition.get("tag") is not None:
        return ("بدون " if condition.get("operator") == "not_tag" else "") + "وسم «" + condition["tag"] + "»"
    if condition.get("field") == "template":
        return "قالب «" + str(condition.get("value", "")) + "»"
    return f"{condition['field']} {condition['operator']} «{condition.get('value', '')}»"


def _field_named_for(word, text, catalog, own):
    """Whether the question names another field that offers the word as a choice: «إجراء مسح الوثيقة تحت الاجراء»
    asks about that field, not about the owner's meaning of «تحت الإجراء»."""
    for field in catalog.get("fields") or []:
        if field["name"] in own or len(_key(field["name"]).replace(" ", "")) < 5 or _key(field["name"]) not in text:
            continue
        if any(_overlaps(word, value) for value in (field.get("listValues") or []) + (field.get("usedValues") or [])):
            return True
    return False


def glossary_conditions(question, catalog, glossary=None):
    """[(condition, words, word as asked)] of the glossary terms the question uses, for fields, templates and tags
    this repository has: «مؤرشفة» is a field value, «القرارات» the documents of template «القرار».

    A term is skipped when its word is negated (left to the planner), follows one of its notAfter words («حسب السرية»
    groups by the field, it asks for no secret documents) or belongs to another field the question names."""
    text = _key(question)
    found = []
    for term in GLOSSARY if glossary is None else glossary:
        condition = applicable_condition(term.get("condition"), catalog)
        if condition is None:
            continue
        own = {leaf.get("field") for leaf in condition_leaves(condition)}
        after = [_key(cue) for cue in term.get("notAfter") or []]
        matches = []
        for word in term.get("words") or []:
            match = re.search(_pattern(word), text)
            if not match or re.search(_NEGATED, text[:match.start()]):
                continue
            before = text[:match.start()]
            if after and re.search(r"(?<!\w)(?:" + "|".join(map(re.escape, after)) + r")\s*$", before):
                continue
            if _field_named_for(match.group(0), text, catalog, own):
                continue
            matches.append(match.group(0))
        if matches:
            # The longest word as asked: «وثيقة سرية» rather than «سري» inside it, so it ties with the List choice.
            found.append((condition, term.get("words") or [], max(matches, key=len)))
    return found


def _overlaps(phrase, value):
    """The model's stand-in for a grounded value: «إتلاف» for «جاهز للاتلاف», «مؤرشفة» for the glossary word."""
    phrase, value = _key(phrase), _key(value)
    return phrase in value or (len(value.replace(" ", "")) >= 4 and value in phrase)


def _without_fields(node, fields, phrases=(), tags=()):
    """Drop the model's conditions on the grounded fields and tags, or with a grounded value or word under another field."""
    if not isinstance(node, dict):
        return node
    if node.get("conditions") is not None:
        kept = [child for child in (_without_fields(c, fields, phrases, tags) for c in node["conditions"]) if child is not None]
        return None if not kept else kept[0] if len(kept) == 1 else {**node, "conditions": kept}
    if node.get("tag") is not None:
        return None if node["tag"] in tags else node
    if (node.get("field") in fields or
                                    (isinstance(node.get("value"), str) and any(_overlaps(p, node["value"]) for p in phrases))):
        return None
    return node


def ground_field_values(plan, question, catalog, glossary=None, option=None):
    """Return the plan dict with the named List choice and glossary terms applied, or the plan unchanged.

    option is the clarification option the user picked («أ»): only its quoted choice counts. «(أ) وثائق أُنشئت في
    الأسبوع الماضي وحالة الأرشفة فيها «نعم»» lost the archive condition after the reply «أ» (2026-12-06); its other
    words are no field values."""
    if plan.get("operation") not in ("search", "group", "content"):
        return plan
    names = [plan.get("folderName"), *(name for name, _ in template_mentions(question, catalog)),
             *(name for name, _ in mentioned_tags(question, catalog))]
    value = _value(question, catalog, names) or _quoted_field_value(question, catalog) or (
        _quoted_field_value(option, catalog) if option else None)
    terms = glossary_conditions(question, catalog, glossary)
    if value is not None and len(value[1]) > 1:
        # «إجراء مسح الوثيقة فيها تحت الاجراء» names one of the fields that offer the choice: that field only.
        named = [pair for pair in value[1] if _key(pair[0]) in _key(question)]
        if named:
            value = (value[0], named, value[2])
    if value is not None and terms:
        # The owner's term wins over a List choice it spells out («تحت الإجراء» = the archive field only, not the
        # default «تحت الاجراء» of the indexing, scanning and audit fields, 2026-12-20); a longer choice wins over a
        # term word inside it («سري للغاية» is that choice of «السرية», not the secrecy term).
        text, asked_value = _key(question), _key(value[2])
        start = text.find(asked_value)
        span = range(start, start + len(asked_value)) if start >= 0 else range(0)

        def clashes(word):
            at = text.find(_key(word))
            return at >= 0 and bool(set(span) & set(range(at, at + len(_key(word)))))
        if any(clashes(word) and len(_key(word)) >= len(asked_value) for _, _, word in terms):
            value = None
        else:
            terms = [term for term in terms if not clashes(term[2])]
    if value is None and not terms:
        return plan
    # Conditions the question never states go first: with «القرارات المؤرشفة» the model also asked for
    # Status = «تم الارشفة» (2026-10-29).
    asked = [name for name in names if name] + ([value[2]] if value else []) + [word for _, _, word in terms]
    filters = without_unasked_fields(plan.get("filters"), question + (" " + option if option else ""), asked)
    grounded = dict(plan)
    if value is not None:
        phrase, pairs, _ = value
        filters = _without_fields(filters, {field for field, _ in pairs}, [phrase])
        leaves = [{"field": field, "operator": "equals", "value": choice} for field, choice in pairs]
        filters = _and(filters, leaves[0] if len(leaves) == 1 else {"logic": "or", "conditions": leaves})
    for condition, words, _ in terms:
        leaves = list(condition_leaves(condition))
        fields = {leaf["field"] for leaf in leaves if leaf.get("field")}
        filters = _and(_without_fields(filters, fields, words, {leaf["tag"] for leaf in leaves if leaf.get("tag")}),
                       json.loads(json.dumps(condition)))
        if "template" in fields:
            grounded["template"] = None
    if filters == plan.get("filters") and grounded.get("template") == plan.get("template"):
        return plan
    return {**grounded, "filters": filters, "requiresFilter": True}
