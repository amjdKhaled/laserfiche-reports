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

from calendar_grounding import normalize_arabic, passive_root, word_root
from catalog_grounding import (_LINK, _NEGATION, _NEGATORS, _TAG_CUE, _TEMPLATE_CUE, _and, mentioned_tags, several_kinds, template_mentions,
                               written_template)
from scope_grounding import _FOLDER_WORD, without_unasked_fields

_LEAD = r"(?<!\w)[وفبل]{0,2}"
# «ومو مؤرشفة» (2026-12-30): with the attached «و» the negation was missed and the condition was reversed.
_NEGATED = r"(?<!\w)[وفلب]{0,2}" + _NEGATION
# A negator right before the word, with at most one filler: certain enough to apply without the model.
_NEGATED_HERE = r"(?<!\w)[وفلب]{0,2}" + _NEGATORS + r"\s+(?:(?:حالتها|حالته|عليها|عليه|فيها|فيه|هي|هو|تكون|يكون|كانت|been|yet)\s+)?$"
# A name right after «مجلد»، «وسم» or «قالب» is that folder, tag or template even when a field offers it as a choice.
_NAMED = r"(?:" + r"(?<!\w)[وفبل]{0,2}(?:ال)?" + _FOLDER_WORD + r"|" + _TAG_CUE + r"|" + _TEMPLATE_CUE + r")" + _LINK + r"$"
_IN_FOLDER = r"(?<!\w)[وفبل]{0,2}(?:ال)?" + _FOLDER_WORD + r"\s+$"
# Choices too common to mean a field value on their own («نعم» answers many questions).
_GENERIC = {"نعم", "لا", "yes", "no", "نشط", "اخري", "اخرى", "other", "none"}


# Egyptian «ما اتأرشفتش»: the closing ش belongs to the negation, not to the word.
_MA_SH = re.compile(r"(?<!\w)([وف]?ما)\s*(ات\w{3,}|ت\w{4,})ش(?!\w)")


def _key(text):
    return _MA_SH.sub(r"\1 \2", normalize_arabic(text))


def _word(word):
    """A word with or without the feminine ending: choice «جاهز للاتلاف» answers «جاهزة للإتلاف»."""
    if word == "عامه":
        # «وثائق عام 2025», «وثائق العام الماضي» name a year; they were narrowed to «السرية = عامة» (2026-12-31).
        return r"(?:عامه|(?:(?<=ملف )|(?<=مستند )|(?<=ملف ال)|(?<=مستند ال))عام(?!\s+(?:\d|ال|هذا|هالسن|اللي|الي)))"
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
                # A choice ending in «*» or a bracket keeps its words; a number or a yes/no says nothing alone.
                if len(key.replace(" ", "")) < 3 or key in _GENERIC or key.isdigit():
                    continue
                pairs = found.setdefault(key, [])
                if (field["name"], value) not in pairs:
                    pairs.append((field["name"], value))
    return found


def _blank(text, names):
    for name in sorted({n for n in names if n}, key=len, reverse=True):
        # Same length, so that positions still point into the question.
        text = re.sub(r"\s*".join(re.escape(c) for c in _key(name).replace(" ", "")), lambda m: " " * len(m.group(0)), text)
    return text


def mentioned_value(question, catalog, grounded_names=()):
    """(phrase, [(field, value)]) for the one List choice the question names, otherwise None."""
    hits = value_hits(question, catalog, grounded_names)
    return (hits[0]["key"], hits[0]["pairs"]) if len({hit["key"] for hit in hits}) == 1 and hits[0]["negated"] is False else None


def _stem(word):
    """«أولويته»، «الأولوية» → one form; «للوثيقة» → «وثيق»."""
    word = re.sub(r"^(?:[وفبك]?ال|لل)(?=\w{3})", "", word)
    word = re.sub(r"(?<=\w{3})(?:ات|ها|هم|ه)$", "", word)
    return re.sub(r"(?<=\w{3})[ته]$", "", word)


def _stems(text):
    return {_stem(word) for word in re.findall(r"\w+", _key(text).lower())}


def _named_fields(pairs, text):
    """The fields the question itself names among those that offer a value: «التصنيف الرئيسي حقها وثائق الإسكان» is not
    «التصنيف الفرعي», and «الإدارة المالكة لها المشتريات» is not «الإدارة» (2026-12-30). With no telling word, all of them."""
    words, common = _stems(text), {_stem(word) for word in _COMMON}
    score = {field: len((_stems(field) - common) & words) for field, _ in pairs}
    best = max(score.values(), default=0)
    if not best:
        return pairs, 0
    kept = [pair for pair in pairs if score[pair[0]] == best]
    written = [pair for pair in kept if len(_key(pair[0]).split()) > 1 and _key(pair[0]) in _key(text)]
    return written or kept, best


def _field_name_spans(text, catalog):
    """Where the question writes a field name of two words or more: «عدد أيام الإجازة» is a field, not leave requests."""
    spans = []
    for field in catalog.get("fields") or []:
        name = re.sub(r"[*؟?:]", "", _key(field["name"])).strip()
        if len(name.split()) > 1 and len(name) >= 8:
            # «لكل نوع إجازة» is the field «نوع الإجازة», not leave documents (2026-12-31).
            loose = r"\s+".join(r"(?:ال)?" + re.escape(re.sub(r"^ال(?=\w{3})", "", word)) for word in name.split())
            spans += [match.span() for match in re.finditer(r"(?<!\w)[وفبل]{0,2}" + loose + r"(?!\w)", text)]
    return spans


def _inside(start, end, spans):
    return any(low <= start and end <= high and high - low > end - start for low, high in spans)


_DEPARTMENT = "اداره "


_DONE = re.compile(r"(?<!\w)[وف]?(?:(?:(?:تمت?|يتم|جري|جرت)\s+)(?:(?P<agreed>الموافقه\s+علي(?:ها|ه|هم)?)|(?P<noun>\w{3,}?)(?:ها|هم|ه))|"
                   r"(?P<agreed_>(?:ال)?موافق\s+علي(?:ها|ه|هم)|(?:ات|ان)وافق\s+علي(?:ها|ه|هم)))(?!\w)")


def _passive_choices(text, catalog):
    """[(start, end, key, pairs)] of a passive word with the root of a one-word choice: «المعاملات المرفوضة» is «رفض /
    Rejected» of «حالة المعاملة»; the model planned Status = «تم رفض الطلب», then Status = «I:1» for «مقبولة» (2026-12-30)."""
    roots = {}
    for key, pairs in _choices(catalog).items():
        if " " not in key and re.fullmatch(r"[\u0600-\u06FF]+", key) and len(word_root(key)) >= 3:
            roots.setdefault(word_root(key), (key, []))[1].extend(pairs)
    found = []
    # «تم رفضها», «تمت الموافقة عليها» say the same as «مرفوضة», «مقبولة» (2026-12-30: planned Status = «موافق»).
    for match in _DONE.finditer(text):
        root = "قبل" if match.group("agreed") or match.group("agreed_") else word_root(match.group("noun"))
        if root in roots and not re.search(_NAMED, text[:match.start()]):
            found.append((*match.span(), *roots[root]))
    for match in re.finditer(r"\w{5,}", text):
        # «أولويتها حرجة ومرفوضة»: with its attached «و».
        root = passive_root(match.group(0)) or passive_root(re.sub(r"^[وف](?=م|ان|ات|ال)", "", match.group(0)))
        if root in roots and not re.search(_NAMED, text[:match.start()]):
            found.append((*match.span(), *roots[root]))
    return found


# Plurals no root rule reads, for choices of one word: «الشكاوى» is «شكوى» of «نوع الطلب» (2026-12-31).
_ONE_WORD_PLURALS = {"شكاوي": "شكوي", "استفسارات": "استفسار", "اقتراحات": "اقتراح", "بلاغات": "بلاغ"}


def _plural_choices(text, catalog):
    """[(start, end, key, pairs)] of a choice of two words or more in its plural: «مشاكل الدفع» is «مشكلة دفع» of «نوع
    الطلب»; the model answered it with three guessed reports (2026-12-30). A choice written as it is comes first."""
    words = [(m.group(0), *m.span()) for m in re.finditer(r"\w+", text)]
    roots = [word_root(re.sub(r"^[وفبل](?=ال)", "", word)) for word, _, _ in words]
    found = []
    for word, start, end in words:
        single = _ONE_WORD_PLURALS.get(re.sub(r"^(?:[وفبل]{0,2}ال|لل)", "", word)) or _ONE_WORD_PLURALS.get(re.sub(r"^[وفبل]", "", word))
        if single and _choices(catalog).get(single) and not re.search(_NAMED, text[:start]):
            found.append((start, end, single, _choices(catalog)[single]))
    for key, pairs in _choices(catalog).items():
        parts = key.split()
        if not 2 <= len(parts) <= 5 or not re.fullmatch(r"[\u0600-\u06FF ]+", key):
            continue
        wanted = [word_root(part) for part in parts]
        if min(map(len, wanted)) < 3:
            continue
        for at in range(len(words) - len(wanted) + 1):
            # «وثائق المستودع» is the whole repository, not «وثائق المستودعات».
            # «طلبات الموظف رقم 12», «طلبات الموظف أمير» are his requests, not the kind «طلب موظف».
            if parts[-1] == "موظف" and re.match(r"\s+(?!هال|في|اللي|حسب)\w", text[words[at + len(wanted) - 1][2]:]):
                continue
            if "عامه" in parts and any(word in ("عام", "العام") for word, _, _ in words[at:at + len(wanted)]):
                continue
            if roots[at:at + len(wanted)] == wanted and not re.search(_NAMED, text[:words[at][1]]) and not any(
                    word.endswith("مستودع") for word, _, _ in words[at:at + len(wanted)]):
                found.append((words[at][1], words[at + len(wanted) - 1][2], key, pairs))
    return found


# «المعاملات الواردة من الموظف أمير» came from him; it names no place of receipt.
_CAME_FROM = re.compile(r"\s+(?:من|الي|لنا|الينا)(?!\w)")


_THE_DOCUMENTS = r"(?<!\w)[وفبل]{0,2}(?:ال)?(?:وثيقه|وثائق|وثايق|ملف|ملفات|مستند|مستندات|معامله|معاملات|طلب|طلبات)\s+(?:(?:اللي|التي|الي)\s+)?(?:(?:هي|تكون)\s+)?"
_PLACE_FIELD = re.compile(r"بلد|دوله|مدينه|منطقه|country|city|region")


def _short_choices(text, catalog):
    """[(start, end, key, pairs)] of a choice too short to stand anywhere («نشط», «قطر»), where its place in the question
    says what it is: «الوثائق النشطة», «دورات في قطر» (2026-12-31: another status was searched, the country was dropped)."""
    found = []
    for field in catalog.get("fields") or []:
        for value in dict.fromkeys([*(field.get("usedValues") or []), *(field.get("listValues") or [])]):
            for key in {_key(part) for part in [value, *value.split("/")]}:
                if not re.fullmatch(r"[\u0600-\u06FF]{3,4}", key) or key in ("نعم", "اخري") or (len(key) == 4 and key not in _GENERIC):
                    continue
                pattern = (r"(?<!\w)(?:(?:في|الي|من|دوله)\s+|[بل])(?P<word>" + key + r")(?!\w)" if _PLACE_FIELD.search(_key(field["name"])) else
                           _THE_DOCUMENTS + r"(?P<word>(?:ال)?" + key + r"ه?)(?!\w)")
                found += [(*match.span("word"), key, [(field["name"], value)]) for match in re.finditer(pattern, text)]
    return found


_YES_NO = re.compile(r"^هل\s+(?:تم|تمت)\s+(\w+)")
_DONE_BEFORE = re.compile(r"(?<!\w)(?:تم|تمت|تتم|يتم)\s+$")


def yes_no_conditions(text, catalog):
    """[(condition, word, start, end)] of a question about a yes/no field: «اللي تمت مراجعتها» is «هل تم مراجعة الوثيقة؟»
    = «نعم»; the model searched the tag «تم التدقيق» (2026-12-31). «ما تمت مراجعتها» is everything else."""
    found = []
    for field in catalog.get("fields") or []:
        name = _YES_NO.match(_key(field["name"]))
        yes = next((value for value in field.get("listValues") or [] if _key(value) == "نعم"), None)
        if not name or yes is None:
            continue
        root = word_root(name.group(1))
        for match in re.finditer(r"\w{2,}", text):
            word = match.group(0)
            done = _DONE_BEFORE.search(text[:match.start()])
            passive = re.fullmatch(r"(?:ال)?م(\w)(\w)و(\w)(?:ه|ات|ين)?", word)
            verb = re.fullmatch(r"ا[نت](\w{2,3}?)(?:ت|وا)?", word)
            said = ({word_root(word), word_root(re.sub(r"ت(?:ها|ه|هم)$", "ه", word)), word_root(re.sub(r"(?:ها|ه|هم)$", "", word))} if done else
                    {re.sub(r"(\w)\1$", r"\1", "".join(passive.groups()))} if passive else {verb.group(1)} if verb else set())
            if root not in said or len(root) < 2:
                continue
            start = done.start() if done else match.start()
            denied = re.search(_NEGATED_HERE, text[:start])
            found.append(({"field": field["name"], "operator": "not_equals" if denied else "equals", "value": yes}, text[start:match.end()], start, match.end()))
            break
    return found


def _named_values(text, catalog):
    """[(start, end, key, [(field, value)], value start, value end)] of a choice said together with its own field: «عامة في
    حقل السرية», «السرية فيها عامة أو سري». That field alone is meant: «السرية» there is a name, not a request for secret
    documents, and «عامة» is not «وثيقة عامة» of «مدى سرية الوثيقة» (the owner's test, 2026-12-31: 1 document instead of
    19). A department keeps the owner's rule of every department field; a negated value is left as it was."""
    fields = {}
    for key, pairs in _choices(catalog).items():
        for field, value in pairs:
            name = re.sub(r"[*؟?:]", "", _key(field)).strip()
            if len(name) >= 4 and "ادار" not in name:
                fields.setdefault(name, {}).setdefault(key, []).append((field, value))
    found = []
    for name, choices in fields.items():
        if name not in text:
            continue
        any_choice = "|".join(map(_pattern, sorted(choices, key=len, reverse=True)))
        for key, pairs in choices.items():
            for pattern in (r"(?P<value>" + _pattern(key) + r")\s+(?:في\s+(?:حقل\s+)?|بحقل\s+)" + re.escape(name) + r"(?!\w)",
                            r"(?<!\w)[وف]?(?:حقل\s+)?" + re.escape(name) + r"\s*(?:(?:فيها|فيه|تساوي|يساوي|قيمتها|قيمته)\s+|[=:]\s*)"
                            r"(?:(?:" + any_choice + r")\s+(?:او\s+|(?=و)))?(?P<value>" + _pattern(key) + r")"):
                found += [(*match.span(), key, pairs, *match.span("value")) for match in re.finditer(pattern, text) if not re.search(_NEGATED, text[:match.start()])]
    # «السرية فيها سري للغاية» holds «سري» too: the longest one is meant.
    found.sort(key=lambda item: item[4] - item[5])
    return [item for at, item in enumerate(found) if not any(item[4] < other[5] and other[4] < item[5] for other in found[:at])]


def value_hits(question, catalog, grounded_names=()):
    """Every List choice the question names, in order: {key, pairs [(field, value)], asked, start, end, negated}.

    Template, tag and folder names are removed first: «وسم تم نشر الوثيقة» is a tag even if a field offers that choice.
    negated is True right after a negator, None when a negator is only near it (left to the planner), otherwise False."""
    # «مستواها عادي» is «مستوى عادي» of «مستوى الوثيقة», not the priority «عادية» (2026-12-31).
    text = re.sub(r"(?<!\w)مستواها(?!\w)", "مستوي  ", _blank(_key(question), grounded_names))
    # «للشؤون القانونية» is «الشؤون القانونية» after its preposition; «سري للغاية» keeps its own.
    written = text
    attached = [match.start() for match in re.finditer(r"(?<!\w)لل(?=\w{3})(?!غايه)", text)]
    text = re.sub(r"(?<!\w)لل(?=\w{3})(?!غايه)", "ال", text)
    names = _field_name_spans(text, catalog)
    # «غير السرية حقت الشؤون القانونية»: the negator belongs to its own word, not to the next value.
    own = [asked for _, _, asked in negated_conditions(question, catalog)]
    hits = []
    for key, pairs in _choices(catalog).items():
        # «جاهزة للإتلاف» is itself a choice: read as written.
        for match in re.finditer(_pattern(key), written if re.search(r"(?<!\w)لل", key) else text):
            if re.search(_NAMED, text[:match.start()]) or _inside(*match.span(), names) or not re.search(r"(?<!\w)لل", key) and any(match.start() < at < match.end() for at in attached):
                continue  # «وثائق للموارد البشرية» is no «وثائق الموارد البشرية»
            if key in ("الوارده", "وارده", "الصادره", "صادره") and _CAME_FROM.match(text, match.end()):
                continue
            hits.append((match.start(), match.end(), key, pairs, match.group(0)))
        if done := re.fullmatch(r"تم (?:ال)?(\w{4,})", key):
            # «اللي تم إتلافها» is the status «تم الاتلاف», not the action «إتلاف» still to be done (2026-12-31).
            hits += [(*match.span(), key, pairs, match.group(0)) for match in re.finditer(r"(?<!\w)(?:تم|تمت|يتم)\s+(?:ال)?" + done.group(1) + r"(?:ها|ه|هم)(?!\w)", text)]
            # «كم وثيقة أتلفناها؟» (2026-12-31).
            hits += [(*match.span(), key, pairs, match.group(0)) for match in re.finditer(r"(?<!\w)(\w{3,}?)نا(?:ها|ه|هم)?(?!\w)", text)
                     if word_root(match.group(1)) == word_root(done.group(1))]
    said = _named_values(text, catalog)
    in_said = lambda low, high: any(low < end and start < high for start, end, *_ in said)
    hits = [hit for hit in hits if not in_said(*hit[:2])] + [
        (start, end, key, pairs, text[start:end]) for _, _, key, pairs, start, end in said]
    # The longest phrase wins over a phrase inside it.
    hits.sort(key=lambda hit: hit[0] - hit[1])
    kept = []
    for hit in hits:
        if not any(hit[0] < other[1] and other[0] < hit[1] for other in kept):
            kept.append(hit)
    short = _short_choices(text, catalog)
    for start, end, key, pairs in _plural_choices(text, catalog) + _passive_choices(text, catalog) + short:
        if not any(start < other[1] and other[0] < end for other in kept) and not _inside(start, end, names) and not in_said(start, end):
            kept.append((start, end, key, pairs, text[start:end]))
    # «إدارة الموارد البشرية» is also «الموارد البشرية» of the other department fields (the owner's decision of
    # 2026-12-20: every department field that holds the value).
    choices = _choices(catalog)
    kept = [(start, end, key, list(dict.fromkeys(pairs + [pair for name in ("", "ال") for pair in choices.get(
                name + key.removeprefix("ال").removeprefix(_DEPARTMENT), [])]))
             if key.removeprefix("ال").startswith(_DEPARTMENT) else pairs, asked) for start, end, key, pairs, asked in kept]
    kept.sort()
    for at, (start, end, key, pairs, asked) in enumerate(kept[:-1]):
        # «وثائق الموارد البشرية والمالية» are two departments, not the class «وثائق الموارد البشرية» and one (2026-12-31).
        name = key.removeprefix("وثائق ")
        departments = [pair for pair in choices.get(name, []) if "ادار" in _key(pair[0])]
        if name != key and departments and not text[end:kept[at + 1][0]].strip() and any("ادار" in _key(field) for field, _ in kept[at + 1][3]):
            kept[at] = (start, end, name, departments, asked)
    rest = "".join(" " if any(start <= at < end for start, end, *_ in kept) else char for at, char in enumerate(text))
    found = []
    for start, end, key, pairs, asked in kept:
        pairs, score = _named_fields(pairs, rest)
        # «قطر», «سنة»: a word this short is a value only beside its field's name.
        if len(key.replace(" ", "")) < 4 and not score and passive_root(re.sub(r"^[وف](?=م|ان|ات|ال)", "", asked)) is None and not any(start == low for low, *_ in short):
            continue
        before = text[:start]
        for word in own + [text[low:high] for low, high, *_ in kept if high <= start and re.search(_NEGATED_HERE, text[:low])]:
            before = re.sub(r"(?<!\w)[وف]?" + _NEGATORS + r"\s+" + re.escape(_key(word)) + r"(?!\w)", lambda m: " " * len(m.group(0)), before)
        negated = True if re.search(_NEGATED_HERE, before) else None if re.search(_NEGATED, before) else False
        found.append({"key": key, "pairs": pairs, "asked": asked, "start": start, "end": end, "negated": negated})
    return found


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


def negate(condition):
    """The opposite condition: «مو مؤرشفة» = the archive field is not «نعم»; an OR of conditions becomes an AND."""
    if condition.get("conditions") is not None:
        return {**condition, "logic": "and" if condition.get("logic") == "or" else "or",
                "conditions": [negate(child) for child in condition["conditions"]]}
    flipped = {"is_empty": "is_not_empty", "is_not_empty": "is_empty", "equals": "not_equals", "not_equals": "equals", "has_tag": "not_tag", "not_tag": "has_tag"}
    return {**condition, "operator": flipped[condition["operator"]]}


def _name_words(name):
    return {word for word in re.findall(r"[^\W_]{3,}", normalize_arabic(name).lower())} - _COMMON - {"isb", "sia"}


def known_field(leaf, catalog):
    """The condition for a planned value that the catalog knows under another field, or None. «طيب اعرضها لي» after
    «كم وثيقة أولويتها عالية؟» came back as Priority = «عالية», no choice of that List; «فواتير المورد amir» as
    Supplier_Name, never filled, while «ISB SIA - Supplier Name» holds that name (2026-12-30)."""
    if leaf.get("operator") not in ("equals", "not_equals") or not isinstance(leaf.get("value"), str) or not leaf.get("field"):
        return None
    fields = {field["name"]: field for field in catalog.get("fields") or []}
    own, key = fields.get(leaf["field"]), _key(leaf["value"])
    if own is None:
        return None
    choices = list(own.get("usedValues") or []) + list(own.get("listValues") or [])
    if choices:
        if any(key == _key(part) for value in choices for part in [str(value), *str(value).split("/")]):
            return None
        pairs = _choices(catalog).get(key) or []
    else:
        samples = catalog.get("fieldSamples") or {}
        if samples.get(leaf["field"]):
            return None
        same = [(name, str(value)) for name, values in samples.items() if name in fields and _name_words(name) & _name_words(leaf["field"])
                for value in values if _key(str(value)) == key]
        # A field never seen filled may still be: both are searched.
        pairs = [(leaf["field"], leaf["value"]), *same] if same else []
    pairs = list(dict.fromkeys(pairs))
    if not pairs or len(pairs) > 4:
        return None
    leaves = [{"field": name, "operator": leaf["operator"], "value": value} for name, value in pairs]
    return leaves[0] if len(leaves) == 1 else {"logic": "and" if leaf["operator"] == "not_equals" else "or", "conditions": leaves}


def ground_known_fields(node, catalog):
    """node with every such value under the field that holds it; the same object when nothing changes."""
    if not isinstance(node, dict):
        return node
    if node.get("conditions") is None:
        return known_field(node, catalog) or node
    children = [ground_known_fields(child, catalog) for child in node["conditions"]]
    return node if all(new is old for new, old in zip(children, node["conditions"])) else {**node, "conditions": children}


def close_choice(leaf, question, catalog):
    """The stored List value a planned Latin spelling of the question's Arabic name stands for: «الموظف إياد» was searched
    as «eiad» while the repository has «eyad» (2026-12-31). None unless exactly one value is one letter away."""
    value = str(leaf.get("value") or "").lower()
    if leaf.get("operator") not in ("equals", "contains") or not re.fullmatch(r"[a-z]{4,20}", value) or value in _key(question).lower():
        return None
    pairs = [(field["name"], choice) for field in catalog.get("fields") or [] for choice in dict.fromkeys([*(field.get("usedValues") or []), *(field.get("listValues") or [])])]
    if any(choice.lower() == value for _, choice in pairs):
        return None
    near = [(name, choice) for name, choice in pairs if re.fullmatch(r"[a-z]{4,20}", choice.lower()) and _one_letter(value, choice.lower())]
    return {"field": near[0][0], "operator": "equals", "value": near[0][1]} if len(near) == 1 else None


def _one_letter(first, second):
    """Whether two words differ by one letter: changed, added or left out."""
    if abs(len(first) - len(second)) > 1 or first == second:
        return False
    at = next((i for i, (a, b) in enumerate(zip(first, second)) if a != b), min(len(first), len(second)))
    return first[at + 1:] == second[at + 1:] if len(first) == len(second) else first[at + 1:] == second[at:] if len(first) > len(second) else first[at:] == second[at + 1:]


def ground_close_choices(node, question, catalog):
    """node with every such spelling replaced by the stored value; the same object when nothing changes."""
    if not isinstance(node, dict):
        return node
    if node.get("conditions") is None:
        return close_choice(node, question, catalog) or node
    children = [ground_close_choices(child, question, catalog) for child in node["conditions"]]
    return node if all(new is old for new, old in zip(children, node["conditions"])) else {**node, "conditions": children}


def sample_condition(question, catalog, taken=()):
    """The condition for a text field's value the question writes in full, from the catalog's few samples of each field,
    or None. Two words or more: one word («عقد») is too common to decide. Two fields with that value are alternatives."""
    text = " ".join(re.findall(r"\w+", normalize_arabic(question)))
    types = {field["name"]: (field.get("fieldType") or "").lower() for field in catalog.get("fields") or []}
    names = [*(catalog.get("templates") or []), *(tag["name"] for tag in catalog.get("tags") or []), *types, *(name for name in taken if name)]
    names = [" ".join(re.findall(r"\w+", normalize_arabic(name))) for name in names]
    found = {}
    for name, values in (catalog.get("fieldSamples") or {}).items():
        if types.get(name) != "string":
            continue
        for value in values:
            key = " ".join(re.findall(r"\w+", normalize_arabic(str(value))))
            if len(key.split()) < 2 or len(key) < 8 or not re.search(r"[^\W\d_]{3,}", key):
                continue
            match = re.search(r"(?<!\w)[وفبل]?" + re.escape(key) + r"(?!\w)", text)
            # «مجلد X», «قالب X», a negation: named otherwise or not wanted.
            if not match or any(key in other or other == key for other in names) or re.search(
                    r"(?:" + _IN_FOLDER + r"|(?<!\w)(?:مجلد|فولدر|قالب|وسم|غير|مش|مو|ما|ليس\w*|not)\s*$)", text[:match.start()]):
                continue
            found.setdefault(key, []).append({"field": name, "operator": "equals", "value": str(value)})
    if not found:
        return None
    leaves = found[max(found, key=len)]
    return leaves[0] if len(leaves) == 1 else {"logic": "or", "conditions": leaves}


def negated_conditions(question, catalog, glossary=None):
    """glossary_conditions for the terms the question negates right before their word («ومو مؤرشفة»)."""
    return glossary_conditions(question, catalog, glossary, negated=True)


def glossary_conditions(question, catalog, glossary=None, negated=False):
    """[(condition, words, word as asked)] of the glossary terms the question uses, for fields, templates and tags
    this repository has: «مؤرشفة» is a field value, «القرارات» the documents of template «القرار».

    A term is skipped when its word is negated (left to the planner), follows one of its notAfter words («حسب السرية»
    groups by the field, it asks for no secret documents) or belongs to another field the question names."""
    text = _key(question)
    names = _field_name_spans(text, catalog)
    said = _named_values(text, catalog)
    found = []
    for term in GLOSSARY if glossary is None else glossary:
        condition = applicable_condition(term.get("condition"), catalog)
        if condition is None:
            continue
        own = {leaf.get("field") for leaf in condition_leaves(condition)}
        after = [_key(cue) for cue in term.get("notAfter") or []]
        matches = []
        for word in term.get("words") or []:
            # Every place of the word: «المؤرشفة وغير المؤرشفة» says it both ways (2026-12-31).
            match = next((m for m in re.finditer(_pattern(word), text) if not _inside(*m.span(), names) and
                          not any(m.start() < end and start < m.end() for start, end, *_ in said) and
                          bool(re.search(_NEGATED_HERE if negated else _NEGATED, text[:m.start()] if negated else re.sub(
                              r"(?<!\w)[وفلب]{0,2}" + _NEGATORS + r"\s+" + _pattern(word), " ", text[:m.start()]))) == negated), None)
            if (not match or
                    re.search(_IN_FOLDER, text[:match.start()])):
                continue
            before = text[:match.start()]
            if after and re.search(r"(?<!\w)(?:" + "|".join(map(re.escape, after)) + r")\s*$", before):
                continue
            if _field_named_for(match.group(0), text, catalog, own):
                continue
            matches.append(match.group(0))
        if matches:
            # The longest word as asked: «وثيقة سرية» rather than «سري» inside it, so it ties with the List choice.
            found.append((negate(condition) if negated else condition, term.get("words") or [], max(matches, key=len)))
    if glossary is None:
        found += [(condition, [asked], asked) for condition, asked, _, _ in yes_no_conditions(text, catalog) if (condition["operator"] == "not_equals") == negated]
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


_OR = re.compile(r"(?<!\w)(?:او|or)(?!\w)")


def _value_conditions(hits, text):
    """[(condition, start, end, fields, words)] of the values the question names. Two values of the same field are
    either value («الحرجة أو العالية الأولوية», 2026-12-30: both were left to the model); a negated value of one
    field is «not_equals». Anything less certain is left out for the planner."""
    groups = []
    for hit in hits:
        fields = {field for field, _ in hit["pairs"]}
        departments = all("ادار" in _key(field) for field in fields)
        if hit["negated"] is None or (hit["negated"] and len(fields) > 1 and not departments):
            continue
        shared = next((g for g in groups if not hit["negated"] and not g["negated"] and g["fields"] & fields), None)
        if shared is None:
            groups.append({"fields": fields, "hits": [hit], "negated": hit["negated"]})
        else:
            # The owner's rule for departments: every department field that holds the value (2026-12-20).
            shared["fields"] = shared["fields"] | fields if departments and all("ادار" in _key(field) for field in shared["fields"]) else shared["fields"] & fields
            shared["hits"].append(hit)
    found = []
    for group in groups:
        leaves = [{"field": field, "operator": "not_equals" if group["negated"] else "equals", "value": value}
                  for hit in group["hits"] for field, value in hit["pairs"] if field in group["fields"]]
        # «لغير الموارد البشرية» is in none of the department fields.
        found.append((leaves[0] if len(leaves) == 1 else {"logic": "and" if group["negated"] else "or", "conditions": leaves},
                      group["hits"][0]["start"], group["hits"][-1]["end"], {field for h in group["hits"] for field, _ in h["pairs"]},
                      [hit["key"] for hit in group["hits"]]))
    return found


def _join(conditions, text):
    """One filter list from [(condition, start, end)]: conditions with «أو» between them are alternatives, the rest all
    apply. «المؤرشفة أو السرية» was planned as both at once."""
    joined, last_end = [], None
    values = lambda node: {(leaf.get("field"), leaf.get("value")) for leaf in condition_leaves(node) if leaf.get("field") and leaf.get("operator") == "equals"}
    for condition, start, end in sorted(conditions, key=lambda item: item[1]):
        if joined and len(text[last_end:start].split()) <= 2 and any(
                field == other and value != held for field, value in values(condition) for other, held in values(joined[-1])):
            # «الوثائق السرية والعامة»: one field never holds both, so either (2026-12-31).
            previous = joined.pop()
            alternatives = [leaf for node in (previous, condition) for leaf in (node["conditions"] if node.get("logic") == "or" else [node])]
            condition = {"logic": "or", "conditions": alternatives}
            joined.append(condition)
            last_end = max(end, last_end or 0)
            continue
        if joined and _OR.search(text[last_end:start]) and len(text[last_end:start].split()) <= 4:
            previous = joined.pop()
            condition = {"logic": "or", "conditions": [*(previous["conditions"] if previous.get("logic") == "or" else [previous]),
                                                      *(condition["conditions"] if condition.get("logic") == "or" else [condition])]}
        joined.append(condition)
        last_end = max(end, last_end or 0)
    return joined


_NUMBERED = re.compile(r"(?<!\w)[وفبل]?(ال)?(معامله|طلب|فاتوره|موظف|عميل|تكليف)\s+(?:(?:اللي|الذي)\s+)?(رقمها|رقمه|رقم)?\s*(\d{1,15})(?![\w/.-])")


def numbered(question, catalog):
    """(condition, number) of «الطلب رقم 100224» or «المعاملة 2011»: the filled fields «رقم الطلب», «رقم المعاملة». The model
    searched «رقم_الطلب» for a transaction, a field no document fills (2026-12-30). None when no such field holds values."""
    match = _NUMBERED.search(normalize_arabic(question))
    if not match:
        return None
    # «كم معاملة 2025؟» is a year, «المعاملة 2011» a number.
    definite, noun, called, number = match.groups()
    if not called and (noun != "معامله" or not definite and re.fullmatch(r"(?:19|20)\d\d", number)):
        return None
    samples, leaves = catalog.get("fieldSamples") or {}, []
    for field in catalog.get("fields") or []:
        name = re.sub(r"[_\s]+", " ", re.sub(r"\(\d\)", "", normalize_arabic(field["name"]))).strip()
        if re.sub(r"\bال", "", name) == "رقم " + noun and samples.get(field["name"]):
            leaves.append({"field": field["name"], "operator": "equals", "value": number})
    return ((leaves[0] if len(leaves) == 1 else {"logic": "or", "conditions": leaves}), number) if leaves else None


def passive_tags(text, catalog):
    """[(condition, word, start, end)] of a passive word that says one tag: «الوثائق المعتمدة» is the tag «تم الإعتماد»; the
    model searched «حالة الطلب» = «تم قبول الطلب» (2026-12-30). A List value of that root comes first (value_hits)."""
    generic = {"تم", "وثيق", "طلب", "معمل", word_root("الوثيقه"), word_root("المعامله")}
    tags = [(tag["name"], {word_root(word) for word in re.findall(r"\w+", _key(tag["name"]))} - generic) for tag in catalog.get("tags") or []]
    found = []
    for match in re.finditer(r"\w{5,}", text):
        root = passive_root(match.group(0)) or passive_root(re.sub(r"^[وف](?=م|ان|ات|ال)", "", match.group(0)))
        # «الطلبات المتأخرة» is the tag «متأخرة»; the model searched a text field for it (2026-12-31).
        plain = re.sub(r"^[وف]?(?:ال)?(?=\w{5})", "", match.group(0))
        named = [name for name, _ in tags if _key(name) == plain] or ([name for name, roots in tags if roots == {root}] if root else [])
        if len(named) != 1 or re.search(_NAMED, text[:match.start()]):
            continue
        before = text[:match.start()]
        # «الوثائق المرفوعة أمس» were uploaded: only a request is raised, «تم رفع الطلب» (2026-12-31).
        if root in ("رفع", "نش", "نشا") and not re.search(r"(?<!\w)[وفبل]?(?:ال)?(?:طلب|طلبات)\s+(?:اللي\s+)?$", before):
            continue
        if re.search(_NEGATED, before) and not re.search(_NEGATED_HERE, before):
            continue
        found.append(({"tag": named[0], "operator": "not_tag" if re.search(_NEGATED_HERE, before) else "has_tag"}, match.group(0), *match.span()))
    return found


_MADE_BY = re.compile(r"(?<!\w)[وف]?(?:(?:انشا|رفع|اضاف|ضاف|سوا|عمل|دخل|حمل)(?:ها|ه|هم)?|(?:created|uploaded|added)\s+by)\s+(?:(?:ال)?(?:موظف|مستخدم|يوزر|user)\s+)?(?P<who>[a-z][a-z0-9._-]{1,40})(?!\w)")


_TWO_MAKERS = re.compile(r"(?<!\w)(?:مين|منو|من|who)(?!\w).*?(?<!\w)(?:رفع|اضاف|ضاف|انشا|دخل|uploaded|created|added)(?!\w).*?(?<!\w)(?P<a>[a-z][a-z0-9._-]{1,40})\s+(?:ولا|او|ام|و|or|vs)\s*(?P<b>[a-z][a-z0-9._-]{1,40})(?!\w)")


def two_makers(text):
    """The two logins of «مين رفع وثائق أكثر، admin ولا eyad؟»: «ولا» between them is «or», it was read as «not eyad» (2026-12-31)."""
    match = _TWO_MAKERS.search(text.lower())
    return match and (match.group("a"), match.group("b"), match.start("a"), match.end("b"))


def made_by(text):
    """(login, start, end) of «اللي أنشأها eyad», or None: who made the document, not the field «اسم الموظف» (2026-12-31)."""
    match = _MADE_BY.search(text.lower())
    return (match.group("who"), match.start("who"), match.end("who")) if match and not re.search(_NEGATED, text[:match.start()]) else None


_HOLDS_NONE = r"(?<!\w)[وف]?(?:ما\s+(?:لها|له|فيها|فيه|عليها|عليه|عندها|لهم)|ما(?:لها|له|فيها|فيه|عليها|عليه)|بدون|من\s+غير|بلا|without)\s+(?:(?:اي|قيمه|حقل)\s+)*"


def empty_fields(question, catalog):
    """[(field, start, end)] of «اللي مالها أولوية»: the field with no value (2026-12-31). Not «بدون أولوية عالية»."""
    text, found = _key(question), []
    for field in catalog.get("fields") or []:
        name = re.sub(r"[*؟?:]", "", _key(field["name"])).strip()
        if len(name) < 5 or not re.search(r"[\u0600-\u06FF]", name) or name in ("الوثيقه", "المستند", "الملف", "التاريخ"):
            continue
        loose = r"\s+".join(r"(?:ال)?" + re.escape(re.sub(r"^ال(?=\w{3})", "", word)) for word in name.split())
        match = re.search(_HOLDS_NONE + r"(" + loose + r")(?=\s*(?:$|[؟?.,،]|(?:و(?!\w*ثائق)|او|ولا|هال|في|اللي|من|عندنا|انضاف)))", text)
        if match:
            found.append((field["name"], match.start(), match.end()))
    if len(found) > 1 and len({_key(name) for name, _, _ in found}) == 1:
        # «الأولوية» and «الاولوية» both exist: the one spelled as asked, else the one with choices.
        written = [item for item in found if item[0].removeprefix("ال") in question]
        listed = {f["name"] for f in catalog.get("fields") or [] if f.get("usedValues")}
        found = (written if len(written) == 1 else [item for item in found if item[0] in listed])[:1]
    return found if len({name for name, _, _ in found}) == 1 else []


def ground_field_values(plan, question, catalog, glossary=None, option=None):
    """Return the plan dict with the named List choices and glossary terms applied, or the plan unchanged.

    option is the clarification option the user picked («أ»): only its quoted choice counts. «(أ) وثائق أُنشئت في
    الأسبوع الماضي وحالة الأرشفة فيها «نعم»» lost the archive condition after the reply «أ» (2026-12-06); its other
    words are no field values."""
    if plan.get("operation") not in ("search", "group", "content"):
        return plan
    text = _key(question)
    names = [plan.get("folderName"), *(name for name, _ in template_mentions(question, catalog)),
             *(name for name, _ in mentioned_tags(question, catalog)), written_template(question, catalog)]
    hits = value_hits(question, catalog, names)
    if not hits:
        quoted = _quoted_field_value(question, catalog) or (_quoted_field_value(option, catalog) if option else None)
        if quoted is not None:
            at = max(text.find(quoted[2]), 0)
            hits = [{"key": quoted[0], "pairs": quoted[1], "asked": quoted[2], "start": at, "end": at + len(quoted[2]), "negated": False}]
    terms = []
    if pair := two_makers(text):
        filters = plan.get("filters")
        plan = {**plan, "filters": _without_fields(filters, {"creator", "اسم الموظف"}, pair[:2]) if filters else filters}
        terms.append({"condition": {"logic": "or", "conditions": [{"field": "creator", "operator": "equals", "value": login} for login in pair[:2]]},
                      "words": list(pair[:2]), "asked": text[pair[2]:pair[3]], "start": pair[2], "end": pair[3]})
    elif maker := made_by(text):
        login = re.search(re.escape(maker[0]), question, re.IGNORECASE)
        terms.append({"condition": {"field": "creator", "operator": "equals", "value": login.group(0) if login else maker[0]},
                      "words": [maker[0]], "asked": maker[0], "start": maker[1], "end": maker[2]})
    for name, start, end in empty_fields(question, catalog):
        terms.append({"condition": {"field": name, "operator": "is_empty"}, "words": [], "asked": text[start:end], "start": start, "end": end})
    # Without the template and tag names: «كرتها مجلد - سري للغاية» asks for no secrecy level (2026-12-30).
    unnamed = _blank(text, names[1:])
    for condition, words, asked in (glossary_conditions(unnamed, catalog, glossary) + negated_conditions(unnamed, catalog, glossary)):
        # The whole word: «مستوى سريتها سري للغاية» holds «سري» inside «سريتها» first (2026-12-30).
        whole = re.search(r"(?<!\w)" + re.escape(_key(asked)) + r"(?!\w)", unnamed)
        at = whole.start() if whole else max(unnamed.find(_key(asked)), 0)
        terms.append({"condition": condition, "words": words, "asked": asked, "start": at, "end": at + len(_key(asked))})
    if several_kinds(question, catalog):
        # «القرارات والتعاميم»: ground_catalog_scope has set both kinds.
        terms = [term for term in terms if not all(leaf.get("field") == "template" for leaf in condition_leaves(term["condition"]))]
    # A term said both ways («المؤرشفة وغير المؤرشفة») limits nothing: a count of it is grouped, see ground_breakdowns.
    opposite = lambda term: any(other["condition"] == negate(term["condition"]) or term["condition"] == negate(other["condition"]) for other in terms)
    terms = [term for term in terms if not opposite(term)]
    for condition, asked, start, end in passive_tags(_blank(text, names), catalog):
        if not any(start < item["end"] and item["start"] < end for item in hits + terms):
            terms.append({"condition": condition, "words": [asked], "asked": asked, "start": start, "end": end})
    # The owner's term wins over a List choice it spells out («تحت الإجراء» = the archive field only, not the
    # default «تحت الاجراء» of the indexing, scanning and audit fields, 2026-12-20); a longer choice wins over a
    # term word inside it («سري للغاية» is that choice of «السرية», not the secrecy term).
    clash = lambda hit, term: hit["start"] < term["end"] and term["start"] < hit["end"]
    hits = [hit for hit in hits if not any(clash(hit, term) and len(_key(term["asked"])) >= len(_key(hit["asked"])) for term in terms)]
    terms = [term for term in terms if not any(clash(hit, term) for hit in hits)]
    values = _value_conditions(hits, text)
    if any(leaf.get("value") == "طلبات الإجازة" for term in terms for leaf in condition_leaves(term["condition"])):
        # Leave requests keep the name in the text field «اسم_الموظف», assets in the List «اسم الموظف» (see employee_fields):
        # «إجازات أمير» looks in both (2026-12-31).
        spelled = {_key(f["name"]).replace("_", " "): f["name"] for f in catalog.get("fields") or [] if (f.get("fieldType") or "").lower() == "string" and "_" in f["name"]}
        values = [({"logic": "or", "conditions": [condition, {"field": spelled[_key(condition["field"])], "operator": "contains", "value": condition["value"]}]}, start, end, fields, keys)
                  if condition.get("operator") == "equals" and _key(condition["field"]) in spelled and "موظف" in _key(condition["field"]) else (condition, start, end, fields, keys)
                  for condition, start, end, fields, keys in values]
    if not values and not terms:
        return plan
    # Conditions the question never states go first: with «القرارات المؤرشفة» the model also asked for
    # Status = «تم الارشفة» (2026-10-29).
    asked = [name for name in names if name] + [hit["asked"] for hit in hits] + [term["asked"] for term in terms]
    filters = without_unasked_fields(plan.get("filters"), question + (" " + option if option else ""), asked)
    grounded = dict(plan)
    for _, _, _, fields, keys in values:
        filters = _without_fields(filters, fields, keys)
    for term in terms:
        leaves = list(condition_leaves(term["condition"]))
        fields = {leaf["field"] for leaf in leaves if leaf.get("field")}
        filters = _without_fields(filters, fields, term["words"], {leaf["tag"] for leaf in leaves if leaf.get("tag")})
        if "template" in fields:
            grounded["template"] = None
    for condition in _join([(condition, start, end) for condition, start, end, _, _ in values] +
                           [(json.loads(json.dumps(term["condition"])), term["start"], term["end"]) for term in terms], text):
        filters = _and(filters, condition)
    if filters == plan.get("filters") and grounded.get("template") == plan.get("template"):
        return plan
    return {**grounded, "filters": filters, "requiresFilter": True}
