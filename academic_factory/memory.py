"""Cross-job hints. Only trusted catalogue keys and opaque replay IDs persist."""

import hashlib
import re
import sqlite3
from contextlib import closing, contextmanager
from typing import NamedTuple


class Lesson(NamedTuple):
    problem: str
    condition: str
    solution: str
    family: str = ""  # mutually exclusive choices in a single contract


# Never interpolate job content into these hints, including filenames and citations.
CATALOG = {
    "form_editable": Lesson("Поля бланка потеряли редактируемость",
                            "Требуется редактируемый бланк",
                            "Заполнить поля оригинала и проверить их в Word.", "form"),
    "form_facsimile": Lesson("Изменилось расположение полей",
                             "Согласовано факсимиле бланка",
                             "Сверить заменённые поля и исходный макет при одном масштабе.", "form"),
    "toc_pages": Lesson("Оглавление устарело", "Есть оглавление с номерами страниц",
                        "После экспорта сверить каждую строку с началом раздела в PDF."),
    "units": Lesson("Несовместимые единицы", "В расчётах используются размерные величины",
                    "Привести значения к согласованным единицам до подстановки и проверить размерность."),
    "vector_svg": Lesson("Растр внутри SVG", "Требуется векторный исходник",
                         "Проверить наличие геометрии и редактируемость элементов диаграммы."),
    "sql_replay": Lesson("Запрос нельзя воспроизвести", "Требуется испытание SQL",
                         "Повторить прогон с чистой схемой и сверить строки результата."),
    "citations": Lesson("Источник без ссылки", "Есть нумерованная библиография",
                        "Сопоставить все записи со ссылками, включая группы и диапазоны."),
}


@contextmanager
def _store(db):
    db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("""CREATE TABLE IF NOT EXISTS lessons(
            id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS confirmations(
            lesson INTEGER REFERENCES lessons(id) ON DELETE CASCADE,
            replay TEXT NOT NULL, stamp TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
            PRIMARY KEY(lesson, replay))""")
        yield conn


def _scope(contract):
    active, conflicts = {}, set()
    by_family = {}
    for item in contract.get("requirements", []):
        code = item.get("lesson")
        if not isinstance(code, str) or code not in CATALOG:
            continue
        active[item["id"]] = code
        family = CATALOG[code].family
        if family:
            choices = by_family.setdefault(family, set())
            choices.add(code)
            if len(choices) > 1:
                conflicts.update(choices)
    return {key: code for key, code in active.items() if code not in conflicts}


def learn(db, review, contract):
    """Call after validated delivery. A PDF confirms each lesson at most once."""
    digest = review.get("output_hashes", {}).get("report.pdf")
    if review.get("blocking_issues") != [] or not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
        return 0
    confirmed = set()
    resolved = {item["requirement"] for item in review.get("issues", [])
                if item.get("fix") and item.get("recheck")
                and item.get("checked_build") == review.get("build")}
    for key, code in _scope(contract).items():
        row = review.get("requirements", {}).get(key, {})
        evidence = row.get("evidence")
        if (row.get("status") == "pass" and (key in resolved or
                (row.get("corrected") is True and row.get("rechecked") is True))
                and isinstance(evidence, str)
                and any(c.isalnum() for c in evidence)):
            confirmed.add(code)
    if not confirmed:
        return 0
    total = 0
    with _store(db) as conn:
        for code in sorted(confirmed):
            replay = hashlib.sha256((code + digest).encode()).hexdigest()
            conn.execute("INSERT OR IGNORE INTO lessons(code) VALUES(?)", (code,))
            total += conn.execute("""INSERT OR IGNORE INTO confirmations(lesson, replay)
                SELECT id, ? FROM lessons WHERE code=? AND enabled=1""", (replay, code)).rowcount
    return total


def search(db, q=""):
    if not db.exists():
        return []
    with _store(db) as conn:
        rows = conn.execute("""SELECT id, code, enabled, count(*), max(stamp)
            FROM lessons JOIN confirmations ON lesson=id GROUP BY id
            ORDER BY count(*) DESC, max(stamp) DESC, id DESC""").fetchall()
    result = []
    for id_, code, enabled, count, updated in rows:
        if code not in CATALOG:
            continue
        hint = CATALOG[code]
        if q.casefold() in " ".join((code, *hint)).casefold():
            result.append(dict(id=id_, code=code, enabled=bool(enabled), count=count,
                               updated_at=updated, problem=hint.problem, condition=hint.condition,
                               solution=hint.solution, test_candidate=count >= 2,
                               evidence=f"Исправление подтверждено повторной проверкой PDF ({count}).",
                               conflict=False))
    return result


def suggest(db, contract):
    """Only a positive match from the current matrix authorizes a reminder."""
    allowed = set(_scope(contract).values())
    return [dict(row, reason=row["condition"]) for row in search(db)
            if row["enabled"] and row["code"] in allowed][:5]


def disable(db, id):
    with _store(db) as conn:
        return bool(conn.execute("UPDATE lessons SET enabled=0 WHERE id=?", (id,)).rowcount)


def delete(db, id):
    with _store(db) as conn:
        return bool(conn.execute("DELETE FROM lessons WHERE id=?", (id,)).rowcount)
