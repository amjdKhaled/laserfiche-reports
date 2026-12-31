"""Deterministic template and tag scope from the live catalog.

The planner model dropped explicit templates and tags: «الوثائق التي قالبها القرار» and «عليها وسم تم الإعتماد»
came back as the whole repository (2026-10-29, four wordings each). A template or tag named after its cue word
(«قالب/تمبلت/كرت الفهرسة X», «وسم/تاج X») has one meaning, so it is applied here. Names are matched after Arabic
spelling normalization, with or without «ال» and spaces («تمبلت قرار» is the template «القرار»). Only a name that
exists in the catalog is applied; a partial or ambiguous name stays with the planner.
"""
import re

from calendar_grounding import normalize_arabic, word_root
from scope_grounding import without_unasked_fields

_LEAD = r"(?<!\w)[وفبل]{0,2}"
# «كرت/بطاقة الفهرسة» and «كرت الأرشفة/الأرشيف» are what users call a template (2026-10-29).
_TEMPLATE_CUE = (_LEAD + r"(?:ال)?(?:قالب(?:\s+(?:ال)?فهرسه)?|قوالب|تيمبليت|تيمبليتات|تيكبليت|تمبلييت|تمبلت|تمبليت|تيمبلت|تمبلتس|تيمبلتس|تمبلات|تمبليتات|template|templates|"
                 r"(?:كرت|كارت|بطاقه|كروت|كروته|بطاقات)\s+(?:ال)?(?:فهرس(?:ه|ت)?|ارشفه|ارشيف)|"
                 # «كرتها مجلد - سري» (2026-12-30): with its pronoun, «كرت» alone is the index card.
                 r"(?:كرت|كارت)(?=ها|ه(?!\w)|هم)|"
                 r"(?:index|archive|archiving|metadata)\s+cards?|metadata\s+templates?)(?:ها|ه|هم)?(?!\w)")
_TAG_CUE = _LEAD + r"(?:ال)?(?:وسم|وسوم|اوسمه|تاج|تاغ|tag|tags|tagged|labeled|labelled)(?:ها|ه|هم)?(?!\w)"
# Negation words, Egyptian and English: «مالهاش قالب»، «لا تحتوي على كرت فهرسة»، «without a template».
# «ما هي/ما هو» asks a question: «ما هي الملفات المؤرشفة» counted every document as not archived (2026-11-02).
# «ما الحقول والقوالب المتاحة؟» asks a question too: it was read as documents without a template (2026-12-06).
# «ما لها/ما الها قالب» still negates.
_NEGATORS = (r"(?:مش|مو|مب|موب|ما(?!\s+(?:(?:هي|هو|هم|هما|تحته|تحتها|بداخله|بداخلها|داخله|داخلها|بين)(?!\w)|ال(?!ها(?!\w)|هم(?!\w)|ه(?!\w))\w{2,}))|ليس|ليست|لا|لم|لن|بدون|من\s+غير|غير|بلا|مالهاش|ملهاش|مالهوش|ملهوش|مفيهاش|ماعندهاش|معندهاش|ماعليهاش|"
             r"معليهاش|ما(?:لها|له|لهم|عليها|عليه|فيها|فيه|عندها|عنده)(?!\w)|"
             # «كم وثيقة ما هي PDF؟»: right after the documents «ما هي» is a negation, not «what are» (2026-12-31).
             r"(?:(?<=وثيقه\s)|(?<=وثائق\s)|(?<=ملف\s)|(?<=ملفات\s)|(?<=اللي\s)|(?<=التي\s))ما\s+(?:هي|هو|هم)|"
             r"without|no|not|do\s+not|does\s+not|don'?t|doesn'?t|isn'?t|lacking|missing)")
# Words between the cue and the name: «قالبها القرار»، «قالب اسمه "القرار"»، «قالبها مش القرار»، «template named X».
_LINK = (r"\s*(?:(?:(?:اسمه|اسمها|حقها|حقه|حقتها|حق|بتاعه|بتاعها|بتاعتها|بتاعته|هو|هي|يساوي|يكون|تكون|is|named|called|equals|"
         r"مش|مو|مب|موب|ليس|ليست|غير|not|isn'?t|with|as|the)(?!\w)|[=:])\s*)*[\"'«“]?\s*")
_NEGATION = _NEGATORS + r"\s+(?:\S+\s+){0,2}$"
_LINK_NEGATION = re.compile(r"(?<!\w)(?:مش|مو|مب|موب|ليس|ليست|غير|not|isn'?t)(?!\w)")


def _name_pattern(name):
    """Regex for a catalog name in normalized text: optional «ال», any spacing, then a word boundary."""
    key = normalize_arabic(name)
    key = (key[2:] if key.startswith("ال") and len(key) > 3 else key).replace(" ", "")
    return r"(?:ال)?" + r"\s*".join(re.escape(c) for c in key) + r"(?!\w)"


def _cues(question, cue, names):
    """[(name, negated)] for each cue word: the unique longest catalog name right after it, None when no name
    follows, False when the name is ambiguous."""
    text = normalize_arabic(question)
    found = []
    for match in re.finditer(cue + _LINK, text):
        negated = bool(re.search(_NEGATION, text[:match.start()]) or _LINK_NEGATION.search(match.group(0)))
        position = match.end()
        while True:
            hits = [(name, found_at) for name in names if (found_at := re.match(_name_pattern(name), text[position:]))]
            longest = max((len(normalize_arabic(name).replace(" ", "")) for name, _ in hits), default=0)
            best = [(name, at) for name, at in hits if len(normalize_arabic(name).replace(" ", "")) == longest]
            found.append((best[0][0] if len(best) == 1 else None if not hits else False, negated))
            # A list continues the cue: «قالب القرار أو التعميم»، «template X or Y».
            joined = re.match(r"\s*(?:او|و|or|and|[,،])\s*", text[position + best[0][1].end():]) if len(best) == 1 else None
            if joined is None:
                break
            position += best[0][1].end() + joined.end()
            if not any(re.match(_name_pattern(name), text[position:]) for name in names):
                break
    return found


def _named_before(question, cue_word, names):
    """[(name, negated)] for English word order, the name before its cue: «the General template», «the X tag»."""
    text = normalize_arabic(question)
    found = []
    for name in names:
        for match in re.finditer(r"(?<![\w])" + _name_pattern(name) + r"\s+" + cue_word + r"(?!\w)", text):
            found.append((name, bool(re.search(_NEGATION, text[:match.start()].removesuffix("the ")))))
    return found


def template_mentions(question, catalog):
    """[(template name, negated)] named after a template cue word, or before it in English."""
    found = {}
    names = catalog.get("templates") or []
    cued = _cues(question, _TEMPLATE_CUE, names)
    if not any(name for name, _ in cued):
        simple_cue = _TEMPLATE_CUE.replace(r"قالب(?:\s+(?:ال)?فهرسه)?", "قالب")
        cued = _cues(question, simple_cue, names)
    for name, negated in cued + _named_before(question, r"templates?", names):
        if name:
            found.setdefault(name, negated)
    return list(found.items())


def mentioned_templates(question, catalog):
    return [name for name, negated in template_mentions(question, catalog) if not negated]


def without_template(question, catalog):
    """True for «الوثائق اللي مالهاش كرت فهرسة» / «documents without a template»: a negated cue naming no template."""
    return any(name is None and negated for name, negated in _cues(question, _TEMPLATE_CUE, catalog.get("templates") or []))


def mentioned_tags(question, catalog):
    """[(tag name, negated)] named after a tag cue word."""
    tags = {}
    names = [tag["name"] for tag in catalog.get("tags") or []]
    for name, negated in _cues(question, _TAG_CUE, names) + _named_before(question, r"tags?", names):
        if name:
            tags.setdefault(name, negated)
    return list(tags.items())


def _same(value, name):
    return isinstance(value, str) and normalize_arabic(value).replace(" ", "") == normalize_arabic(name).replace(" ", "")


def _without(node, names, templates_too=False):
    """Drop name/template/metadata leaves whose value is one of the grounded names (the model's stand-in for them),
    and with templates_too every template condition the model planned."""
    if not isinstance(node, dict):
        return node
    if node.get("conditions") is not None:
        kept = [child for child in (_without(c, names, templates_too) for c in node["conditions"]) if child is not None]
        return None if not kept else kept[0] if len(kept) == 1 else {**node, "conditions": kept}
    # «آخر تعميم نزل» was also narrowed to Subject contains «تعميم», the template's own word (2026-12-31).
    word = normalize_arabic(str(node.get("value") or "")).strip()
    if node.get("operator") == "contains" and re.fullmatch(r"\w{4,}", word) and any(
            re.fullmatch(r"\w{4,}", normalize_arabic(name)) and word_root(word) == word_root(normalize_arabic(name)) for name in names):
        return None
    if node.get("tag") is None and (any(_same(node.get("value"), name) for name in names) or
                                    (templates_too and node.get("field") == "template")):
        return None
    return node


def _has_tag(node, name):
    if not isinstance(node, dict):
        return False
    return _same(node.get("tag"), name) or any(_has_tag(child, name) for child in node.get("conditions") or [])


def _without_tag(node, name):
    if not isinstance(node, dict):
        return node
    if node.get("conditions") is not None:
        kept = [child for child in (_without_tag(c, name) for c in node["conditions"]) if child is not None]
        return None if not kept else kept[0] if len(kept) == 1 else {**node, "conditions": kept}
    return None if _same(node.get("tag"), name) else node


def _without_other_tags(node, tags, question):
    """Drop tag conditions on a tag the question never writes once it names its tags: «وسم متأخرة» came back as
    «متأخرة» AND «متأخرة (2)», and «التاج بتاعها تم الاعتماد» with «تم القبول» added (2026-12-05)."""
    if not isinstance(node, dict):
        return node
    if node.get("conditions") is not None:
        kept = [child for child in (_without_other_tags(c, tags, question) for c in node["conditions"]) if child is not None]
        return None if not kept else kept[0] if len(kept) == 1 else {**node, "conditions": kept}
    tag = node.get("tag")
    if tag is None or any(_same(tag, name) for name in tags):
        return node
    return node if normalize_arabic(tag).replace(" ", "") in normalize_arabic(question).replace(" ", "") else None


def _and(filters, leaf):
    if filters is None:
        return leaf
    if filters.get("logic") == "and" and filters.get("conditions") is not None:
        return {**filters, "conditions": [*filters["conditions"], leaf]}
    return {"logic": "and", "conditions": [filters, leaf]}


def written_template(question, catalog):
    """The one long template name (three words or more) the question writes in full with no cue word, or None.

    Prompt v2 planned «الوثائق الموجودة في مركز الوطني للوثائق و المحفوظات» as the status value «تم الايداع (المركز
    الوطني)» in 2 of 4 runs (2026-12-21). A full multi-word template name is the template; a short one («القرار») is
    too common a word to decide alone, and one named as a folder or after a negation is left alone."""
    text = normalize_arabic(question)
    hits = []
    for name in catalog.get("templates") or []:
        if len(re.findall(r"\w+", normalize_arabic(name))) < 3:
            continue
        for match in re.finditer(r"(?<!\w)" + _name_pattern(name), text):
            before = text[:match.start()]
            if re.search(r"(?:مجلد|فولدر|دوسيه|folder)\s*$", before) or re.search(_NEGATION, before[-25:]):
                continue
            hits.append(name)
    longest = max((len(normalize_arabic(name).replace(" ", "")) for name in hits), default=0)
    best = {name for name in hits if len(normalize_arabic(name).replace(" ", "")) == longest}
    return best.pop() if len(best) == 1 else None


# A template named by its kind of document: «وثيقة شراء», «طلب تصليح». Its plural names the same template.
_KINDS = {"وثيقه", "طلب", "طلبات", "كرت", "نموذج", "عقد"}


def plural_template(question, catalog):
    """The template whose plural the question asks for: «ابغى كل التعاميم» is template «التعميم», «وثائق الشراء» is
    «وثيقة شراء», or None. The model answered the first with the decisions (2026-12-30). One word counts only in a
    form other than the name itself («موضوع التعميم» stays with the planner), after no folder or tag word, and
    never when two templates fit."""
    text = normalize_arabic(question)
    words = [(m.group(0), m.start()) for m in re.finditer(r"\w+", text)]
    # «للدورات» and «لدورة» without their preposition: «طلبات الترشيح للدورات» is «طلب ترشيح لدورة تدريبية».
    root = lambda word: word_root(re.sub(r"^ل(?=\w{4})", "", re.sub(r"^(?:[وفبل](?=ال)|لل(?=\w{3}))", "", word)))
    roots = [root(word) for word, _ in words]
    found = {}
    for name in catalog.get("templates") or []:
        key = normalize_arabic(name)
        parts = re.findall(r"\w+", key)
        if not parts or not re.search(r"[\u0600-\u06FF]", key) or (len(parts) > 1 and parts[0] not in _KINDS):
            continue
        wanted = [root(part) for part in parts]
        if min(map(len, wanted)) < 2 or sum(map(len, wanted)) < (3 if len(wanted) == 1 else 5):
            continue
        # «طلب ترشيح لدورة» is «طلب ترشيح لدورة تدريبية»: a long name without its last word.
        full = list(range(len(words) - len(wanted) + 1))
        if len(wanted) >= 4 and not any(roots[at:at + len(wanted)] == wanted for at in full):
            wanted, parts = wanted[:-1], parts[:-1]
        for at in range(len(words) - len(wanted) + 1):
            if roots[at:at + len(wanted)] != wanted:
                continue
            start = words[at][1]
            end = words[at + len(wanted) - 1][1] + len(words[at + len(wanted) - 1][0])
            before = text[:start]
            if (re.search(r"(?:" + _TAG_CUE + r"|(?<!\w)(?:[وفبل]{0,2}(?:ال)?(?:مجلد|فولدر|دوسيه|ملف)|تم))\s*$", before) or
                    re.search(_NEGATION, before[-25:]) or re.search(r"(?<!\w)(?:حسب|بحسب|لكل)\s*$", before)):
                continue
            plural = words[at][0] != parts[0] and re.sub(r"^[وفبل]{0,2}(?:ال)?", "", words[at][0]) != re.sub(r"^ال", "", parts[0])
            # «كم قرار صدر في 2026؟», «آخر قرار»: the bare word is the kind of document right after a count or an order.
            counted = not words[at][0].startswith("ال") and re.search(
                r"(?<!\w)[وف]?(?:كم|كام|احدث|اخر|اقدم|اول|كل|اي|عدد)(?:\s+\d+)?\s*$", before)
            if len(parts) == 1 and not plural and not counted:
                continue
            found[name] = max(found.get(name, 0), 2 if re.sub(r"\s", "", key) in re.sub(r"\s", "", text[start:end]) else 1)
    best = [name for name, score in found.items() if score == max(found.values())]
    return best[0] if len(best) == 1 else None


_EXCEPTION = re.compile(r"(?<!\w)و?(?:ما\s*عدا|عدا|إلا|الا|إلّا|باستثناء|بإستثناء|بخلاف)\s+(?=\w)")
_ONLY = re.compile(r"(?<!\w)(?:ما|لا|مو|مش|ليس|وش|ايش|هل)\s+(?:\S+\s+){1,4}(?:إلا|الا|إلّا)\s")


def spread_exception(question):
    """«القرارات إلا السرية» and «الوثائق ما عدا السرية والمؤرشفة» with «غير» before each excluded word: the first was
    answered with the secret decisions, the second excluded only its first word (2026-12-31). «ما عندنا إلا» is no exception."""
    match = _EXCEPTION.search(question)
    if not match or _ONLY.search(question) or len(_EXCEPTION.findall(question)) != 1:
        return question
    rest = re.sub(r"(?<!\w)(?:و|و\s+|أو\s+|او\s+)(?=ال\w{3})", "وغير ", question[match.end():])
    return question[:match.start()] + "غير " + rest


_COMPARED = re.compile(r"(?<!\w)(?:أكثر|اكثر|أكتر|اكتر|أقل|اقل|more|most|less)(?!\w)(?!\s+من)")
_DENIED = re.compile(r"(?<!\w)(?:ما|لا|مو|مب|مهو|مش|ليس|ليست|غير|بدون|ماهي|مالها|ماعليها)(?!\w)")


def spread_choice(question):
    """«admin ولا eyad» and «القرارات ولا التعاميم أكثر؟» with «أو»: here «ولا» offers a choice, it denies nothing (2026-12-31)."""
    if not _COMPARED.search(question) or _DENIED.search(question):
        return question
    return re.sub(r"(?<=\w)\s+ولا\s+(?=\w)", " أو ", question)


def picks_one(question):
    """Whether the question asks which of the named things is more: the names stay conditions of the breakdown."""
    return bool(_COMPARED.search(question) and not _DENIED.search(question) and re.search(r"(?<=\w)\s+(?:أو|او|ولا|or)\s+(?=\w)", question))


def _plain_kinds(text, catalog):
    """[(start, end, template)] of the one-word templates written as a kind of document, in any number: «التعاميم», «قرار»."""
    roots = {}
    for name in catalog.get("templates") or []:
        key = normalize_arabic(name)
        if re.fullmatch(r"[\u0600-\u06FF]+", key) and len(word_root(key)) >= 3:
            roots.setdefault(word_root(key), []).append(name)
    return [(m.start(), m.end(), roots[root][0]) for m in re.finditer(r"\w{4,}", text)
            if len(roots.get(root := word_root(re.sub(r"^[وفبل](?=ال)|^و(?=\w{4})", "", m.group(0))), [])) == 1]


def several_kinds(question, catalog):
    """[(template, negated, words as asked)] of the kinds of document the question names together or excludes: «القرارات
    والتعاميم السرية», «الوثائق السرية ما عدا القرارات»; [] when it names one kind or none. Both were answered with the
    decisions alone, or with an invented tag (2026-12-31)."""
    from value_grounding import condition_leaves, glossary_conditions
    text = normalize_arabic(question).lower()
    if template_mentions(question, catalog) or re.search(r"(?<!\w)[وفبل]{0,2}(?:ال)?(?:مجلد|فولدر|دوسيه|وسم|تاج|اسمها|اسمه|موضوع|عنوان)", text):
        return []
    spans = [(start, end, [name]) for start, end, name in _plain_kinds(text, catalog)]
    for negated in (False, True):
        for condition, _, asked in glossary_conditions(question, catalog, negated=negated):
            leaves = list(condition_leaves(condition))
            if all(leaf.get("field") == "template" for leaf in leaves) and (match := re.search(r"(?<!\w)[وفبل]{0,2}" + re.escape(normalize_arabic(asked).lower()) + r"(?!\w)", text)):
                spans = [span for span in spans if span[1] <= match.start() or match.end() <= span[0]]
                spans.append((*match.span(), [leaf["value"] for leaf in leaves]))
    spans.sort()
    chains = []
    for span in spans:
        between = text[chains[-1][-1][1]:span[0]] if chains else ""
        joined = re.fullmatch(r"\s*(?:(?:او|or|and|و|,|،|وكمان|ولا|وايضا)\s*)?", between) and (text[span[0]] == "و" or between.strip())
        if chains and joined:
            chains[-1].append(span)
        else:
            chains.append([span])
    found = []
    for chain in chains:
        before = text[:chain[0][0]]
        negated = bool(re.search(r"(?<!\w)(?:و?(?:ما\s*)?عدا|و?الا|باستثناء|بخلاف|بدون|من\s+غير|غير|مو|مب|مش|except|excluding)\s+$", before))
        if re.search(r"(?<!\w)(?:حسب|بحسب|لكل|عن|في|تم)\s*$", before):
            continue
        found += [(name, negated, text[start:end]) for start, end, names in chain for name in names]
    kinds = {name for name, _, _ in found}
    chained = any(len(chain) > 1 for chain in chains)
    return found if len(kinds) > 1 and chained or any(negated for _, negated, _ in found) else []


def unknown_variant(question, catalog):
    """(template, variant) of a template named with a parenthesis no live template has, or None: «المركز الوطني للوثائق
    و المحفوظات (احمر)» was answered with the documents of the base template and no word about it (2026-12-30)."""
    text = normalize_arabic(question)
    for name in [name for name, _ in template_mentions(question, catalog)] + [written_template(question, catalog)]:
        if not name:
            continue
        match = re.search(_name_pattern(name) + r"\s*\(\s*([^()]{1,40}?)\s*\)", text)
        if match:
            return name, match.group(1)
    return None


def _joined_by_or(question, names):
    """True when the question writes «أو» between the names: «وسم تم الإعتماد أو وسم تم القبول»."""
    text = normalize_arabic(question)
    spans = sorted(m.span() for name in names if (m := re.search(_name_pattern(name), text)))
    return len(spans) > 1 and all(re.search(r"(?<!\w)(?:او|or)(?!\w)", text[a[1]:b[0]]) for a, b in zip(spans, spans[1:]))


def ground_catalog_scope(plan, question, catalog):
    """Return the plan dict with explicit templates and tags applied, or the plan unchanged."""
    if plan.get("operation") not in ("search", "group", "content"):
        return plan
    mentions, tags = template_mentions(question, catalog), mentioned_tags(question, catalog)
    if not mentions and not without_template(question, catalog) and (written := written_template(question, catalog) or
                                                                     plural_template(question, catalog)):
        mentions = [(written, False)]
    kinds = [] if mentions and not plural_template(question, catalog) else several_kinds(question, catalog)
    if kinds:
        mentions = list(dict.fromkeys((name, negated) for name, negated, _ in kinds))
    untemplated = without_template(question, catalog)
    templates = [name for name, negated in mentions if not negated]
    excluded = [name for name, negated in mentions if negated]
    # A document has one template, so «قالب القرار أو التعميم» (or «… والتعميم») is either template (2026-10-29: the
    # model kept only one of them).
    either = templates if len(templates) > 1 else []
    if either:
        templates = []
    if not templates and not either and not excluded and not untemplated and not tags:
        return plan
    grounded = dict(plan)
    names = templates + either + excluded + [name for name, _ in tags]
    # A document has one template: with «قالب وثيقة شراء» named, a planned «template = PO_System_Templete» can only
    # contradict it (2026-12-05), so every planned template condition goes and the named ones are applied below.
    filters = _without(plan.get("filters"), names, templates_too=bool(templates or either or excluded or untemplated))
    if tags:
        filters = _without_other_tags(filters, [name for name, _ in tags], question)
    if grounded.get("name") is not None and any(_same(grounded["name"], name) for name in names):
        grounded["name"] = None
    if templates:
        grounded["template"] = templates[0]
    elif either or excluded or untemplated:
        grounded["template"] = None
    if either:
        filters = _and(filters, {"logic": "or", "conditions": [{"field": "template", "operator": "equals", "value": name} for name in either]})
    for name in excluded:
        filters = _and(filters, {"field": "template", "operator": "not_equals", "value": name})
    if untemplated and not excluded:
        filters = _and(filters, {"field": "template", "operator": "is_empty"})
    if len(tags) > 1 and not any(negated for _, negated in tags) and _joined_by_or(question, [name for name, _ in tags]):
        for name, _ in tags:
            filters = _without_tag(filters, name)
        filters = _and(filters, {"logic": "or", "conditions": [{"tag": name, "operator": "has_tag"} for name, _ in tags]})
        tags = []
    for name, negated in tags:
        if not _has_tag(filters, name):
            filters = _and(filters, {"tag": name, "operator": "not_tag" if negated else "has_tag"})
    grounded["filters"] = without_unasked_fields(filters, question, names)
    if grounded == plan:
        return plan
    grounded["requiresFilter"] = True
    return grounded
