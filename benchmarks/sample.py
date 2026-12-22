"""Synthetic job used in Word smoke tests and portable integration tests."""
from pathlib import Path
from academic_factory.__main__ import write, read


def create(root):
    (root / "input").mkdir(parents=True)
    source = dict(file="task.txt", locator="строка 1")
    prompt = "Вариант 12. Перевести 0,5 м в сантиметры. Включить PDF в ZIP."
    (root / "input/task.txt").write_text(prompt, encoding="utf8")
    write(root / "job.json", dict(variant=12, profile="demo-v1.json", quality_gate=True,
          assignment=dict(**source, excerpt=prompt), required_inputs=["length"],
          inputs={"length": dict(value=0.5, source=source)},
          title=dict(topic="Перевод единиц длины", student="Демо", group="Д-01", year="2026")))
    write(root / "requirements-check.json", dict(
          requirements=[dict(id="R1", **source, requirement=prompt, lesson="units")],
          archive={"report.pdf": "report.pdf"}))
    write(root / "draft.json", dict(variant=12, sections=[
        dict(heading="Исходные данные", blocks=[dict(type="paragraph", text="Длина составляет 0,5 м.")]),
        dict(heading="Расчёт", blocks=[dict(type="paragraph", text="0,5 м × 100 см/м = 50 см.")])]))


def test_review(run):
    report = read(run / "validation.json")
    return dict(build=run.name, output_hashes=report["output_hashes"], reviewer="integration fixture",
                independent=False, blocking_issues=[], archive={"report.pdf": "report.pdf"},
                requirements={"R1": dict(status="pass", location="Расчёт", method="Пересчёт",
                                          evidence="0,5 метра равны 50 сантиметрам")},
                visual_pages=list(range(1, len(report["page_hashes"]) + 1)),
                visual_evidence="Синтетическая фикстура для теста")


if __name__ == "__main__":
    import tempfile
    root = Path(tempfile.mkdtemp(dir="jobs", prefix="qa-synthetic-")).resolve()
    create(root)
    print(root)
