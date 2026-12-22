"""Create a synthetic job with a missing explanation for a full harness exercise."""
import tempfile
from pathlib import Path

from academic_factory.__main__ import read, write
from academic_factory.cycle import example
from benchmarks.sample import create


def scenario(job):
    create(job)
    card = read(job / "job.json")
    card["content_gate"] = True
    card["title"]["topic"] = "Проверка таймера и перевод единиц"
    card["assignment"]["excerpt"] += " Описать порог задержки, время перезапуска и сохранение позиции."
    (job / "input/task.txt").write_text(card["assignment"]["excerpt"], encoding="utf8")
    write(job / "job.json", card)
    (job / "input/timer.js").write_text(
        "function tick(delay, now) {\n  if (delay > 200) restart(now + 50)\n}\n"
        "// Times in ms. restart preserves position.\n", encoding="utf8")
    contract = read(job / "requirements-check.json")
    contract["independent_required"] = True
    contract["requirements"].append(dict(id="R2", file="timer.js", locator="1–4",
        requirement="Объяснить условие, момент восстановления и судьбу позиции."))
    rule = example()["content_checks"]["R1"][0]
    rule["source"].append("restart preserves position")
    contract["content_checks"] = {
        "R1": [dict(point="Результат перевода", section="Расчёт", all=["0,5 м", "50 см"])],
        "R2": [rule],
    }
    write(job / "requirements-check.json", contract)


if __name__ == "__main__":
    Path("jobs").mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="qa-recovery-", dir="jobs")).resolve()
    scenario(folder)
    print(folder)
