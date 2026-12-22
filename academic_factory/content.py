"""Check explicit, source-backed claims without executing anything from a job."""
import difflib
import hashlib
import json
import re
import unicodedata

from .__main__ import local, read
from .state import atomic


def norm(text):
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    return " ".join(text.split())


def contains(text, phrase):
    phrase = norm(phrase).casefold()
    # A number inside another number is not evidence of the requested value.
    left = r"(?<!\w)" if phrase[0].isalnum() else ""
    right = r"(?!\w)" if phrase[-1].isalnum() else ""
    if phrase[0].isdigit():
        left += r"(?<!\d[.,])"
    if phrase[-1].isdigit():
        right += r"(?![.,]\d)"
    return bool(re.search(left + re.escape(phrase) + right, text.casefold()))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def strings(values):
    return (isinstance(values, list) and bool(values)
            and all(isinstance(v, str) and norm(v) for v in values))


def rules(contract):
    items = {r["id"]: r for r in contract["requirements"]}
    checks = contract.get("content_checks")
    if not isinstance(checks, dict) or not checks or checks.keys() - items.keys():
        raise ValueError("content_checks должен содержать правила для известных ID требований")
    for key, points in checks.items():
        if not isinstance(points, list) or not points:
            raise ValueError(f"{key}: нужен непустой список проверок")
        seen = set()
        for point in points:
            if (not isinstance(point, dict)
                    or point.keys() - {"section", "point", "all", "source", "forbid"}
                    or not strings([point.get("section"), point.get("point")])
                    or not isinstance(point.get("all"), list) or not point["all"]
                    or any(not strings(group if isinstance(group, list) else [group])
                           for group in point["all"])
                    or any(k in point and not strings(point[k]) for k in ("source", "forbid"))
                    or point["point"] in seen):
                raise ValueError(f"{key}: проверьте section, уникальный point, all, source и forbid")
            seen.add(point["point"])
    return checks


def policy(contract):
    checks = rules(contract)
    return dict(requirements=contract["requirements"], content_checks=checks,
                independent_required=contract.get("independent_required", False),
                pdf_checks=contract.get("pdf_checks"), archive=contract.get("archive", {}))


def active(job, card, contract):
    if type(card.get("content_gate", False)) is not bool:
        raise ValueError("content_gate должен быть логическим значением")
    return ("content_checks" in contract or card.get("content_gate", False)
            or local(job, "content-lock.json").exists())


def lock(job, contract, reason=None):
    path = local(job, "content-lock.json")
    current = policy(contract)
    previous = read(path) if path.exists() else None
    if path.exists() and not isinstance(previous, dict):
        raise ValueError("Повреждена фиксация требований content-lock.json")
    if previous is not None and previous["policy"] == current:
        return
    if previous is not None and not (isinstance(reason, str) and len(reason.strip()) >= 8):
        raise ValueError("Изменены закреплённые требования. Восстановите матрицу или "
                         "выполните revise-checks с причиной согласованного изменения")
    history = [] if previous is None else previous["history"] + [
        dict(policy=previous["policy"], reason=reason)]
    atomic(path, dict(policy=current, history=history))


def compare(before, after):
    changes = {}
    old_order = [s for s in before if s in after]
    new_order = [s for s in after if s in before]
    for section in dict.fromkeys([*before, *after]):
        old, new = before.get(section, []), after.get(section, [])
        if old != new or section not in before or section not in after:
            changes[section] = list(difflib.unified_diff(
                [json.dumps(b, ensure_ascii=False, sort_keys=True) for b in old],
                [json.dumps(b, ensure_ascii=False, sort_keys=True) for b in new],
                fromfile="before", tofile="after", n=0, lineterm=""))
    for i, section in enumerate(new_order):
        if section != old_order[i]:
            changes.setdefault(section, []).append(
                f"Позиция среди общих разделов {old_order.index(section)+1} → {i+1}")
    return changes


def evaluate(job, contract, draft):
    checks = rules(contract)
    sections = {s["heading"].strip(): s["blocks"] for s in draft["sections"]}
    if len(sections) != len(draft["sections"]):
        raise ValueError("Повтор заголовка в draft.json")
    items = {r["id"]: r for r in contract["requirements"]}
    results, errors = [], []
    for key, points in checks.items():
        item = items[key]
        code = None
        for point in points:
            section = point["section"]
            texts = [(i, norm(b["text"])) for i, b in enumerate(sections.get(section, []), 1)
                     if b["type"] in {"paragraph", "equation"}]
            evidence = dict(id=key, point=point["point"], section=section,
                            file=item["file"], locator=item["locator"], lines=[])
            problems = []
            for snippet in point.get("source", []):
                if code is None:
                    code = local(job / "input", item["file"]).read_text(encoding="utf-8-sig").splitlines()
                # Keep code case-sensitive. A literal ending in 25 must not match 250.
                pattern = re.escape(snippet)
                if snippet[0].isalnum():
                    pattern = r"(?<!\w)" + pattern
                if snippet[-1].isalnum():
                    pattern += r"(?!\w)"
                if snippet[-1].isdigit():
                    pattern += r"(?!\.\d)"
                anchor = re.compile(pattern)
                matches = [i for i, line in enumerate(code, 1) if anchor.search(line)]
                if not matches:
                    problems.append("Нет в исходнике " + item["file"] + ": " + snippet)
                evidence["lines"].append(matches)
            groups = [g if isinstance(g, list) else [g] for g in point["all"]]
            if not texts:
                problems.append("Отсутствует раздел или его текст")
            else:
                missing, idx, text = min(
                    (([" / ".join(g) for g in groups if not any(contains(t, v) for v in g)], i, t)
                     for i, t in texts), key=lambda x: len(x[0]))
                if missing:
                    problems.append("В одном абзаце не хватает: " + ", ".join(missing))
                else:
                    evidence.update(block=idx, quote=text)
                for phrase in point.get("forbid", []):
                    if any(contains(t, phrase) for _, t in texts):
                        problems.append("Противоречие: " + phrase)
            evidence["errors"] = problems
            results.append(evidence)
            errors.extend(f"{key} · {section} · {point['point']} — {msg}" for msg in problems)
    return dict(policy_hash=digest(policy(contract)), facts=results, errors=errors)


def inspect(job, contract, draft, run=None):
    lock(job, contract)
    result = evaluate(job, contract, draft)
    sections = {s["heading"].strip(): s["blocks"] for s in draft["sections"]}
    path = local(job, "content-baseline.json")
    base = read(path) if path.exists() else None
    if base:
        changes = compare(base["sections"], sections)
        result["previous"] = base["build"]
        result["changed_sections"] = list(changes)
        if run:
            atomic(run / "changes.json", changes)
        else:
            result["changes"] = changes
    if run:
        atomic(run / "content.json", dict(result, sections=sections))
    return result


def remember(job, run):
    snapshot = read(run / "content.json")
    atomic(local(job, "content-baseline.json"),
           dict(build=run.name, sections=snapshot["sections"]))


def check_pdf(path, result):
    from pypdf import PdfReader

    pages = [norm(p.extract_text() or "") for p in PdfReader(path).pages]
    # Printed page numbers may interrupt paragraphs spanning page boundaries.
    compact = "".join(re.sub(r"^\d+\s+|\s+\d+$", "", p).replace(" ", "") for p in pages)
    full = "".join(p.replace(" ", "") for p in pages)
    for fact in result["facts"]:
        quote = fact["quote"].replace(" ", "")
        if quote not in full and quote not in compact:
            raise ValueError(f"{fact['id']} · {fact['point']} — подтверждающий абзац не найден в PDF")


def verify(job, run, contract, report):
    locked = read(local(job, "content-lock.json"))
    if locked["policy"] != policy(contract):
        raise ValueError("Требования отличаются от закреплённых")
    result = evaluate(job, contract, read(local(job, "draft.json")))
    if result["errors"] or any(report.get("content", {}).get(k) != v for k, v in result.items()):
        raise ValueError("Не подтверждены факты текущей сборки. Пересоберите документ")
    check_pdf(local(run, "report.pdf"), result)
