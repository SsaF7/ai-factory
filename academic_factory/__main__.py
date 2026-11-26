import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
from pathlib import Path
from tempfile import mkdtemp
from zipfile import BadZipFile

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml import OxmlElement
from docx.shared import Mm, Pt


ROOT = Path(__file__).resolve().parent.parent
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
    path = local(ROOT / "profiles", relative)
    profile = read(path)
    template = local(ROOT / "templates", profile["template"])
    return path, profile, template


def fingerprints(path, template):
    return {
        "profile_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "template_sha256": hashlib.sha256(template.read_bytes()).hexdigest(),
    }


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
    if not profile["title_fields"] or not profile["required_sections"]:
        raise ValueError("Укажите поля титульника и обязательные разделы")


def populate_title(document, profile, values):
    if len(document.sections) != 1 or document.tables:
        raise ValueError("Шаблон должен содержать один раздел и титульник из абзацев")
    missing = [key for key in profile["title_fields"] if not values.get(key, "").strip()]
    if missing:
        raise ValueError("Заполните поля титульника: " + ", ".join(missing))
    used = set()
    paragraphs = document.paragraphs
    for paragraph in paragraphs:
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
    if type(job["variant"]) is not int or job["variant"] <= 0:
        raise ValueError("Укажите номер варианта целым положительным числом")
    if type(draft["variant"]) is not int or draft["variant"] != job["variant"]:
        raise ValueError("Вариант черновика отличается от карточки работы")
    if "variant" in job["title"] and str(job["title"]["variant"]) != str(job["variant"]):
        raise ValueError("Вариант на титульнике отличается от карточки работы")
    if not job["assignment"]["excerpt"].strip():
        raise ValueError("Сохраните фрагмент условия выбранного варианта")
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
        heading = paragraph(section["heading"], "heading")
        if index == 0:
            heading.paragraph_format.page_break_before = True
        if not section["blocks"]:
            raise ValueError(f"Пустой раздел: {section['heading']}")
        for block in section["blocks"]:
            kind = block["type"]
            if kind == "paragraph":
                paragraph(block["text"], kind)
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
                    paragraph(f"Таблица {number} — {caption}", "caption").paragraph_format.keep_with_next = True
                    table = document.add_table(rows=0, cols=len(rows[0]), style="Table Grid")
                    for row in rows:
                        for cell, value in zip(table.add_row().cells, row):
                            line = cell.paragraphs[0]
                            line.style = STYLES["cell"]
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


def validate(path, profile, title, expected_styles, expected_cells):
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
    cells = [paragraph for table in document.tables for row in table.rows
             for cell in row.cells for paragraph in cell.paragraphs]
    if len(cells) != expected_cells or any(line.style.name != STYLES["cell"] for line in cells):
        errors.append("Стили ячеек или состав таблиц отличаются от ожидаемых")
    for index, paragraph in enumerate([*body, *cells], start=1):
        overrides = paragraph._p.xpath("./w:pPr/*[not(self::w:pStyle or self::w:pageBreakBefore or self::w:keepNext)]")
        if overrides or any(run._r.xpath("./w:rPr/*") for run in paragraph.runs):
            errors.append(f"Прямое форматирование в блоке {index} основного текста")
    return errors


def export_pdf(docx, pdf):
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


def build(job_dir):
    output = job_dir / "output"
    output.mkdir(exist_ok=True)
    run = Path(mkdtemp(prefix="build-", dir=output))
    report = {"status": "draft", "errors": [], "checks": []}
    draft_path = run / "draft.docx"
    pdf = run / "report.pdf"
    try:
        job = read(job_dir / "job.json")
        draft = read(job_dir / "draft.json")
        path, profile, template = profile_paths(job["profile"])
        report["profile"] = job["profile"]
        receipt = path.with_suffix(".approved.json")
        if not receipt.exists() or read(receipt) != fingerprints(path, template):
            raise ValueError("Профиль и шаблон требуют подтверждения в этой версии")
        check_profile(profile)
        check_inputs(job_dir, job, draft, profile)
        report["checks"].append("Карточка, профиль, вариант и ссылки на файлы источников")
        document = Document(template)
        title = populate_title(document, profile, {**job["title"], "variant": str(job["variant"])})
        configure(document, profile)
        styles, cells = add_content(document, job_dir, draft)
        document.save(draft_path)
        report["errors"].extend(validate(draft_path, profile, title, styles, cells))
        if not report["errors"]:
            report["checks"].append("Поля, стили блоков, титульник, обязательные разделы и подписи DOCX")
            export_pdf(draft_path, pdf)
            report["checks"].append("Экспорт PDF из собранного DOCX")
            draft_path.rename(run / "report.docx")
            report["status"] = "built"
    except subprocess.CalledProcessError as error:
        details = (error.stderr or error.stdout or b"").decode("utf-8", errors="replace").strip()
        report["errors"].append(f"Не удалось экспортировать PDF через Word: {details}")
    except subprocess.TimeoutExpired:
        report["errors"].append("Word не завершил экспорт PDF за 90 секунд")
    except (OSError, ValueError, KeyError, TypeError, BadZipFile, PackageNotFoundError) as error:
        report["errors"].append(str(error))
    if report["status"] == "draft" and pdf.exists():
        pdf.rename(run / "draft.pdf")
    report["review_pending"] = ["Содержание, расчёты и соответствие источникам", "Визуальная проверка страниц PDF"]
    write(run / "validation.json", report)
    print(run / "validation.json")
    return 0 if report["status"] == "built" else 1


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
    parser.add_argument("command", choices=["build", "inspect-docx", "approve-profile"])
    parser.add_argument("path")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        if args.command == "build":
            return build(Path(args.path).resolve(strict=True))
        if args.command == "inspect-docx":
            print(json.dumps(inspect(Path(args.path)), ensure_ascii=False, indent=2))
        else:
            path, profile, template = profile_paths(args.path)
            check_profile(profile)
            probe = Document(template)
            populate_title(probe, profile, {key: key for key in profile["title_fields"]})
            configure(probe, profile)
            with path.with_suffix(".approved.json").open("x", encoding="utf-8") as stream:
                json.dump(fingerprints(path, template), stream, indent=2)
        return 0
    except (OSError, ValueError, KeyError, TypeError, BadZipFile, PackageNotFoundError) as error:
        sys.stderr.reconfigure(encoding="utf-8")
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
