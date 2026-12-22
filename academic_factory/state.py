"""Durable handoff. Published history is independent of the latest build."""
import os
from datetime import datetime, timezone
from tempfile import NamedTemporaryFile

from .__main__ import build_inputs, file_hash, local, profile_paths, read, write


def atomic(path, obj):
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = path.parent / tmp.name
    try:
        write(name, obj)
        os.replace(name, path)
    finally:
        name.unlink(missing_ok=True)


def snapshot(job):
    path = local(job, "state.json")
    return read(path) if path.exists() else {}


def checkpoint(job, **updates):
    data = snapshot(job)
    for key, value in updates.items():
        if value is not None:
            data[key] = value
    atomic(local(job, "state.json"), data)


def published(job, run, receipt):
    folder = local(job, "receipts")
    folder.mkdir(exist_ok=True)
    name = receipt["name"]
    atomic(folder / (name + ".json"), dict(receipt, build=run.name,
           validation=file_hash(run / "validation.json")))
    checkpoint(job, current=name, build=run.name, next_step="Комплект проверен")


def verified(folder, receipt):
    hashes = receipt["files"]
    if not {"report.docx", "report.pdf"} <= set(hashes):
        return False
    if set(hashes) != {p.name for p in folder.iterdir()}:
        return False
    return all(file_hash(local(folder, name)) == digest for name, digest in hashes.items())


def status(job):
    from .issues import journal
    job = job.resolve()
    issues = journal(job)
    card = read(local(job, "job.json"))
    saved = snapshot(job)
    history = []
    current = saved.get("current")
    stale = bool(current)
    for folder in local(job, "delivery").glob("ready-*"):
        if folder.resolve() != folder or not folder.is_dir():
            continue
        path = local(job, "receipts/" + folder.name + ".json")
        ok = False
        files = []
        if path.is_file():
            receipt = read(path)
            ok = receipt["name"] == folder.name and verified(folder, receipt)
            files = sorted(receipt["files"])
            if ok and current == folder.name:
                try:
                    run = local(job / "output", receipt["build"])
                    report = read(run / "validation.json")
                    profile, _, template = profile_paths(card["profile"])
                    closed = [i for i in issues if i.get("severity") == "blocking"]
                    review = read(run / "quality-review.json") if receipt["review"] else {}
                    accepted = [i for i in review.get("issues", []) if i.get("severity") == "blocking"]
                    stale = (closed != accepted
                             or receipt["validation"] != file_hash(run / "validation.json")
                             or report["input_hashes"] != build_inputs(job, profile, template)
                             or (receipt["review"] is not None and
                                 receipt["review"] != file_hash(run / "quality-review.json")))
                except (KeyError, ValueError, OSError):
                    stale = True
        date = datetime.fromtimestamp(folder.stat().st_mtime, timezone.utc).isoformat()
        history.append(dict(name=folder.name, date=date, verified=ok, files=files))
    history.sort(key=lambda x: x["date"], reverse=True)
    build = saved.get("build")
    stage = "Подготовка"
    if build:
        path = local(job / "output", build) / "validation.json"
        if path.exists():
            info = read(path)
            stage = "Проверка" if info["status"] == "built" else "Черновик"
            if current and not stale and read(job / "receipts" / (current + ".json"))["build"] == build:
                stage = "Выдано"
    if any(row["severity"] == "blocking" and not row.get("recheck") for row in issues):
        stage = "Доработка"
        stale = bool(current)
    if stale:
        stage = "Нужна перепроверка"
    return dict(topic=card.get("title", {}).get("topic", job.name), stage=stage, history=history,
                build=build, current=None if stale else current, stale=stale,
                decisions=saved.get("decisions", []), questions=saved.get("questions", []),
                next_step=saved.get("next_step", ""), issues=issues)
