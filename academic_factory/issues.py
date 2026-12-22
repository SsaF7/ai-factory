"""One journal per job. A fix is accepted only against the reviewed build."""
from .__main__ import local, meaningful, read


def journal(job):
    path = local(job, "issues.json")
    rows = read(path) if path.is_file() else []
    if not isinstance(rows, list):
        raise ValueError("issues.json должен содержать список")
    for row in rows:
        if (not isinstance(row, dict) or row.get("severity") not in {"blocking", "note"}
                or not all(meaningful(row.get(k)) for k in ("location", "description"))
                or not isinstance(row.get("requirement"), str) or not row["requirement"].strip()):
            raise ValueError("Нужно указать требование, место, описание и серьёзность замечания")
    return rows


def check(job, run, review, contract):
    rows = journal(job)
    if rows != review.get("issues", []):
        raise ValueError("Журнал замечаний изменился, обновите заключение")
    ids = {r["id"] for r in contract["requirements"]}
    for row in rows:
        if row["requirement"] not in ids:
            raise ValueError("Неизвестное требование в журнале")
        if row["severity"] == "blocking" or row.get("recheck"):
            if (not meaningful(row.get("fix")) or not meaningful(row.get("recheck"))
                    or row.get("checked_build") != run.name):
                raise ValueError("Замечание требует исправления и перепроверки текущей сборки")
    return rows
