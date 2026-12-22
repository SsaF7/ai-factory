"""Harness-neutral handoff. Never mark a review complete on behalf of the reviewer."""
from pathlib import Path
import struct
import zlib

from . import content
from .__main__ import (build, build_inputs, check_requirements, file_hash, local, prepare_delivery,
                       profile_paths, read, require_gate)
from .issues import journal
from .pdf_checks import _rendered
from .state import atomic, snapshot


def example():
    return {"content_checks": {"R1": [{
        "point": "Предел ожидания и восстановление",
        "section": "Расчёт",
        "source": ["if (delay > 200)", "restart(now + 50)"],
        "all": [["более 200 мс", "свыше 200 мс"], "через 50 мс", "без сброса позиции"],
        "forbid": ["не менее 200 мс", "не более 200 мс", "сбросить позицию"],
    }]}}


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def previews(run):
    # Reuse PDFium's renderer, including on installations without Pillow.
    for index, (_, width, height, pixels) in enumerate(_rendered(run / "report.pdf", 1.5), 1):
        stride = width * 3
        data = b"".join(b"\0" + pixels[y:y+stride] for y in range(0, height * stride, stride))
        header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
        image = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) +
                 chunk(b"IDAT", zlib.compress(data, 2)) + chunk(b"IEND", b""))
        local(run, f"page-{index:03}.png").write_bytes(image)


def brief(job, run, contract, report):
    previews(run)
    template = {
        "build": run.name, "output_hashes": report["output_hashes"],
        "reviewer": "", "independent": None,
        "requirements": {item["id"]: dict(status="pending", location="", method="", evidence="")
                         for item in contract["requirements"]},
        "issues": journal(job), "blocking_issues": None, "visual_pages": [],
        "visual_evidence": "", "archive": contract.get("archive", {}),
    }
    atomic(local(run, "review-template.json"), template)
    return dict(action="review", run=str(run), pages=len(report["page_hashes"]),
                warnings=report.get("warnings", []),
                changed=report["content"].get("changed_sections", []),
                next_step="Передайте независимому ревьюеру матрицу, исходники, content.json, "
                          "changes.json при наличии и все page-*.png. Проверьте смысл и каждую страницу. "
                          "По заключению заполните quality-review.json из review-template.json. "
                          "При ошибках исправьте draft.json и повторите cycle.")


def cycle(job, reviewed=False):
    card = read(local(job, "job.json"))
    require_gate(card, job, False)
    contract = check_requirements(job)
    draft = read(local(job, "draft.json"))
    result = content.inspect(job, contract, draft)
    if result["errors"]:
        return 1, dict(action="repair", errors=result["errors"], changes=result.get("changes", {}),
                       changed=result.get("changed_sections", []),
                       next_step="Исправьте текст по исходникам, сохраните обязательные пункты и повторите cycle.")
    current = snapshot(job)
    name = current.get("build")
    run = local(job, Path("output") / name) if name else None
    report = None
    if run and run.parent == local(job, "output") and (run / "validation.json").is_file():
        report = read(local(run, "validation.json"))
        path, _, template = profile_paths(card["profile"])
        if (report.get("status") != "built" or "content" not in report or
                report["input_hashes"] != build_inputs(job, path, template)
                or any(not local(run, f).is_file() or file_hash(local(run, f)) != report["output_hashes"][f]
                       for f in ("report.docx", "report.pdf"))):
            report = None
    if reviewed:
        if not report:
            raise ValueError("Нет актуальной сборки. Выполните cycle без --reviewed")
        if not local(run, "quality-review.json").is_file():
            raise ValueError("После независимого ревью заполните quality-review.json из review-template.json")
        if read(local(run, "quality-review.json")).get("independent") is not True:
            raise ValueError("Для cycle нужна независимая проверка")
        folder = prepare_delivery(run, quiet=True)
        return 0, dict(action="delivered", delivery=str(folder))
    if not report:
        rc = build(job, quiet=True)
        run = local(job, Path("output") / snapshot(job)["build"])
        report = read(local(run, "validation.json"))
        if rc:
            if any("80070005" in error or "E_ACCESSDENIED" in error for error in report["errors"]):
                return 1, dict(action="retry_export", run=str(run), errors=report["errors"],
                               next_step="Повторите cycle с разрешением на Word COM, текст не меняйте.")
            return 1, dict(action="repair", run=str(run), errors=report["errors"])
    return 0, brief(job, run, contract, report)
