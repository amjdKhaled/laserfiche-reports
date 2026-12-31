#!/usr/bin/env python3
"""Plan the real questions in real_questions.json with the production model and settings, then
compare each plan with its expected plan.

python evaluate_real_questions.py --catalog <repository catalog JSON> --output real-questions-result.json

The catalog is a GetRepositorySchema snapshot (the "catalog" of a route_input planner trace); it
holds repository field names and stays outside Git. A failed case is a planning error to fix in
the planner or its grounding, never a reason to add a handler for that question.
"""
import argparse
import contextlib
import hashlib
import io
import json
import re
import sys
import time
from datetime import date, timedelta
from pathlib import Path

from langchain_ollama import ChatOllama

from calendar_grounding import normalize_arabic
from condition_check import _COUNTS
import server
from server import CODE_FIRST, DEFAULT_CHAT_MODEL, check_ollama, plan_reports


def key(value):
    """Spelling- and spacing-insensitive name, as the backend matches names."""
    return normalize_arabic(value).replace(" ", "").replace(" ", "") if isinstance(value, str) else value


def canonical_filter(node):
    """Express a single-day date as in_period, and drop unset members."""
    if not isinstance(node, dict):
        return node
    node = {k: v for k, v in node.items() if v is not None}
    if isinstance(node.get("period"), dict):
        node["period"] = {k: v for k, v in node["period"].items() if v is not None}
    if "conditions" in node:
        conditions = [canonical_filter(child) for child in node["conditions"]]
        if len(conditions) == 1:
            return conditions[0]
        # «قالب و تاريخ» and «تاريخ و قالب» select the same documents.
        node["conditions"] = sorted(conditions, key=lambda c: json.dumps(c, ensure_ascii=False, sort_keys=True))
        return node
    day = None
    if node.get("operator") == "equals" and node.get("field") in ("created", "modified"):
        day = date.fromisoformat(str(node["value"])[:10])
    elif node.get("operator") in ("between", "date_between") and node.get("field") in ("created", "modified"):
        low, high = date.fromisoformat(str(node["value"])[:10]), date.fromisoformat(str(node["upper"])[:10])
        day = low if high in (low, low + timedelta(days=1)) else None
    if day is not None:
        return {"field": node["field"], "operator": "in_period", "period": {"year": day.year, "month": day.month, "day": day.day}}
    for name in ("field", "value", "tag"):
        if name in node:
            node[name] = key(node[name])
    return node


def leaves(node):
    """Every condition of a filter tree, canonical."""
    node = canonical_filter(node)
    if not isinstance(node, dict):
        return []
    return [leaf for child in node["conditions"] for leaf in leaves(child)] if "conditions" in node else [node]


def invented_ids(plan, context):
    """Entry or folder IDs the user never wrote. The site rejects the whole plan («خطة الذكاء الاصطناعي غير صالحة»),
    so it fails whatever its conditions (qwen3:8b invented 10001, 10002 … on 2026-12-05)."""
    written = {int(number) for number in re.findall(r"\d+", context)}
    ids = [i for i in (plan.get("entryIds") or []) + ([plan["folderId"]] if plan.get("folderId") else []) if i not in written]
    return [f"invented ids {ids}"] if ids else []


TODAY = None
# A suite with "strict": true also fails a plan that narrows by something the question never said.
STRICT = False
NARROWING = ("template", "folderName", "folderId", "entryIds", "name", "field", "from")


def bound_days(leaf):
    found = [str(leaf[k])[:10] for k in ("value", "upper") if leaf.get(k)]
    for k in ("relative", "upperRelative"):
        relative = {a: b for a, b in (leaf.get(k) or {}).items() if b is not None}
        if relative and TODAY:
            unit, offset = relative.get("unit", "day"), relative.get("offset", 0)
            if unit in ("day", "week"):
                found.append((TODAY + timedelta(days=offset * (7 if unit == "week" else 1))).isoformat())
            else:
                months = TODAY.year * 12 + TODAY.month - 1 + offset * (12 if unit == "year" else 1)
                last = (date(months // 12 + (months % 12 == 11), (months + 1) % 12 + 1, 1) - timedelta(days=1)).day
                found.append(date(months // 12, months % 12 + 1, min(TODAY.day, last)).isoformat())
    period = leaf.get("period") or {}
    if period:
        found.append(date(period["year"], period.get("month") or 1, period.get("day") or 1).isoformat())
    return found


def mismatches(plan, expect):
    problems = [f"extra {member} {plan[member]!r}" for member in NARROWING
                if STRICT and "leaves" in expect and plan.get(member) and member not in expect]
    for name, wanted in expect.items():
        if name == "anyOf":
            # Several plans answer the question correctly: report the closest one.
            tried = [mismatches(plan, option) for option in wanted]
            problems += min(tried, key=len)
        elif name == "group":
            planned = [[key(g["field"]), g.get("bucket")] for g in plan.get("groupFields") or []] or (
                [[key(plan["groupBy"]), None]] if plan.get("groupBy") else [])
            if planned != [[key(field), bucket] for field, bucket in wanted]:
                problems.append(f"group {planned}")
        elif name == "metric":
            if not any([m.get("function"), key(m.get("field"))] == [wanted[0], key(wanted[1])] for m in plan.get("metrics") or []):
                problems.append(f"metrics {plan.get('metrics')}")
        elif name == "hasValue":
            # The value is searched for, in whichever field (or name) holds it.
            texts = [str(leaf.get("value", "")) for leaf in leaves(plan.get("filters"))] + [key(plan.get("name") or ""), key(plan.get("template") or "")]
            if not any(key(wanted) in text for text in texts):
                problems.append(f"value {wanted} not searched: {json.dumps(plan.get('filters'), ensure_ascii=False)[:300]}")
        elif name == "bound":
            # A rolling limit: [field, allowed ISO days], as a literal, a period day or a day offset from today.
            field, days = wanted
            found = [d for leaf in leaves(plan.get("filters")) if leaf.get("field") == key(field) for d in bound_days(leaf)]
            if not any(day in days for day in found):
                problems.append(f"bound {found} {json.dumps(plan.get('filters'), ensure_ascii=False)[:300]}")
        elif name == "absent":
            problems += [f"{field} should be empty: {plan.get(field)!r}" for field in wanted if plan.get(field)]
        elif name == "includes":
            # A condition that must appear anywhere, whatever else the planner added (a template, a date).
            planned = leaves(plan.get("filters"))
            problems += [f"missing {json.dumps(leaf, ensure_ascii=False)}" for leaf in wanted if canonical_filter(leaf) not in planned]
        elif name == "leaves":
            # Exactly these conditions, however the planner nests them: nothing missing, nothing extra.
            key_of = lambda leaf: json.dumps(leaf, ensure_ascii=False, sort_keys=True)
            planned = sorted(map(key_of, leaves(plan.get("filters"))))
            expected = sorted(key_of(canonical_filter(leaf)) for leaf in wanted)
            if planned != expected:
                problems.append(f"filters {json.dumps(plan.get('filters'), ensure_ascii=False)[:400]}")
        elif name == "absent_value":
            # A negated value: no condition may select it (not_equals is the planner's own reading).
            planned = [leaf for leaf in leaves(plan.get("filters"))
                       if leaf.get("operator") in ("equals", "contains", "starts_with") and key(wanted) in str(leaf.get("value", ""))]
            problems += [f"unexpected {json.dumps(leaf, ensure_ascii=False)}" for leaf in planned]
        elif name == "filters":
            if canonical_filter(plan.get("filters")) != canonical_filter(wanted):
                problems.append(f"filters {json.dumps(plan.get('filters'), ensure_ascii=False)}")
        elif name == "template":
            # The backend runs plan.template and a "template equals" filter the same way.
            condition = canonical_filter(plan.get("filters"))
            as_filter = (condition or {}).get("field") == "template" and condition.get("operator") == "equals" and condition.get("value") == key(wanted)
            # With "includes", the template may stand beside the other conditions: «template = X and archived».
            if "includes" in expect and (condition or {}).get("logic") == "and":
                as_filter = as_filter or {"field": "template", "operator": "equals", "value": key(wanted)} in condition["conditions"]
            if key(plan.get(name)) != key(wanted) and not as_filter:
                problems.append(f"template {plan.get(name)!r} filters {json.dumps(plan.get('filters'), ensure_ascii=False)[:160]}")
        elif name == "folderName":
            if key(plan.get(name)) != key(wanted):
                problems.append(f"{name} {plan.get(name)!r}")
        elif plan.get(name) != wanted:
            problems.append(f"{name} {plan.get(name)!r}")
    return problems


def cache_model_replies(folder, offline=False):
    """Keep each raw model reply by its exact input: after a change to the grounding code the same questions are
    replanned in seconds. A changed prompt, catalog or model has another key and is asked again."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    ask = server.invoke_structured

    def cached(model, messages, schema, **options):
        text = json.dumps([getattr(model, "model", ""), [str(message.content) for message in messages],
                           schema.model_json_schema()], ensure_ascii=False, sort_keys=True)
        path = folder / (hashlib.sha256(text.encode("utf-8")).hexdigest()[:32] + ".json")
        if path.exists():
            return path.read_text(encoding="utf-8")
        if offline:
            raise RuntimeError("needs the model")
        reply = ask(model, messages, schema, **options)
        path.write_text(reply, encoding="utf-8")
        return reply
    server.invoke_structured = cached


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", default=str(Path(__file__).with_name("real_questions.json")))
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--output", default="real-questions-result.json")
    parser.add_argument("--model", default=DEFAULT_CHAT_MODEL)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--only", nargs="*", help="Case ids to run")
    parser.add_argument("--cache", help="Folder of raw model replies, reused when the input is identical")
    parser.add_argument("--offline", action="store_true", help="With --cache: never ask the model")
    parser.add_argument("--quiet", action="store_true", help="Leave out the planner's stage lines")
    args = parser.parse_args()
    if args.cache:
        cache_model_replies(args.cache, args.offline)
    error = None if args.offline else check_ollama("http://127.0.0.1:11434", args.model)
    if error:
        parser.exit(2, error + ": the model evaluation did not run.\n")
    suite = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    catalog = json.loads(Path(args.catalog).read_text(encoding="utf-8"))
    # Same model settings and planning options as the installed service.
    model = ChatOllama(model=args.model, temperature=0, num_ctx=16384, num_predict=4096, keep_alive="30m",
                       client_kwargs={"timeout": args.timeout, "trust_env": False})
    global TODAY, STRICT
    TODAY, STRICT = date.fromisoformat(suite["today"]), suite.get("strict", False)
    results = []
    cases = [case for case in suite["cases"] if not args.only or case["id"] in args.only]
    for case in cases:
        started = time.monotonic()
        item = {"id": case["id"], "question": case["question"], "expect": case["expect"],
                "review": case.get("review", False), "note": case.get("note")}
        try:
            payload = {"question": case["question"], "catalog": catalog, "today": suite["today"],
                       "timezone": "Asia/Riyadh", "history": case.get("history", [])}
            with contextlib.redirect_stdout(io.StringIO()) if args.quiet else contextlib.nullcontext():
                response = plan_reports(model, payload, budget_seconds=args.timeout, max_tokens=1536,
                                        review_intent=True, interpret_intent=False, code_first=CODE_FIRST)
            plans = response["reports"]
            context = case["question"] + " " + " ".join(turn.get("text", "") for turn in case.get("history", []))
            # "each": one report per listed expectation («قارن بين نوفمبر وديسمبر»).
            options = case["expect"].get("anyOf", [case["expect"]])
            each = next((option["each"] for option in options if "each" in option), None)
            single = {"anyOf": [option for option in options if "each" not in option] or [{"operation": "one report per part"}]} if each else case["expect"]
            problems = [mismatches(plan, single) + invented_ids(plan, context) for plan in plans]
            if each and (not STRICT or len(plans) == len(each)) and all(any(not mismatches(plan, part) for plan in plans) for part in each):
                problems = [[]]
            if STRICT:
                # The user sees every report: an invented one beside the right one is a wrong answer (2026-12-30).
                problems = [sorted(problems, key=len)[-1]]
                if (any(plan.get("countOnly") for plan in plans) and "countOnly" not in json.dumps(case["expect"]) and
                        not _COUNTS.search(normalize_arabic(context))):
                    problems[0].append("a count instead of the list")
            item.update(plans=plans, clarification=response.get("clarification"),
                        passed=any(not found for found in problems), problems=min(problems, key=len) if problems else ["no plan"])
        except Exception as failure:
            item.update(passed=False, problems=[type(failure).__name__ + ": " + str(failure)[:300]])
        item["seconds"] = round(time.monotonic() - started, 1)
        results.append(item)
        Path(args.output).write_text(json.dumps({"model": args.model, "today": suite["today"],
            "passed": sum(r["passed"] for r in results), "total": len(results), "cases": results},
            ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{len(results)}/{len(cases)} {'PASS' if item['passed'] else 'FAIL'} {item['seconds']:>5}s "
              f"{case['id']}: {case['question']}" + ("" if item["passed"] else "\n      " + "; ".join(item["problems"])), flush=True)
    passed = sum(r["passed"] for r in results)
    seconds = sorted(r["seconds"] for r in results)
    print(f"\n{passed}/{len(results)} passed" + (f"; median {seconds[len(seconds) // 2]}s, slowest {seconds[-1]}s" if seconds else ""))
    raise SystemExit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
