"""Read-only view of local orders. Only knowledge controls mutate data."""
import secrets
import sqlite3
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from . import memory

STATIC = Path(__file__).with_name("static")
FORMATS = {"report.pdf": "application/pdf",
           "report.docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
           "analytical-materials.zip": "application/zip"}


def status(job):
    from .state import status as inspect_job
    return inspect_job(job)


def display_status(job):
    info = status(job)
    if info["stage"] == "Подготовка" and info.get("history") and not info.get("current"):
        return dict(info, stage="Есть прошлые выдачи",
                    next_step=info["next_step"] or "Проверить актуальность файлов в истории")
    return info


def link(path, **params):
    return escape(path + "?" + urlencode(params))


def child(folder, name):
    if not name or any(c in name for c in "/\\:\0") or name in (".", ".."):
        raise ValueError()
    path = folder / name
    if path.resolve() != path.absolute():
        raise ValueError()
    return path


def icon(name):
    paths = {
        "logo": "M2 7l10-5 10 5-10 5z M2 12l10 5 10-5 M2 17l10 5 10-5",
        "grid": "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
        "folder": "M3 6q0-2 2-2h5l2 3h7q2 0 2 2v9q0 2-2 2H5q-2 0-2-2z M3 10h18",
        "book": "M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14",
        "check": "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M8 12l3 3 5-6",
        "alert": "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 7v6 M12 16v.2",
        "sun": "M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0 M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1",
        "moon": "M21 14A9 9 0 0 1 10 3a9 9 0 1 0 11 11Z",
        "arrow": "M9 6l6 6-6 6",
    }
    return f'<svg aria-hidden="true" viewBox="0 0 24 24" class="{name}"><path d="{paths[name]}"/></svg>'


def layout(title, content, page):
    links = [("/", "Обзор", "grid"), ("/jobs", "Работы", "folder"), ("/memory", "База знаний", "book")]
    nav = "".join(f'<a href="{url}" aria-current="{"page" if page == url else "false"}">{icon(key)}{label}</a>'
                  for url, label, key in links)
    return f"""<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} · Academic Factory</title><script src="/theme.js"></script>
<link rel="stylesheet" href="/style.css">
<body><header><div><a class="brand" href="/">{icon("logo")}Academic Factory</a><nav>{nav}</nav>
<small>Локально</small><button id="theme" aria-label="Сменить тему">{icon("moon")}{icon("sun")}</button>
</div></header><main><h1>{escape(title)}</h1>{content}</main></body></html>"""


def search_box(query, placeholder, hidden=""):
    return (f'<form class="search">{hidden}<input type="search" name="q" aria-label="{placeholder}" '
            f'placeholder="{placeholder}" value="{escape(query)}"><button>Найти</button></form>')


def overview(jobs, query, page, group="", demos=False):
    rows = []
    ready = pending = total = examples = 0
    for job in sorted(jobs.iterdir()) if jobs.is_dir() else []:
        try:
            if not job.is_dir() or not child(job, "job.json").is_file():
                continue
            if job.name.startswith(("qa-", "demo-")):
                examples += 1
                if not demos:
                    continue
            item = display_status(job)
            topic = item.get("topic") or job.name
            stage = item["stage"]
            issue = next((i["description"] for i in item["issues"] if not i.get("recheck")), None)
            hint = next(iter(item["questions"]), None) or issue or item["next_step"]
            if item["stale"]:
                hint = "Данные изменились. Нужна повторная проверка."
            attention = bool(item["questions"] or issue or item["stale"])
            delivered = bool(item["current"] and not item["stale"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            topic, stage, hint = job.name, "Ошибка", "Проверьте файлы заказа"
            attention, delivered = True, False
        if not any(query.casefold() in text.casefold() for text in (topic, job.name, stage)):
            continue
        total += 1
        pending += attention
        ready += delivered
        if (group == "pending" and not attention) or (group == "ready" and not delivered):
            continue
        tone = "pending" if attention else "ready" if delivered else "normal"
        rows.append((not attention, delivered, f"""<a class="row" href="{link('/job', id=job.name)}">
        <div><b>{escape(topic)}</b><small>{escape(job.name)}</small></div>
        <span class="{tone}">{escape(stage)}</span><div>{escape(hint or '—')}</div>{icon("arrow")}</a>"""))

    options = {"q": query} if query else {}
    toggle = ""
    if examples:
        label = "Скрыть тестовые" if demos else f"Показать тестовые ({examples})"
        toggle = f'<a href="{link(page, **options, group=group, demos=int(not demos))}">{label}</a>'
    if demos:
        options["demos"] = 1
    cards = [("", "Всего работ", total, "folder"), ("pending", "Требуют внимания", pending, "alert"),
             ("ready", "Актуальная выдача", ready, "check")]
    summary = "".join(
        f'<a class="metric {key}" aria-current="{str(group == key).lower()}" '
        f'href="{link(page, **options, group=key)}"><i>{icon(symbol)}</i>'
        f'<div>{label}<strong>{n}</strong></div></a>' for key, label, n, symbol in cards)
    hidden = f'<input type="hidden" name="group" value="{escape(group)}"><input type="hidden" name="demos" value="{int(demos)}">'
    top = search_box(query, "Тема, папка или этап", hidden) if page == "/jobs" else ""
    top += f'<section>{summary}</section><div class="bar"><h2>Список работ · {len(rows)}</h2>{toggle}</div>'
    table = ('<div class="list"><div class="columns"><b>Работа</b><b>Этап</b><b>Следующий шаг</b></div>'
             + "".join(row for _, _, row in sorted(rows, key=lambda r: r[:2])) + '</div>')
    return layout("Обзор" if page == "/" else "Работы",
                  top + (table if rows else f'<article>Работ не найдено. <a href="{page}">Сбросить фильтры</a></article>'), page)


def details(job, info):
    body = f'<p><a href="/jobs">← Работы</a> &nbsp; <span>{escape(info["stage"])}</span></p>'
    if info["stale"]:
        body += "<p>Исходники изменились. Требуется повторная проверка.</p>"
    body += f'<article>Следующий шаг<p>{escape(info["next_step"] or "Не указан")}</p></article>'
    for key, label in [("questions", "Открытые вопросы"), ("decisions", "Решения")]:
        if info[key]:
            body += f"<h2>{label}</h2>" + "".join(f"<p>{escape(s)}</p>" for s in info[key])
    if info["issues"]:
        body += "<h2>Замечания</h2>"
        for issue in info["issues"]:
            severity = "Блокирует выдачу" if issue["severity"] == "blocking" else "Примечание"
            body += "<article>" + " · ".join((severity, escape(issue["requirement"]),
                                               escape(issue["location"])))
            body += f'<p>{escape(issue["description"])}</p>'
            for k, title in [("fix", "Исправление"), ("recheck", "Перепроверка")]:
                if issue.get(k):
                    body += f"<p>{title} — {escape(issue[k])}</p>"
            body += "</article>"
    body += "<h2>История выдач</h2>"
    if not info["current"] or info["stale"]:
        body += "<p>Актуальная версия не подтверждена.</p>"
    for version in info["history"]:
        name = version["name"]
        current = name == info["current"] and version["verified"] and not info["stale"]
        body += f'<article><b>{escape(name)}</b> · {escape(version["date"][:10])}'
        if current:
            body += " <span>Актуальная</span>"
        if version["verified"]:
            for file in version["files"]:
                if file in FORMATS:
                    url = link("/file", id=job.name, version=name, file=file)
                    body += f' <a class="file" target="_blank" rel="noopener" href="{url}">{file}</a>'
                    if current and file == "report.pdf":
                        body += f'<details><summary>Просмотреть PDF</summary><iframe title="PDF" src="{url}"></iframe></details>'
        else:
            body += " · Не проверена"
        body += "</article>"
    return layout(info["topic"] or job.name, body, "/jobs")


def knowledge(db, query, token):
    body = search_box(query, "Поиск по накопленному опыту")
    entries = memory.search(db, query)
    if not entries:
        body += "<p>Нет подходящих записей.</p>"
    for item in entries:
        state = "Отключено" if not item["enabled"] else "Конфликт" if item["conflict"] else "Активно"
        body += f"""<article><span>{state}</span> · Подтверждений {item['count']}
        <h2>{escape(item['problem'])}</h2><small>{escape(item['condition'])}</small>
        <p>{escape(item['solution'])}</p><p>Подтверждение — {escape(item['evidence'])}</p>
        <form method="post" action="/memory"><input type="hidden" name="token" value="{token}">
        <input type="hidden" name="id" value="{item['id']}">"""
        if item["enabled"]:
            body += '<button name="action" value="disable">Отключить</button>'
        body += """<details><summary>Удалить</summary><p>Восстановить запись будет невозможно.</p>
        <button name="action" value="delete">Подтвердить удаление</button></details></form></article>"""
    return layout("База знаний", body, "/memory")


def handler(root):
    jobs = root / "jobs"
    db = root / "private" / "factory.db"
    token = secrets.token_hex(32)

    class Dashboard(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def trusted(self):
            host = "127.0.0.1:" + str(self.server.server_port)
            return (self.headers.get_all("Host") == [host]
                    and self.headers.get("Sec-Fetch-Site", "none") in ("same-origin", "none")
                    and self.headers.get("Origin", "http://" + host) == "http://" + host)

        def reply(self, body, kind="text/html; charset=utf-8", filename=None):
            data = body.encode() if isinstance(body, str) else body
            self.send_response(200)
            self.send_header("Content-Type", kind)
            if filename:
                disposition = "inline" if filename == "report.pdf" else "attachment"
                self.send_header("Content-Disposition", f'{disposition}; filename="{filename}"')
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            csp = "frame-ancestors 'self'; form-action 'self'; base-uri 'none'"
            if not filename:
                csp += "; default-src 'none'; style-src 'self'; script-src 'self'; frame-src 'self'"
            self.send_header("Content-Security-Policy", csp)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if not self.trusted():
                return self.send_error(403)
            try:
                parsed = urlsplit(self.path)
                path = parsed.path
                params = parse_qs(parsed.query, max_num_fields=6)
                query = params.get("q", [""])[0]
                if path == "/theme.js":
                    return self.reply((STATIC / "theme.js").read_bytes(), "text/javascript")
                if path == "/style.css":
                    return self.reply((STATIC / "style.css").read_bytes(), "text/css")
                if path in ("/", "/jobs"):
                    return self.reply(overview(jobs, query if path == "/jobs" else "", path,
                                               params.get("group", [""])[0], params.get("demos") == ["1"]))
                if path == "/memory":
                    return self.reply(knowledge(db, query, token))
                if path in ("/job", "/file"):
                    job = child(jobs, params["id"][0])
                    if not child(job, "job.json").is_file():
                        return self.send_error(404)
                    info = display_status(job)
                    if path == "/job":
                        return self.reply(details(job, info))
                    version, file = params["version"][0], params["file"][0]
                    if file in FORMATS and any(v["name"] == version and v["verified"]
                                               and file in v["files"] for v in info["history"]):
                        folder = child(job / "delivery", version)
                        self.reply(child(folder, file).read_bytes(), FORMATS[file], file)
                        return
            except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error):
                pass
            self.send_error(404)

        def do_POST(self):
            if not self.trusted() or self.path != "/memory":
                return self.send_error(403)
            try:
                size = int(self.headers["Content-Length"])
                if not 0 < size <= 1024 or self.headers.get_content_type() != "application/x-www-form-urlencoded":
                    return self.send_error(400)
                form = parse_qs(self.rfile.read(size).decode(), max_num_fields=3)
                if not secrets.compare_digest(token, form["token"][0]):
                    return self.send_error(403)
                operation = {"disable": memory.disable, "delete": memory.delete}[form["action"][0]]
                if not operation(db, int(form["id"][0])):
                    return self.send_error(404)
                self.send_response(303)
                self.send_header("Location", "/memory")
                self.end_headers()
            except (KeyError, TypeError, ValueError, sqlite3.Error, OSError):
                self.send_error(400)

    return Dashboard


def serve(root: Path, port: int):
    with ThreadingHTTPServer(("127.0.0.1", port), handler(root.resolve())) as server:
        print(f"http://127.0.0.1:{server.server_port}/", flush=True)
        server.serve_forever()
