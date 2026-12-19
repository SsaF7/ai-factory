"""Deterministic checks for explicitly configured, text-searchable PDFs."""

import re
import unicodedata


def _normalize(text):
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    return "\n".join(" ".join(line.split()) for line in text.splitlines())


def _heading_span(text, heading):
    if not isinstance(heading, str) or not heading.strip():
        raise ValueError("Пустой заголовок в pdf_checks")
    words = _normalize(heading).split()
    pattern = r"(?im)^" + r"\s+".join(re.escape(word) for word in words) + r"$"
    matches = list(re.finditer(pattern, text))
    if len(matches) != 1:
        raise ValueError(f"Заголовок «{heading}»: найдено совпадений {len(matches)}, ожидается одно")
    return matches[0].span()


def _citation_numbers(text):
    numbers = set()
    pattern = r"\[(\d+(?:\s*[,;–—-]\s*\d+)*)\]"
    for match in re.finditer(pattern, text):
        for part in re.split(r"\s*[,;]\s*", match.group(1)):
            bounds = re.split(r"\s*[–—-]\s*", part)
            if len(bounds) == 1:
                numbers.add(int(bounds[0]))
            elif len(bounds) == 2:
                first, last = map(int, bounds)
                if last < first or last - first > 1000:
                    raise ValueError("Некорректный диапазон ссылок: " + part)
                numbers.update(range(first, last + 1))
            else:
                raise ValueError("Некорректная ссылка: " + part)
    return numbers


def check_pdf_text(pages, spec):
    """Validate only declared conventions; pages is a sequence of extracted strings."""
    start = spec.get("start_page", 1)
    if type(start) is not int or not 1 <= start <= len(pages):
        raise ValueError("Некорректная начальная страница pdf_checks")
    text = _normalize("\n".join(pages[start - 1:]))
    if not text.strip():
        raise ValueError("PDF не содержит извлекаемого текста для проверки")
    headings = spec.get("ordered_headings", [])
    if not isinstance(headings, list) or any(not isinstance(h, str) for h in headings):
        raise ValueError("ordered_headings должен быть списком заголовков")
    previous = -1
    for heading in headings:
        begin, end = _heading_span(text, heading)
        if begin < previous:
            raise ValueError("Нарушен порядок заголовков: " + heading)
        previous = end

    bibliography = spec.get("bibliography")
    if bibliography is not None:
        bib_start, bib_body = _heading_span(text, bibliography["heading"])
        body_start = 0
        if bibliography.get("body_start_heading"):
            _, body_start = _heading_span(text, bibliography["body_start_heading"])
        if body_start > bib_start:
            raise ValueError("Начало текста расположено после библиографии")
        bib_end = len(text)
        if bibliography.get("end_heading"):
            bib_end, _ = _heading_span(text, bibliography["end_heading"])
        if bib_end < bib_body:
            raise ValueError("Конец библиографии расположен до её начала")
        entries = [int(n) for n in re.findall(r"(?m)^(\d+)[.)]\s+", text[bib_body:bib_end])]
        if not entries or entries != list(range(1, len(entries) + 1)):
            raise ValueError("Не удалось подтвердить последовательную нумерацию библиографии")
        cited = _citation_numbers(text[body_start:bib_start])
        unknown = cited - set(entries)
        if unknown:
            raise ValueError(f"Ссылки без записи в библиографии: {sorted(unknown)}")
        if bibliography.get("require_all_cited", True):
            missing = set(entries) - cited
            if missing:
                raise ValueError(f"Источники без ссылок в тексте: {sorted(missing)}")


def check_pdf_file(path, spec):
    from pypdf import PdfReader

    reader = PdfReader(path)
    check_pdf_text([page.extract_text() or "" for page in reader.pages], spec)
