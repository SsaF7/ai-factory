"""Deterministic checks for explicitly configured, text-searchable PDFs."""

import re
import unicodedata


def example():
    """Executable example for harnesses without access to the full manual."""
    return {
        "pages": ["Оглавление\nВведение ..... 2", "Введение\nТекст [1].\nРисунок 1 — Схема",
                  "Источники\n1. Учебный пример"],
        "pdf_checks": {"start_page": 2, "toc": {"Введение": 2},
                       "ordered_headings": ["Введение", "Источники"],
                       "captions": {"Рисунок": 1},
                       "bibliography": {"heading": "Источники", "body_start_heading": "Введение",
                                        "require_all_cited": True}},
    }


def _normalize(text):
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    return "\n".join(" ".join(line.split()) for line in text.splitlines())


def _heading_span(text, heading):
    if not isinstance(heading, str) or not heading.strip():
        raise ValueError("Пустой заголовок в pdf_checks")
    words = _normalize(heading).split()
    if not words:
        raise ValueError("Пустой заголовок в pdf_checks")
    pattern = r"(?im)^" + r"\s+".join(re.escape(word) for word in words) + r"$"
    matches = list(re.finditer(pattern, text))
    if len(matches) != 1:
        raise ValueError(f"Заголовок «{heading}»: найдено совпадений {len(matches)}, ожидается одно")
    return matches[0].span()


def _citation_numbers(text):
    numbers = set()
    pattern = r"\[\s*(\d+(?:\s*[,;–—-]\s*\d+)*)\s*\]"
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



def _schema(spec):
    keys = {"ordered_headings", "bibliography", "captions", "toc"}
    if (not isinstance(spec, dict) or not keys.intersection(spec)
            or set(spec) - keys - {"start_page"}):
        raise ValueError("Неизвестные или пустые правила pdf_checks")
    if "ordered_headings" in spec:
        items = spec["ordered_headings"]
        if not isinstance(items, list) or not items:
            raise ValueError("ordered_headings должен быть непустым списком")
    if "bibliography" in spec:
        bib = spec["bibliography"]
        allowed = {"heading", "body_start_heading", "end_heading", "require_all_cited"}
        if (not isinstance(bib, dict) or "heading" not in bib or set(bib) - allowed
                or type(bib.get("require_all_cited", True)) is not bool
                or any(not isinstance(bib[k], str) or not bib[k].strip()
                       for k in set(bib) - {"require_all_cited"})):
            raise ValueError("Не указаны или некорректны правила bibliography")
    for key in ("toc", "captions"):
        if key in spec:
            entries = spec[key]
            if (not isinstance(entries, dict) or not entries or any(
                    not isinstance(k, str) or not _normalize(k).strip()
                    or type(v) is not int or v < (1 if key == "toc" else 0)
                    for k, v in entries.items())):
                raise ValueError(f"Некорректные правила {key}")


def _check_toc(pages, entries):
    for title, number in entries.items():
        if number > len(pages):
            raise ValueError(f"Страница {number} вне PDF")
        _heading_span(_normalize(pages[number - 1]), title)
        before = _normalize("\n".join(pages[:number - 1]))
        words = r"\s+".join(map(re.escape, _normalize(title).split()))
        found = re.findall(r"(?im)^" + words + r"[\s.]+(\d+)$", before)
        if found != [str(number)]:
            raise ValueError(f"Оглавление для «{title}»: {found}, ожидается {number}")


def _check_captions(text, entries):
    for label, count in entries.items():
        # Match numbered caption lines with a title separator, not prose references.
        pattern = r"(?im)^" + re.escape(_normalize(label)) + r" +(\d+) *(?:[–—:.-]|$)"
        numbers = re.findall(pattern, text)
        if len(numbers) != count or any(n != str(i) for i, n in enumerate(numbers, 1)):
            raise ValueError(f"Подписи «{label}»: {numbers}, ожидается {count} по порядку")


def check_pdf_text(pages, spec):
    """Validate only declared conventions; pages is a sequence of extracted strings."""
    _schema(spec)
    _check_toc(pages, spec.get("toc", {}))
    start = spec.get("start_page", 1)
    if type(start) is not int or not 1 <= start <= len(pages):
        raise ValueError("Некорректная начальная страница pdf_checks")
    text = _normalize("\n".join(pages[start - 1:]))
    if not text.strip():
        raise ValueError("PDF не содержит извлекаемого текста для проверки")
    _check_captions(text, spec.get("captions", {}))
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


def _rendered(path, scale):
    import pypdfium2 as pdfium

    try:
        with pdfium.PdfDocument(str(path)) as doc:
            for page in doc:
                try:
                    size = page.get_size()
                    if max(size) * scale > 8192:
                        raise ValueError("Слишком большая страница для визуальной сверки")
                    bitmap = page.render(scale=scale, rev_byteorder=True)
                    try:
                        yield size, bitmap.width, bitmap.height, bytes(bitmap.buffer)
                    finally:
                        bitmap.close()
                finally:
                    page.close()
    except pdfium.PdfiumError as exc:
        raise ValueError(f"Ошибка отрисовки PDF: {exc}") from exc


def _digest(size, width, height, pixels):
    import hashlib

    result = hashlib.sha256(str((size, width, height)).encode())
    result.update(pixels)
    return result.hexdigest()


def page_hashes(path):
    """Physical page sizes and RGB renderings at 144 dpi in document order."""
    return [_digest(*item) for item in _rendered(path, 2)]


def inspect_pdf(path, *, reference=None, front_count=0):
    """Heuristic alerts only. A photograph or a frame may touch a page edge."""
    from contextlib import closing
    from itertools import islice

    if front_count and reference is None:
        raise ValueError("Не указан PDF для сверки бланков")
    expected = []
    if reference is not None:
        with closing(_rendered(reference, 1)) as pages:
            expected = [_digest(*p) for p in islice(pages, front_count)]
        if len(expected) != front_count:
            raise ValueError("В эталоне недостаточно бланков")
    alerts = []
    total = 0
    for total, item in enumerate(_rendered(path, 1), 1):
        size, width, height, rgb = item
        if total <= front_count and _digest(*item) != expected[total - 1]:
            alerts.append(f"Стр. {total}: бланк отличается от эталона, проверьте заполненные поля")
        if rgb.count(b"\xff") > len(rgb) * 0.997:
            alerts.append(f"Стр. {total}: почти пустая страница")
        stride = width * 3
        edges = rgb[:stride] + rgb[-stride:] + b"".join(
            rgb[channel::stride] + rgb[stride - 3 + channel::stride] for channel in range(3)
        )
        if min(edges) < 180:
            alerts.append(f"Стр. {total}: проверьте обрезку у края страницы")
    if total < front_count or total == 0:
        raise ValueError("Недостаточно страниц в отчёте")
    return alerts


def check_pdf_file(path, spec, *, reference=None, front_count=0):
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(path)
        check_pdf_text([page.extract_text() or "" for page in reader.pages], spec)
    except PdfReadError as exc:
        raise ValueError(f"Ошибка чтения PDF: {exc}") from exc
    return inspect_pdf(path, reference=reference, front_count=front_count)
