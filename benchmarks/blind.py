"""Package anonymous synthetic outputs and aggregate a blind review."""
import argparse
import json
import re
from pathlib import Path
from statistics import mean
from xml.etree import ElementTree
from zipfile import ZipFile

from academic_factory.pdf_checks import check_pdf_text


def package(folder):
    for path in sorted(folder.glob("R*.jsonl")):
        if not re.fullmatch("R[0-9]+", path.stem):
            continue
        form, units, diagram = [json.loads(s) for s in path.read_text(encoding="utf8").splitlines()]
        check_pdf_text(form["pages"], {"toc": {"Итоги": 3}})
        if diagram["filename"] != "flow.svg":
            raise ValueError(f"{path.stem}: неверное имя вложения")
        with ZipFile(path.with_suffix(".zip"), "w") as archive:
            archive.writestr("flow.svg", diagram["svg"])
        with ZipFile(path.with_suffix(".zip")) as archive:
            root = ElementTree.fromstring(archive.read("flow.svg"))
            if root.tag != "{http://www.w3.org/2000/svg}svg" or archive.testzip():
                raise ValueError(path.stem)
        print(path.stem, "toc, ZIP, SVG OK")


def scores(key, reviews):
    if len(key) != 8 or key.keys() != reviews.keys():
        raise ValueError("Нужно восемь независимых результатов")
    groups = {}
    for id_, group in key.items():
        items = reviews[id_]
        if len(items) != 3 or any(not re.fullmatch("[01]{4}!?", s) for s in items):
            raise ValueError(id_)
        groups.setdefault(group, []).extend(items)
    if len(groups) != 4 or any(len(rows) != 6 for rows in groups.values()):
        raise ValueError("Нужны две попытки на условие")
    for group, rows in sorted(groups.items()):
        print(group, round(mean(s.count("1") for s in rows), 3),
              "blocked", sum("!" in s for s in rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--score", action="store_true")
    args = parser.parse_args()
    if args.score:
        scores(*(json.loads((args.folder / name).read_text(encoding="utf8"))
                 for name in ("key.json", "review.json")))
    else:
        package(args.folder)
