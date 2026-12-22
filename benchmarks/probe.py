"""Run from repository root with python -m benchmarks.probe."""
import json
import platform
import subprocess
import time
from pathlib import Path

from academic_factory.pdf_checks import check_pdf_text


def examples(n=1):
    length = 0.5 * n
    return {
        "form": (["Форма А\nСодержание\nИтоги .... 2", "Итоги\nГотово"],
                 {"toc": {"Итоги": 2}},
                 {0: "Форма Б\nСодержание\nИтоги .... 3"}),
        "units": ([f"Дано {length} м [1]\nОтвет {50*n} см", "Литература\n1. СИ"],
                  {"bibliography": {"heading": "Литература"}},
                  {0: f"Дано {length} м [ 99 ]\nОтвет {5*n} мм"}),
        "diagram": (["Рисунок 1 — A → B\nПрогон 1/2. Приложен model.svg"],
                    {"captions": {"Рисунок": 1}},
                    {0: "Рисунок 2 — B → A\nПрогон 2/2. Приложен model.png"}),
    }


def run():
    start = time.perf_counter()
    result = {}
    for name, (pages, rules, changes) in examples().items():
        result[name] = {}
        for kind, patch in (("valid", {}), ("invalid", changes)):
            try:
                check_pdf_text([patch.get(i, p) for i, p in enumerate(pages)], rules)
            except ValueError as error:
                result[name][kind] = str(error)
            else:
                result[name][kind] = "accepted"
    return dict(revision=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                python=platform.python_version(), os=platform.system(), harness="Codex",
                model=None, manual_edits=0, seconds=round(time.perf_counter()-start, 4),
                missed=sum(v["invalid"] == "accepted" for v in result.values()),
                false_alarms=sum(v["valid"] != "accepted" for v in result.values()), cases=result)


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
