import argparse
import hashlib
import json
import math
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from tempfile import mkdtemp
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED
from xml.etree import ElementTree

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt

from .pdf_checks import check_pdf_file, inspect_pdf, page_hashes


ROOT = Path(__file__).resolve().parent.parent
MEMORY_DB = ROOT / "private" / "factory.db"
TOKEN = re.compile(r"\{\{([a-z][a-z0-9_]*)\}\}")
STYLES = {
    "heading": "Factory Heading",
    "paragraph": "Factory Body",
    "caption": "Factory Caption",
    "cell": "Factory Cell",
    "figure": "Factory Figure",
    "equation": "Factory Equation",
}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def local(base, relative):
    path = (base / relative).resolve()
    if not path.is_relative_to(base.resolve()):
        raise ValueError(f"Путь вне ожидаемой папки: {relative}")
    return path


def profile_paths(relative):
    private_prefix = "private/"
    storage = ROOT
    if relative.startswith(private_prefix):
        relative = relative.removeprefix(private_prefix)
        storage = ROOT / "private"
    path = local(storage / "profiles", relative)
    profile = read(path)
    template = local(storage / "templates", profile["template"])
    return path, profile, template


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fingerprints(path, template):
    return {
        "profile_sha256": file_hash(path),
        "template_sha256": file_hash(template),
    }


def build_inputs(job_dir, path, template):
    hashes = fingerprints(path, template)
    for name in ("job.json", "draft.json"):
        hashes[name] = file_hash(local(job_dir, name))
    if read(local(job_dir, "job.json")).get("quality_gate"):
        hashes["requirements-check.json"] = file_hash(local(job_dir, "requirements-check.json"))
    for folder in ("input", "assets"):
        directory = local(job_dir, folder)
        for file in sorted(directory.rglob("*")):
            if file.is_file():
                relative = file.relative_to(job_dir).as_posix()
                hashes[relative] = file_hash(local(directory, file.relative_to(directory)))
    return hashes


def require_gate(job, job_dir, legacy):
    if job.get("quality_gate") is True:
        return
    if (legacy and "quality_gate" not in job and "schema_version" not in job
            and "content_gate" not in job and not (job_dir / "content-lock.json").exists()
            and not (job_dir / "requirements-check.json").exists()):
        return
    raise ValueError("Нужен quality_gate: true. Для старых карточек без матрицы есть --legacy")


def meaningful(value):
    return (isinstance(value, str) and sum(c.isalnum() for c in value) >= 2
            and value.strip().casefold() not in {"todo", "pass", "ok", "нет", "n/a", "тест", "да"})


def check_requirements(job_dir):
    from .memory import CATALOG
    contract = read(local(job_dir, "requirements-check.json"))
    requirements = contract["requirements"]
    ids = set()
    if not requirements:
        raise ValueError("Матрица требований не может быть пустой")
    for item in requirements:
        if "lesson" in item and item["lesson"] not in CATALOG:
            raise ValueError("Неизвестный код lesson")
        if not all(isinstance(item.get(key), str) and item[key].strip()
                   for key in ("id", "file", "locator", "requirement")):
            raise ValueError("Укажите идентификатор, источник, место и требование")
        if item["id"] in ids:
            raise ValueError("Повтор идентификатора требования: " + item["id"])
        ids.add(item["id"])
        if not local(job_dir / "input", item["file"]).is_file():
            raise ValueError("Не найден источник требования: " + item["file"])
    archive = contract.get("archive", {})
    if len({name.casefold() for name in archive}) != len(archive):
        raise ValueError("Повтор имени в архиве")
    for name, source in archive.items():
        if not name or "/" in name or "\\" in name or name in {".", ".."}:
            raise ValueError("Некорректное имя файла в архиве: " + name)
        if source not in {"report.docx", "report.pdf"}:
            if (not source.startswith("assets/") or Path(source).as_posix() != source
                    or not local(job_dir / "assets", source[7:]).is_file()):
                raise ValueError("Не найден файл для архива: " + source)
        if Path(name).suffix.lower() != Path(source).suffix.lower():
            raise ValueError("Нельзя менять формат файла переименованием: " + name)
        if Path(name).suffix.lower() == ".svg":
            try:
                svg = ElementTree.parse(local(job_dir, source)).getroot()
            except ElementTree.ParseError as error:
                raise ValueError("Некорректный SVG: " + source) from error
            if svg.tag != "{http://www.w3.org/2000/svg}svg":
                raise ValueError("Файл не является SVG: " + source)
    return contract


def check_quality_review(run, job_dir, report):
    from pypdf import PdfReader

    contract = check_requirements(job_dir)
    review = read(local(run, "quality-review.json"))
    if review.get("output_hashes") != report["output_hashes"] or review.get("build") != run.name:
        raise ValueError("Заключение проверки относится к другой сборке")
    findings = review["requirements"]
    if set(findings) != {item["id"] for item in contract["requirements"]}:
        raise ValueError("Заключение должно охватывать все требования")
    for key, finding in findings.items():
        if finding.get("status") != "pass" or not all(
                meaningful(finding.get(field)) for field in ("location", "method", "evidence")):
            raise ValueError("Не закрыто требование: " + key)
    pages = len(PdfReader(run / "report.pdf").pages)
    visual = review.get("visual_pages")
    if visual != list(range(1, pages + 1)) or any(type(n) is not int for n in visual):
        raise ValueError("В заключении должны быть указаны все проверенные страницы PDF")
    if review.get("archive") != contract.get("archive", {}):
        raise ValueError("Состав архива не соответствует согласованным требованиям")
    if not meaningful(review.get("reviewer")) or review.get("blocking_issues") != []:
        raise ValueError("Нужно завершённое заключение проверяющего без блокирующих замечаний")
    if type(review.get("independent")) is not bool or (
            (contract.get("independent_required") or "content" in report) and not review["independent"]):
        raise ValueError("Укажите фактический статус независимой проверки и выполните требования матрицы")
    if report.get("warnings") and not meaningful(review.get("visual_evidence")):
        raise ValueError("Зафиксируйте разбор предупреждений PDF в visual_evidence")
    from .issues import check
    check(job_dir, run, review, contract)
    if "carry" in review:
        carry = review["carry"]
        prior = local(run.parent, carry["build"])
        if prior == run or prior.parent != run.parent or not prior.name.startswith("build-"):
            raise ValueError("Нужна другая сборка")
        receipt = read(local(prior, "delivered.json"))
        old = page_hashes(local(prior, "report.pdf"))
        if receipt["page_hashes"] != old or receipt["review"] != file_hash(local(prior, "quality-review.json")):
            raise ValueError("Изменена проверенная сборка")
        for n in carry["pages"]:
            if (type(n) is not int or not 1 <= n <= min(pages, len(old))
                    or old[n-1] != report["page_hashes"][n-1]):
                raise ValueError("Изменена страница переноса")
    return contract


def check_profile(profile):
    margins = profile["margins_mm"]
    if set(margins) != {"top", "bottom", "left", "right"}:
        raise ValueError("Профиль должен задавать все четыре поля")
    if any(type(value) not in (int, float) or not math.isfinite(value) or value < 0
           for value in margins.values()):
        raise ValueError("Поля страницы должны быть неотрицательными числами")
    if margins["left"] + margins["right"] >= 210 or margins["top"] + margins["bottom"] >= 297:
        raise ValueError("Поля не оставляют места для содержимого страницы A4")
    for role in STYLES:
        settings = profile["styles"][role]
        if settings["alignment"] not in {"left", "right", "center", "justify"}:
            raise ValueError(f"Некорректное выравнивание стиля {role}")
        if not settings["font"] or settings["size_pt"] <= 0 or settings["line_spacing"] <= 0:
            raise ValueError(f"Некорректные параметры стиля {role}")
        if type(settings["bold"]) is not bool:
            raise ValueError(f"Укажите bold как true или false для {role}")
    if not profile["sources"] or any(not all(source.get(key) for key in ("file", "locator", "rules"))
                                     for source in profile["sources"]):
        raise ValueError("Укажите источники правил профиля")
    if not profile["required_sections"] or (not profile["title_fields"] and not profile.get("facsimile_front_matter")):
        raise ValueError("Укажите поля титульника и обязательные разделы")


def populate_title(document, profile, values):
    if len(document.sections) != 1 or (document.tables and not profile.get("front_matter_tables", False)):
        raise ValueError("Шаблон должен содержать один раздел и титульник из абзацев")
    missing = [key for key in profile["title_fields"] if not values.get(key, "").strip()]
    if missing:
        raise ValueError("Заполните поля титульника: " + ", ".join(missing))
    used = set()
    paragraphs = document.paragraphs
    table_paragraphs = [paragraph for table in document.tables for row in table.rows
                        for cell in row.cells for paragraph in cell.paragraphs]
    for paragraph in [*paragraphs, *table_paragraphs]:
        for run in paragraph.runs:
            def replace(match):
                key = match.group(1)
                if key not in values or not values[key].strip():
                    raise ValueError(f"Заполните поле титульника: {key}")
                used.add(key)
                return values[key]

            if TOKEN.search(run.text):
                run.text = TOKEN.sub(replace, run.text)
        if "{{" in paragraph.text or "}}" in paragraph.text:
            raise ValueError(f"Плейсхолдер титульника должен быть в одном фрагменте Word: {paragraph.text}")
    absent = set(profile["title_fields"]) - used
    if absent:
        raise ValueError("В шаблоне отсутствуют поля: " + ", ".join(sorted(absent)))
    return [paragraph.text for paragraph in paragraphs]


def style_values(style):
    fmt = style.paragraph_format
    return {
        "font": style.font.name,
        "size_pt": style.font.size.pt if style.font.size is not None else None,
        "bold": style.font.bold,
        "alignment": fmt.alignment.name.lower() if fmt.alignment is not None else None,
        "line_spacing": fmt.line_spacing,
        "first_line_mm": fmt.first_line_indent.mm if fmt.first_line_indent is not None else None,
        "before_pt": fmt.space_before.pt if fmt.space_before is not None else None,
        "after_pt": fmt.space_after.pt if fmt.space_after is not None else None,
    }


def configure(document, profile):
    section = document.sections[0]
    section.page_width = Mm(210)
    section.page_height = Mm(297)
    for side, value in profile["margins_mm"].items():
        setattr(section, f"{side}_margin", Mm(value))
    for role, name in STYLES.items():
        style = document.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
        settings = profile["styles"][role]
        style.font.name = settings["font"]
        style.font.size = Pt(settings["size_pt"])
        style.font.bold = settings["bold"]
        fmt = style.paragraph_format
        fmt.alignment = getattr(WD_ALIGN_PARAGRAPH, settings["alignment"].upper())
        fmt.line_spacing = float(settings["line_spacing"])
        fmt.first_line_indent = Mm(settings["first_line_mm"])
        fmt.space_before = Pt(settings["before_pt"])
        fmt.space_after = Pt(settings["after_pt"])
        fmt.keep_with_next = role in {"heading", "figure"}


def check_inputs(job_dir, job, draft, profile):
    variant = job["variant"]
    draft_variant = draft["variant"]
    if variant is not None and (type(variant) is not int or variant <= 0):
        raise ValueError("Укажите положительный номер варианта или null, если вариантов нет")
    if type(draft_variant) is not type(variant) or draft_variant != variant:
        raise ValueError("Вариант черновика отличается от карточки работы")
    if variant is None and "variant" in profile["title_fields"]:
        raise ValueError("Профиль требует вариант, а для этой работы вариант не предусмотрен")
    if "variant" in job["title"] and str(job["title"]["variant"]) != str(variant):
        raise ValueError("Вариант на титульнике отличается от карточки работы")
    if not job["assignment"]["excerpt"].strip():
        raise ValueError("Сохраните фрагмент условия или согласованного задания")
    values = job["inputs"]
    required = set(job["required_inputs"]) | set(profile.get("required_inputs", []))
    missing = sorted(key for key in required if key not in values or values[key]["value"] in (None, ""))
    if missing:
        raise ValueError("Нужны исходные данные: " + ", ".join(missing))
    for source in [job["assignment"], *(entry["source"] for entry in values.values())]:
        path = local(job_dir / "input", source["file"])
        if not path.is_file() or not source["locator"].strip():
            raise ValueError(f"Нужен файл и место в источнике: {source['file']}")
    headings = [section["heading"].strip() for section in draft["sections"]]
    if "" in headings or len(set(headings)) != len(headings):
        raise ValueError("Заголовки разделов должны быть заполнены и уникальны")
    expected = profile["required_sections"]
    if [heading for heading in headings if heading in expected] != expected:
        raise ValueError("Отсутствует обязательный раздел или нарушен порядок: " + ", ".join(expected))


def add_content(document, job_dir, draft):
    counts = {"table": 0, "figure": 0}
    expected_styles = []
    expected_cells = 0

    def paragraph(text, role):
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"Пустой текст блока {role}")
        expected_styles.append(STYLES[role])
        return document.add_paragraph(text, style=STYLES[role])

    for index, section in enumerate(draft["sections"]):
        if section.get("lead_heading"):
            lead = document.add_paragraph(section["lead_heading"], style="Factory Front Heading")
            lead.paragraph_format.page_break_before = True
            expected_styles.append("Factory Front Heading")
        if section.get("centered_heading", False):
            style = "Factory Contents Heading" if section["heading"] == "Содержание" and "Factory Contents Heading" in document.styles else "Factory Front Heading"
            heading = document.add_paragraph(section["heading"] if style == "Factory Contents Heading" else section["heading"].upper(), style=style)
            expected_styles.append(style)
        else:
            heading = paragraph(section["heading"], "heading")
        if index == 0 or (section.get("page_break_before", False) and not section.get("lead_heading")):
            heading.paragraph_format.page_break_before = True
        if not section["blocks"]:
            raise ValueError(f"Пустой раздел: {section['heading']}")
        for block in section["blocks"]:
            kind = block["type"]
            if kind == "paragraph":
                custom_style = block.get("paragraph_style")
                if custom_style:
                    if custom_style not in {"Factory Listing Caption", "Factory Listing Code", "Factory Abbreviation Line"}:
                        raise ValueError(f"Неизвестный стиль абзаца: {custom_style}")
                    line = document.add_paragraph(block["text"], style=custom_style)
                    expected_styles.append(custom_style)
                else:
                    line = paragraph(block["text"], kind)
                if block.get("page_break_before", False):
                    line.paragraph_format.page_break_before = True
            elif kind == "contents":
                style = "Factory Contents " + str(block["level"])
                document.add_paragraph(f'{block["text"]}\t{block["page"]}', style=style)
                expected_styles.append(style)
            elif kind == "abbreviations":
                table = document.add_table(rows=0, cols=3, style="Normal Table")
                table.autofit = False
                for column, width in zip(table.columns, (30, 10, 125)):
                    column.width = Mm(width)
                for term, definition in block["rows"]:
                    row = table.add_row()
                    row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
                    for column, cell, value in zip(table.columns, row.cells, (term, "—", definition)):
                        cell.width = column.width
                        line = cell.paragraphs[0]
                        line.style = "Factory Abbreviation"
                        line.add_run(value)
            elif kind == "equation":
                if not block["text"].strip():
                    raise ValueError("Пустая формула")
                formula = document.add_paragraph(style=STYLES[kind])
                expected_styles.append(STYLES[kind])
                equation = OxmlElement("m:oMath")
                run = OxmlElement("m:r")
                text = OxmlElement("m:t")
                text.text = block["text"]
                run.append(text)
                equation.append(run)
                formula._p.append(equation)
            elif kind in counts:
                caption = block.get("caption", "").strip()
                if not caption:
                    raise ValueError(f"Нужна подпись для блока {kind} в разделе «{section['heading']}»")
                counts[kind] += 1
                number = counts[kind]
                if kind == "table":
                    rows = block["rows"]
                    if not rows or not rows[0] or any(len(row) != len(rows[0]) for row in rows):
                        raise ValueError("Таблица должна содержать строки одинаковой длины")
                    if "Factory Table Caption" in document.styles:
                        line = document.add_paragraph(f"Таблица {number} — {caption}", style="Factory Table Caption")
                        expected_styles.append("Factory Table Caption")
                    else:
                        line = paragraph(f"Таблица {number} — {caption}", "caption")
                    line.paragraph_format.keep_with_next = True
                    table = document.add_table(rows=0, cols=len(rows[0]), style="Table Grid")
                    for row_index, values in enumerate(rows):
                        row = table.add_row()
                        if block.get("repeat_header", False):
                            properties = row._tr.get_or_add_trPr()
                            properties.append(OxmlElement("w:cantSplit"))
                            if row_index == 0:
                                properties.append(OxmlElement("w:tblHeader"))
                        for cell, value in zip(row.cells, values):
                            line = cell.paragraphs[0]
                            line.style = "Factory Table Header" if row_index == 0 and "Factory Table Header" in document.styles else STYLES["cell"]
                            line.add_run(str(value))
                            expected_cells += 1
                else:
                    figure = document.add_paragraph(style=STYLES[kind])
                    expected_styles.append(STYLES[kind])
                    section_layout = document.sections[0]
                    usable = section_layout.page_width - section_layout.left_margin - section_layout.right_margin
                    figure.add_run().add_picture(str(local(job_dir / "assets", block["file"])), width=min(Mm(140), usable))
                    paragraph(f"Рисунок {number} — {caption}", "caption")
            else:
                raise ValueError(f"Неизвестный тип блока: {kind}")
    return expected_styles, expected_cells


def validate(path, profile, title, expected_styles, expected_cells, front_table_count=0):
    document = Document(path)
    errors = []
    for section in document.sections:
        for side, expected in profile["margins_mm"].items():
            if abs(getattr(section, f"{side}_margin").mm - expected) > 0.03:
                errors.append(f"Поле {side} отличается от профиля")
    for role, name in STYLES.items():
        actual = style_values(document.styles[name]) if name in document.styles else {}
        for key, expected in profile["styles"][role].items():
            value = actual.get(key)
            matches = (value is not None and abs(value - expected) < 0.03
                       if type(expected) in (int, float) and type(value) in (int, float)
                       else value == expected)
            if not matches:
                errors.append(f"Стиль {name}, свойство {key}: {value} вместо {expected}")
    paragraphs = document.paragraphs
    if [paragraph.text for paragraph in paragraphs[:len(title)]] != title:
        errors.append("Содержимое титульника отличается от заполненного шаблона")
    body = paragraphs[len(title):]
    if [paragraph.style.name for paragraph in body] != expected_styles:
        errors.append("Стили блоков, разделы или подписи отличаются от ожидаемых")
    if not body or not body[0].paragraph_format.page_break_before:
        errors.append("Основной текст должен начинаться с новой страницы")
    cells = [paragraph for table in document.tables[front_table_count:] for row in table.rows
             for cell in row.cells for paragraph in cell.paragraphs]
    formatted_cells = [line for line in cells if line.style.name != "Factory Abbreviation"]
    if len(formatted_cells) != expected_cells or any(line.style.name not in {STYLES["cell"], "Factory Table Header"} for line in formatted_cells):
        errors.append("Стили ячеек или состав таблиц отличаются от ожидаемых")
    for index, paragraph in enumerate([*body, *cells], start=1):
        overrides = paragraph._p.xpath("./w:pPr/*[not(self::w:pStyle or self::w:pageBreakBefore or self::w:keepNext)]")
        if overrides or any(run._r.xpath("./w:rPr/*") for run in paragraph.runs):
            errors.append(f"Прямое форматирование в блоке {index} основного текста")
    return errors


def export_pdf(docx, pdf):
    if sys.platform.startswith("linux"):
        from .linux_pdf import export_pdf_linux
        export_pdf_linux(docx, pdf)
        return
    script = Path(__file__).with_name("export_pdf.ps1")
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(script), str(docx), str(pdf)],
        check=True,
        timeout=90,
        capture_output=True,
    )
    with pdf.open("rb") as stream:
        if stream.read(5) != b"%PDF-":
            raise ValueError("Word не вернул корректный PDF")


def add_facsimile_front(document, job_dir, specification):
    section = document.sections[0]
    for index, image_name in enumerate(specification["images"]):
        paragraph = document.add_paragraph()
        if index:
            paragraph.paragraph_format.page_break_before = True
        image = paragraph.add_run().add_picture(
            str(local(job_dir / "assets", image_name)),
            width=section.page_width,
            height=section.page_height,
        )
        inline = image._inline
        anchor = OxmlElement("wp:anchor")
        for key, value in {
            "distT": "0", "distB": "0", "distL": "0", "distR": "0",
            "simplePos": "0", "relativeHeight": "0", "behindDoc": "1",
            "locked": "0", "layoutInCell": "1", "allowOverlap": "1",
        }.items():
            anchor.set(key, value)
        origin = OxmlElement("wp:simplePos")
        origin.set("x", "0")
        origin.set("y", "0")
        anchor.append(origin)
        for axis in ("H", "V"):
            position = OxmlElement("wp:position" + axis)
            position.set("relativeFrom", "page")
            offset = OxmlElement("wp:posOffset")
            offset.text = "0"
            position.append(offset)
            anchor.append(position)
        for name in ("extent", "effectExtent"):
            element = inline.find(qn("wp:" + name))
            if element is not None:
                anchor.append(element)
        anchor.append(OxmlElement("wp:wrapNone"))
        for element in list(inline):
            anchor.append(element)
        inline.getparent().replace(inline, anchor)


def replace_facsimile_pdf(pdf, original, count):
    from pypdf import PdfReader, PdfWriter

    original_pdf = PdfReader(original)
    exported_pdf = PdfReader(pdf)
    if len(original_pdf.pages) != count or len(exported_pdf.pages) <= count:
        raise ValueError("Не совпадает количество страниц факсимильных бланков")
    for old, new in zip(original_pdf.pages, exported_pdf.pages[:count]):
        for side in ("width", "height"):
            if abs(float(getattr(old.mediabox, side)) - float(getattr(new.mediabox, side))) > 1:
                raise ValueError("Не совпадает размер страницы факсимильного бланка")
    result = PdfWriter()
    for page in [*original_pdf.pages, *exported_pdf.pages[count:]]:
        result.add_page(page)
    temp = pdf.with_suffix(".replacement.pdf")
    result.write(temp)
    temp.replace(pdf)


def build(job_dir, legacy=False, *, quiet=False):
    output = local(job_dir, "output")
    output.mkdir(exist_ok=True)
    run = Path(mkdtemp(prefix="build-", dir=output))
    report = {"status": "draft", "errors": [], "checks": []}
    draft_path = run / "draft.docx"
    pdf = run / "report.pdf"
    try:
        job = read(local(job_dir, "job.json"))
        require_gate(job, job_dir, legacy)
        draft = read(local(job_dir, "draft.json"))
        path, profile, template = profile_paths(job["profile"])
        report["profile"] = job["profile"]
        receipt = path.with_suffix(".approved.json")
        if not receipt.exists() or read(receipt) != fingerprints(path, template):
            raise ValueError("Профиль и шаблон требуют подтверждения в этой версии")
        input_hashes = build_inputs(job_dir, path, template)
        if job.get("quality_gate"):
            from .memory import suggest
            from . import content
            contract = check_requirements(job_dir)
            report["hints"] = suggest(MEMORY_DB, contract)
            report["checks"].append("Матрица требований и состав архива")
            if content.active(job_dir, job, contract):
                result = content.inspect(job_dir, contract, draft, run)
                report["content"] = result
                if result["errors"]:
                    raise ValueError("\n".join(result["errors"]))
                report["checks"].append("Обязательные пояснения и опорные фрагменты исходников")
        check_profile(profile)
        check_inputs(job_dir, job, draft, profile)
        report["checks"].append("Карточка, профиль, вариант и ссылки на файлы источников")
        document = Document(template)
        document.core_properties.author = ""
        document.core_properties.last_modified_by = ""
        title_values = dict(job["title"])
        if job["variant"] is not None:
            title_values["variant"] = str(job["variant"])
        title = populate_title(document, profile, title_values)
        facsimile = job["facsimile_front_matter"] if profile.get("facsimile_front_matter") else None
        if facsimile:
            add_facsimile_front(document, job_dir, facsimile)
            title = [paragraph.text for paragraph in document.paragraphs]
        front_table_count = len(document.tables)
        configure(document, profile)
        styles, cells = add_content(document, job_dir, draft)
        document.save(draft_path)
        report["errors"].extend(validate(draft_path, profile, title, styles, cells, front_table_count))
        if not report["errors"]:
            report["checks"].append("Поля, стили блоков, титульник, обязательные разделы и подписи DOCX")
            export_pdf(draft_path, pdf)
            if facsimile:
                replace_facsimile_pdf(
                    pdf, local(job_dir / "assets", facsimile["pdf"]), len(facsimile["images"])
                )
            report["checks"].append("Экспорт PDF из собранного DOCX")
            contract = check_requirements(job_dir) if job.get("quality_gate") else {}
            options = {}
            if facsimile:
                options = dict(reference=local(job_dir / "assets", facsimile["pdf"]),
                               front_count=len(facsimile["images"]))
            if "pdf_checks" in contract:
                spec = contract["pdf_checks"]
                report["warnings"] = check_pdf_file(pdf, spec, **options)
                report["checks"].extend("PDF " + k for k in spec if k != "start_page")
            else:
                report["warnings"] = inspect_pdf(pdf, **options)
            report["page_hashes"] = page_hashes(pdf)
            if "content" in report:
                content.check_pdf(pdf, report["content"])
                report["checks"].append("Подтверждающие абзацы в итоговом PDF")
            if input_hashes != build_inputs(job_dir, path, template):
                raise ValueError("Исходники изменились во время сборки. Запустите сборку снова")
            report["input_hashes"] = input_hashes
            report["output_hashes"] = {"report.docx": file_hash(draft_path), "report.pdf": file_hash(pdf)}
            draft_path.rename(run / "report.docx")
            if "content" in report:
                content.remember(job_dir, run)
            report["status"] = "built"
    except subprocess.CalledProcessError as error:
        details = (error.stderr or error.stdout or b"").decode("utf-8", errors="replace").strip()
        report["errors"].append(f"Не удалось экспортировать PDF через Word: {details}")
    except subprocess.TimeoutExpired:
        report["errors"].append("Word не завершил экспорт PDF за 90 секунд")
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, BadZipFile, PackageNotFoundError) as error:
        report["errors"].append(str(error))
    if report["status"] == "draft" and pdf.exists():
        pdf.rename(run / "draft.pdf")
    report["review_pending"] = ["Содержание, расчёты и соответствие источникам", "Визуальная проверка страниц PDF"]
    write(run / "validation.json", report)
    from .state import checkpoint
    checkpoint(job_dir, build=run.name, next_step="Проверить сборку" if not report["errors"]
               else "Исправить ошибки из validation.json")
    if not quiet:
        print(run / "validation.json")
    return 0 if report["status"] == "built" else 1


def prepare_delivery(run, legacy=False, *, quiet=False):
    job_dir = run.parent.parent
    if run.parent.name != "output" or not run.name.startswith("build-"):
        raise ValueError("Укажите папку конкретной сборки в jobs/<работа>/output/")
    report = read(local(run, "validation.json"))
    if report.get("status") != "built" or report.get("errors") or not report.get("input_hashes"):
        raise ValueError("Нужна успешная сборка с контрольными суммами. Пересоберите отчёт")
    job = read(local(job_dir, "job.json"))
    require_gate(job, job_dir, legacy)
    path, _, template = profile_paths(job["profile"])
    if job["profile"] != report["profile"] or build_inputs(job_dir, path, template) != report["input_hashes"]:
        raise ValueError("Исходники, профиль или черновик изменились. Пересоберите отчёт")
    files = {}
    for name in ("report.docx", "report.pdf"):
        content = local(run, name).read_bytes()
        if hashlib.sha256(content).hexdigest() != report["output_hashes"].get(name):
            raise ValueError(f"Файл {name} изменился после сборки. Пересоберите отчёт")
        files[name] = content

    review_path = local(run, "quality-review.json")
    review_hash = file_hash(review_path) if job.get("quality_gate") else None
    reviewed = read(review_path) if review_hash else {}
    contract = check_quality_review(run, job_dir, report) if job.get("quality_gate") else {}
    from . import content
    if content.active(job_dir, job, contract):
        content.verify(job_dir, run, contract, report)
    if "pdf_checks" in contract:
        check_pdf_file(local(run, "report.pdf"), contract["pdf_checks"])

    output = local(job_dir, "delivery")
    output.mkdir(exist_ok=True)
    delivery = Path(mkdtemp(prefix="pending-", dir=output))
    try:
        for name, content in files.items():
            (delivery / name).write_bytes(content)
        archive = contract.get("archive", {})
        if archive:
            with ZipFile(delivery / "analytical-materials.zip", "w", ZIP_DEFLATED) as package:
                for name, source in archive.items():
                    content = files[source] if source in files else local(job_dir, source).read_bytes()
                    if source not in files and hashlib.sha256(content).hexdigest() != report["input_hashes"][source]:
                        raise ValueError("Файл архива изменился после сборки: " + source)
                    package.writestr(name, content)
            with ZipFile(delivery / "analytical-materials.zip") as package:
                if set(package.namelist()) != set(archive) or package.testzip() is not None:
                    raise ValueError("Проверка итогового архива не пройдена")
        if review_hash and file_hash(review_path) != review_hash:
            raise ValueError("Заключение изменилось при выдаче")
        ready = delivery.with_name(delivery.name.replace("pending-", "ready-", 1))
        receipt = dict(name=ready.name, review=review_hash, page_hashes=report.get("page_hashes"),
                       files={p.name: file_hash(p) for p in delivery.iterdir()})
        delivery.rename(ready)
        delivery = ready
        write(run / "delivered.json", receipt)
        from .state import published
        published(job_dir, run, receipt)
    except Exception:
        (delivery / "analytical-materials.zip").unlink(missing_ok=True)
        for name in files:
            (delivery / name).unlink(missing_ok=True)
        delivery.rmdir()
        raise
    if review_hash:
        from .memory import learn
        try:
            learn(MEMORY_DB, reviewed, contract)
        except (OSError, sqlite3.Error, ValueError) as exc:
            print(f"Комплект выдан, память не обновлена: {exc}", file=sys.stderr)
    if not quiet:
        print(delivery)
    return delivery


def inspect(path):
    document = Document(path)
    return {
        "sections": [
            {"margins_mm": {side: getattr(section, f"{side}_margin").mm
                            for side in ("top", "bottom", "left", "right")}}
            for section in document.sections
        ],
        "styles": {style.name: style_values(style) for style in document.styles
                   if style.type == WD_STYLE_TYPE.PARAGRAPH},
        "paragraphs": [{"style": p.style.name, "text": p.text} for p in document.paragraphs if p.text.strip()],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["build", "inspect-docx", "approve-profile", "prepare-delivery",
                                           "status", "checkpoint", "dashboard", "pdf-example",
                                           "content-example", "preflight", "cycle", "revise-checks"])
    parser.add_argument("--reason")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--decision", action="append")
    parser.add_argument("--question", action="append")
    parser.add_argument("--clear-questions", action="store_true")
    parser.add_argument("--next-step")
    parser.add_argument("path", nargs="?")
    parser.add_argument("--legacy", action="store_true", help="Старая карточка без матрицы")
    parser.add_argument("--reviewed", action="store_true",
                        help="Подтверждает, что содержание и страницы PDF проверены")
    args = parser.parse_args()
    if args.command not in ("dashboard", "pdf-example", "content-example") and not args.path:
        parser.error("Укажите путь")
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        if args.command == "content-example":
            from .cycle import example
            print(json.dumps(example(), ensure_ascii=False, indent=2))
            return 0
        if args.command in ("cycle", "preflight", "revise-checks"):
            from . import content
            from .cycle import cycle
            job = Path(args.path).resolve(strict=True)
            if args.command == "cycle":
                code, result = cycle(job, args.reviewed)
            else:
                require_gate(read(local(job, "job.json")), job, False)
                contract = check_requirements(job)
                if args.command == "revise-checks":
                    content.lock(job, contract, args.reason)
                    result, code = {"action": "locked"}, 0
                else:
                    result = content.inspect(job, contract, read(local(job, "draft.json")))
                    code = int(bool(result["errors"]))
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return code
        if args.command == "pdf-example":
            from .pdf_checks import example, check_pdf_text
            data = example()
            check_pdf_text(data["pages"], data["pdf_checks"])
            print(json.dumps(data, ensure_ascii=False, indent=2))
            return 0
        if args.command == "dashboard":
            from .dashboard import serve
            if args.path or not 0 <= args.port <= 65535:
                parser.error("Используйте dashboard --port 8765")
            try:
                serve(ROOT, args.port)
            except KeyboardInterrupt:
                pass
            return 0
        if args.command in ("status", "checkpoint"):
            from .state import checkpoint, snapshot, status
            job = Path(args.path).resolve(strict=True)
            read(local(job, "job.json"))
            if args.command == "checkpoint":
                saved = snapshot(job)
                checkpoint(job, decisions=list(dict.fromkeys(saved.get("decisions", []) + (args.decision or []))),
                           questions=[] if args.clear_questions else args.question, next_step=args.next_step)
            result = status(job)
            if (job / "requirements-check.json").is_file():
                from .memory import suggest
                result["hints"] = suggest(MEMORY_DB, check_requirements(job))
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "build":
            return build(Path(args.path).resolve(strict=True), args.legacy)
        if args.command == "prepare-delivery":
            if not args.reviewed:
                raise ValueError("После проверки содержания и страниц PDF добавьте --reviewed")
            prepare_delivery(Path(args.path).resolve(strict=True), args.legacy)
            return 0
        if args.command == "inspect-docx":
            print(json.dumps(inspect(Path(args.path)), ensure_ascii=False, indent=2))
        else:
            path, profile, template = profile_paths(args.path)
            check_profile(profile)
            probe = Document(template)
            populate_title(probe, profile, {key: key for key in profile["title_fields"]})
            configure(probe, profile)
            receipt = path.with_suffix(".approved.json")
            expected = fingerprints(path, template)
            if receipt.exists():
                if read(receipt) != expected:
                    raise ValueError("Подтверждённый профиль изменён. Создайте новую версию")
            else:
                with receipt.open("x", encoding="utf-8") as stream:
                    json.dump(expected, stream, indent=2)
        return 0
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, BadZipFile, PackageNotFoundError) as error:
        sys.stderr.reconfigure(encoding="utf-8")
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
