import re
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
from urllib.parse import urlencode

from academic_factory import dashboard, memory


class DashboardTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.db = self.root / "private/factory.db"
        self.job = self.root / "jobs/mock"
        self.job.mkdir(parents=True)
        (self.job / "job.json").write_text("{}")
        self.info = dict(topic="<img>", decisions=["ok"], questions=["why"], issues=[],
                         next_step="review", stage="review", current="ready-b", stale=False, history=[])
        for name in ("ready-a", "ready-b", "ready-c"):
            folder = self.job / "delivery" / name
            folder.mkdir(parents=True)
            (folder / "report.pdf").write_bytes(name.encode())
            self.info["history"].append(dict(name=name, verified=name != "ready-c",
                                             date="2026-01-01", files=["report.pdf"]))
        mock = patch.object(dashboard, "status", return_value=self.info)
        mock.start()
        self.addCleanup(mock.stop)
        self.start()

    def test_filters_theme_and_old_deliveries(self):
        self.assertIn("af.theme", self.request("/theme.js"))
        self.assertIn("id=mock", self.request("/?group=pending"))
        self.info.update(questions=[], current=None, stage="Подготовка")
        self.assertNotIn("id=mock", self.request("/?group=pending"))
        self.assertNotIn("id=mock", self.request("/?group=ready"))
        self.assertIn("Есть прошлые выдачи", self.request("/job?id=mock"))
        self.job.rename(self.job.with_name("qa-example"))
        self.assertNotIn("id=qa-example", self.request("/"))
        self.assertIn("id=qa-example", self.request("/?demos=1"))

    def start(self):
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.handler(self.root))
        thread = Thread(target=self.http.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)

    def request(self, path, code=200, form=None, **headers):
        with_connection = HTTPConnection(*self.http.server_address, timeout=4)
        try:
            if form:
                headers["Content-Type"] = "application/x-www-form-urlencoded"
                with_connection.request("POST", path, urlencode(form), headers)
            else:
                with_connection.request("GET", path, headers=headers)
            response = with_connection.getresponse()
            self.assertEqual(response.status, code)
            return response.read().decode()
        finally:
            with_connection.close()

    def test_jobs(self):
        self.assertIn("&lt;img&gt;", self.request("/"))
        self.assertNotIn("<img>", self.request("/jobs"))
        self.assertNotIn("&lt;img&gt;", self.request("/jobs?q=unrelated"))
        page = self.request("/job?id=mock")
        self.assertIn("ready-b", page.split("<iframe")[1].split(">")[0])
        self.info["stale"] = True
        self.assertNotIn("<iframe", self.request("/job?id=mock"))
        url = "/file?id=mock&file=report.pdf&version=ready-"
        self.assertEqual(self.request(url + "b"), "ready-b")
        self.request(url + "c", 404)
        self.request(url.replace("report.pdf", "job.json") + "a", 404)

    def test_boundaries(self):
        self.request("/", 403, Host="example.org")
        self.request("/", 403, Origin="https://example.org")
        self.request("/job?id=..", 404)
        self.request("/job?id=%2e%2e%5cprivate", 404)
        self.request("/private/factory.db", 404)
        self.request("/job", 403, form={"action": "delete"})

    def test_memory(self):
        row = dict(status="pass", corrected=True, rechecked=True, evidence="confirmed")
        memory.learn(self.db, dict(requirements={"test": row}, blocking_issues=[],
                                   output_hashes={"report.pdf": "a"*64}),
                     dict(requirements=[dict(id="test", lesson="units")]))
        page = self.request("/memory")
        token = re.search('name="token" value="(.*?)"', page)[1]
        form = dict(action="disable", id="1", token="invalid")
        self.request("/memory", 403, form)
        self.assertTrue(memory.search(self.db)[0]["enabled"])
        form.update(token=token)
        self.request("/memory", 303, form)
        self.http.shutdown()
        self.start()
        page = self.request("/memory")
        self.assertIn("Отключено", page)
        form.update(action="delete", token=re.search('name="token" value="(.*?)"', page)[1])
        self.request("/memory", 303, form)
        self.assertFalse(memory.search(self.db))
