from __future__ import annotations

import asyncio
import copy
import io
import json
import tempfile
import unittest
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from fastapi.testclient import TestClient
from mcp import Client
from playwright.async_api import async_playwright

import web.server as server
from application.config import DEFAULT_SETTINGS, SettingsStore
from application.sleep_study import SleepStudyAnalyzer, _analyze_page, _input_source, _point_result, _wait_for_rendered_report
from mcp_tools.mcp_server import create_mcp_server
from task_manager.manager import TaskManager
from tests.test_api import _test_mcp_session
import tests.test_api as api_tests


def settings_for_sleep() -> dict:
    settings = copy.deepcopy(DEFAULT_SETTINGS)
    settings["adapters"].append({
        "id": "sleep-study", "name": "Sleep Study", "kind": "sleep_study",
        "fields": [{"name": "sleep_study_report", "label": "Report", "type": "zip",
                    "required": False, "max_length": 1000}],
    })
    settings["applications"].append({
        **settings["applications"][0], "id": "sleep", "name": "Sleep Study",
        "adapter": "sleep-study", "enabled": True,
    })
    return settings


def sample_zip() -> bytes:
    result = io.BytesIO()
    with zipfile.ZipFile(result, "w") as archive:
        archive.writestr("sleepstudy.html", "synthetic")
    return result.getvalue()


class SleepStudySourceTests(unittest.TestCase):
    def test_primary_takes_precedence_over_extra_zip(self) -> None:
        extra = {"sleep_study_report": {"path": "extra.zip"}}
        self.assertEqual(_input_source({"source_path": "primary.html", "file_fields": extra}), Path("primary.html"))
        self.assertEqual(_input_source({"source_path": "primary.zip", "file_fields": extra}), Path("primary.zip"))
        self.assertEqual(_input_source({"file_fields": extra}), Path("extra.zip"))
        with self.assertRaisesRegex(ValueError, "Provide"):
            _input_source({})
        with self.assertRaisesRegex(ValueError, "primary"):
            _input_source({"source_path": "bad.txt", "file_fields": extra})

    def test_web_accepts_extra_zip_without_primary(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = SettingsStore(root / "settings.json")
            settings.update(settings_for_sleep())
            captured = []

            async def handler(task, progress):
                captured.append(task.payload)
                return {"text": "synthetic", "files": []}

            manager = TaskManager(handler, root / "users")
            with patch.object(server, "SETTINGS", settings), patch.object(server, "MANAGER", manager), \
                 patch.object(server, "UPLOADS_ROOT", root / "uploads"), \
                 patch.object(server.MCP_SERVER.session_manager, "run", _test_mcp_session), TestClient(server.app) as client:
                options = client.get("/api/form-config").json()["applications"]
                self.assertTrue(next(item for item in options if item["id"] == "sleep")["primary_optional"])
                data = {"application_id": "sleep", "fields_json": "{}"}
                missing = client.post("/api/tasks", data=data)
                self.assertEqual(missing.status_code, 422)
                response = client.post("/api/tasks", data=data, files={
                    "file_field:sleep_study_report": ("sleep.zip", sample_zip()),
                })
                self.assertEqual(response.status_code, 200, response.text)
                api_tests.ApiFlowTests._wait_for_task(client, response.json()["task_id"])
                self.assertEqual(captured[0]["source_path"], "")
                self.assertEqual(captured[0]["source_name"], "sleep.zip")
                self.assertTrue(Path(captured[0]["file_fields"]["sleep_study_report"]["path"]).is_file())


class SleepStudyMcpTests(unittest.IsolatedAsyncioTestCase):
    async def test_formatted_report_reaches_mcp_client_and_saved_files(self) -> None:
        raw = {"type": "text", "data": (
            '<section class="ss-report"><h2>Sleep Study report</h2>'
            '<span>OVERALL FINDING</span><p>Synthetic finding</p>'
            '<span>CROSS-CHECK</span><h3>Comparison</h3>'
            '<table><tr><th>Session</th><th>Result</th></tr>'
            '<tr><td>1</td><td>Checked</td></tr></table></section>'
        )}

        @asynccontextmanager
        async def watch(source):
            yield []

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "report.html"
            source.write_text("<html>synthetic</html>", encoding="utf-8")
            browser = MagicMock()
            browser.new_page = AsyncMock(return_value=MagicMock())
            browser.close = AsyncMock()
            playwright_context = MagicMock()
            playwright_context.__aenter__ = AsyncMock()
            playwright_context.__aexit__ = AsyncMock(return_value=False)
            playwright_context.__aenter__.return_value.chromium.launch = AsyncMock(return_value=browser)
            process = Mock(pid=1234)
            parent = Mock(pid=1234)
            manager = TaskManager(SleepStudyAnalyzer().execute, root / "users")

            with patch("application.sleep_study.sys.platform", "win32"), \
                 patch("application.sleep_study._watch_explorers", watch), \
                 patch("application.sleep_study._running_avatars", return_value=[]), \
                 patch("application.sleep_study._executable", return_value=root / "avatar.exe"), \
                 patch("application.sleep_study.subprocess.Popen", return_value=process), \
                 patch("application.sleep_study.psutil.Process", return_value=parent), \
                 patch("application.sleep_study._track_processes", new_callable=AsyncMock), \
                 patch("application.sleep_study._finish_avatar", new_callable=AsyncMock), \
                 patch("application.sleep_study.async_playwright", return_value=playwright_context), \
                 patch("application.sleep_study._open_avatar_home", new_callable=AsyncMock), \
                 patch("application.sleep_study._analyze_page", new_callable=AsyncMock, return_value=raw):
                result_dir = root / "results"
                task = await manager.submit("mcp", "test", {
                    "source_path": str(source), "result_dir": str(result_dir),
                })
                await manager.running[task.task_id]
                self.assertEqual(task.status, "SUCCEEDED", task.error)
                async with Client(create_mcp_server(manager, SettingsStore(root / "settings.json"), root)) as client:
                    response = await client.call_tool("get_result", {"task_id": task.task_id})
                self.assertFalse(response.is_error)
                result = response.structured_content
                self.assertEqual(result["report"]["raw"], raw)
                self.assertEqual(result["text"], result["report"]["markdown"])
                self.assertIn("## Sleep Study report", result["text"])
                self.assertIn("| Session | Result |", result["text"])
                self.assertIn("<table>", result["report"]["html"])
                self.assertNotIn("<section", result["text"])
                self.assertEqual((result_dir / "analysis.md").read_text(encoding="utf-8"), result["text"])
                self.assertEqual((result_dir / "analysis.txt").read_text(encoding="utf-8"), result["text"])

    async def test_driver_analysis_failure_is_not_reported_as_success(self) -> None:
        response = Mock(ok=True)
        response.text = AsyncMock(return_value='data: {"type":"error","content":"failed"}\n\n')
        with self.assertRaisesRegex(RuntimeError, "failed"):
            await _point_result(response)
        response.text = AsyncMock(return_value='data: {"type":"step"}\n\n')
        with self.assertRaisesRegex(RuntimeError, "did not complete"):
            await _point_result(response)
        response.text = AsyncMock(return_value=(
            'data: {"type":"done","result":{"point":{"index":1,"status":"partial"}}}\n\n'
        ))
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            await _point_result(response)
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            await _point_result(response, report_only=True)

    async def test_mcp_accepts_extra_zip_without_primary(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "sleep.zip"
            source.write_bytes(sample_zip())
            settings = SettingsStore(root / "settings.json")
            candidate = settings_for_sleep()
            candidate["source_access"]["shared_roots"] = [str(root)]
            settings.update(candidate)
            captured = []

            async def handler(task, progress):
                captured.append(task.payload)
                return {"text": "synthetic", "files": []}

            manager = TaskManager(handler, root / "users")
            async with Client(create_mcp_server(manager, settings, root)) as client:
                missing = await client.call_tool("analyze_file", {"application_id": "sleep"})
                self.assertTrue(missing.is_error)
                response = await client.call_tool("analyze_file", {
                    "application_id": "sleep",
                    "file_fields": {"sleep_study_report": {"source_kind": "shared", "source_value": str(source)}},
                })
                self.assertFalse(response.is_error, str(response.content))
                running = tuple(manager.running.values())
                if running:
                    await asyncio.gather(*running)
                self.assertEqual(captured[0]["source_path"], "")
                self.assertEqual(captured[0]["source_name"], "sleep.zip")


class SleepStudyPageTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_driver_logs_preserves_checked_points_until_all_finish(self) -> None:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(channel="chrome", headless=True)
            try:
                page = await browser.new_page()
                selected = []
                point_calls = []
                html = """
                  <input id="sleepstudy-path-input"><button class="btn-browse">Browse</button>
                  <div id="chat-window"></div>
                  <script>
                  window.changes = 0;
                  window.loadReport = async () => {
                    await fetch('/set_log', {method:'POST'});
                    const plan = await (await fetch('/sleepstudy_plan', {method:'POST'})).json();
                    document.querySelector('#chat-window').innerHTML = plan.points.map(p =>
                      `<input type="checkbox" class="ss-check" data-index="${p.index}" ${p.index !== 3 ? 'checked' : ''}>`).join('')
                      + '<button class="ss-run">Analyse all</button>';
                    document.querySelectorAll('.ss-check').forEach(e => e.onchange = () => window.changes++);
                    document.querySelector('.ss-run').onclick = async () => {
                      const selected = [...document.querySelectorAll('.ss-check:checked')].map(e => Number(e.dataset.index));
                      await fetch('/sleepstudy_run_start', {method:'POST', body:JSON.stringify(selected)});
                      for (const index of selected) await (await fetch('/analyze_sleepstudy_point?index=' + index)).text();
                      const summary = await (await fetch('/sleepstudy_summary', {method:'POST'})).json();
                      document.querySelector('#chat-window').insertAdjacentHTML('beforeend',
                        '<div class="msg-row assistant"><div class="msg-bubble">' + summary.result.data + '</div></div>');
                    };
                  };
                  </script>
                """

                async def route_request(route):
                    from urllib.parse import parse_qs, urlsplit
                    parsed = urlsplit(route.request.url)
                    name = parsed.path.rstrip("/").rsplit("/", 1)[-1]
                    if not name:
                        await route.fulfill(content_type="text/html", body='<a href="/nw_analysis/">Network Experience</a>')
                    elif name == "nw_analysis":
                        await route.fulfill(content_type="text/html", body=html)
                    elif name == "set_log":
                        await route.fulfill(json={"success": True, "needs_ips": False})
                    elif name == "sleepstudy_plan":
                        await route.fulfill(json={"success": True, "points": [
                            {"index": 1, "driver_log_path": ""}, {"index": 2, "driver_log_path": ""},
                            {"index": 3, "driver_log_path": ""},
                        ]})
                    elif name == "sleepstudy_run_start":
                        selected.extend(json.loads(route.request.post_data))
                        await route.fulfill(json={"success": True, "conversation_id": "test-run"})
                    elif name == "analyze_sleepstudy_point":
                        index = int(parse_qs(parsed.query)["index"][0])
                        point_calls.append(index)
                        event = {"type": "done", "result": {"point": {"index": index, "status": "no_driver_log"}}}
                        await route.fulfill(content_type="text/event-stream", body="data: " + json.dumps(event) + "\n\n")
                    elif name == "sleepstudy_summary":
                        await route.fulfill(json={"success": True, "conversation_id": "test-run", "result": {
                            "type": "text", "data": (
                                '<section class="ss-report"><header class="ss-report-hero"><h2>Sleep Study report</h2></header>'
                                '<span class="ss-section-kicker">OVERALL FINDING</span>'
                                '<span class="ss-section-kicker">CROSS-CHECK</span><p>All points</p></section>')}})

                await page.route("**/*", route_request)
                await page.goto("http://avatar.test/")

                async def browse(test_page, source, pid):
                    await test_page.locator("#sleepstudy-path-input").fill(str(source))
                    await test_page.evaluate("() => { window.loadReport(); }")

                async def progress(value, message):
                    pass

                with patch("application.sleep_study._browse_report", browse), \
                     patch("application.sleep_study._STEP_DELAY_SECONDS", 0):
                    result = await asyncio.wait_for(_analyze_page(page, Path("report.html"), 1, progress), 10)
                self.assertEqual(selected, [1, 2])
                self.assertEqual(point_calls, [1, 2])
                self.assertEqual(await page.evaluate("window.changes"), 0)
                self.assertFalse(await page.locator('.ss-check[data-index="3"]').is_checked())
                self.assertIn("All points", result["data"])
            finally:
                await browser.close()

    async def test_report_waits_until_all_required_sections_are_visible(self) -> None:
        report = ('<section class="ss-report"><header class="ss-report-hero">'
                  '<h2>Sleep Study report</h2></header>'
                  '<span class="ss-section-kicker">OVERALL FINDING</span>'
                  '<span class="ss-section-kicker" style="visibility:hidden">CROSS-CHECK</span>'
                  '<p>Finding and comparison</p></section>')
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(channel="chrome", headless=True)
            try:
                page = await browser.new_page()
                await page.set_content('<div id="chat-window"><div class="msg-row assistant">'
                                       '<div class="msg-bubble">' + report + '</div></div></div>')
                task = asyncio.create_task(_wait_for_rendered_report(page, report, 0))
                try:
                    await asyncio.sleep(0.1)
                    self.assertFalse(task.done(), "A hidden CROSS-CHECK must not complete the task")
                    await page.locator(".ss-section-kicker").last.evaluate(
                        "element => { element.style.visibility = 'visible'; }"
                    )
                    await asyncio.wait_for(task, 5)
                finally:
                    if not task.done():
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
            finally:
                await browser.close()

    async def test_report_without_required_sections_is_not_complete(self) -> None:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(channel="chrome", headless=True)
            try:
                page = await browser.new_page()
                for missing in ("OVERALL FINDING", "CROSS-CHECK"):
                    parts = [
                        '<header class="ss-report-hero"><h2>Sleep Study report</h2></header>',
                        '<section class="ss-report-conclusion"><span class="ss-section-kicker">OVERALL FINDING</span><p>finding</p></section>',
                        '<section class="ss-report-section"><span class="ss-section-kicker">CROSS-CHECK</span><p>evidence</p></section>',
                    ]
                    report = '<section class="ss-report">' + ''.join(part for part in parts if missing not in part) + '</section>'
                    await page.set_content('<div id="chat-window"><div class="msg-row assistant"><div class="msg-bubble">'
                                           + report + '</div></div></div>')
                    with patch("application.sleep_study._REPORT_RENDER_TIMEOUT_MS", 250):
                        with self.assertRaises(RuntimeError, msg=f"Missing {missing} must not succeed"):
                            await _wait_for_rendered_report(page, report, 0)
            finally:
                await browser.close()

    async def test_report_render_timeout_is_five_minutes(self) -> None:
        page = Mock()
        page.evaluate = AsyncMock(return_value=[])
        page.wait_for_function = AsyncMock()
        await _wait_for_rendered_report(page, "<section></section>", 0)
        self.assertEqual(page.wait_for_function.await_args.kwargs["timeout"], 300000)

    async def test_old_or_different_report_does_not_count_as_current_result(self) -> None:
        old = ('<section class="ss-report"><header class="ss-report-hero">'
               '<h2>Sleep Study report</h2></header><p>Old result</p>'
               '<span class="ss-section-kicker">OVERALL FINDING</span>'
               '<span class="ss-section-kicker">CROSS-CHECK</span></section>')
        current = old.replace("Old result", "Current result")
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(channel="chrome", headless=True)
            try:
                page = await browser.new_page()
                await page.set_content(
                    '<div id="chat-window"><div class="msg-row assistant"><div class="msg-bubble">'
                    + old + '</div></div></div>'
                )
                with patch("application.sleep_study._REPORT_RENDER_TIMEOUT_MS", 250):
                    with self.assertRaisesRegex(RuntimeError, "did not appear"):
                        await _wait_for_rendered_report(page, current, 0)
                    with self.assertRaisesRegex(RuntimeError, "did not appear"):
                        await _wait_for_rendered_report(page, old, 1)
                await page.locator(".msg-bubble").evaluate(
                    "(element, html) => element.insertAdjacentHTML('beforeend', html)", current,
                )
                await _wait_for_rendered_report(page, current, 1)
            finally:
                await browser.close()

    async def test_full_page_flow_checks_only_points_with_driver_logs(self) -> None:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(channel="chrome", headless=True)
            try:
                page = await browser.new_page()
                selected = []
                homepage = '<a href="/nw_analysis/">Network Experience</a>'
                nw_page = """
                    <input id="sleepstudy-path-input"><button class="btn-browse">Browse for file</button>
                    <div id="chat-window"></div>
                    <script>
                    window.loadReport = async () => {
                      await fetch('/set_log', {method:'POST'});
                      const plan = await (await fetch('/sleepstudy_plan', {method:'POST'})).json();
                      document.querySelector('#chat-window').innerHTML = plan.points.map(p =>
                        `<input type="checkbox" class="ss-check" data-index="${p.index}" checked>`).join('')
                        + '<button class="ss-run">Analyse</button>';
                      document.querySelector('.ss-run').onclick = async () => {
                        const selected = [...document.querySelectorAll('.ss-check:checked')].map(e => Number(e.dataset.index));
                        await fetch('/sleepstudy_run_start', {method:'POST', body: JSON.stringify(selected)});
                        for (const index of selected) await (await fetch('/analyze_sleepstudy_point?index=' + index)).text();
                        const summary = await (await fetch('/sleepstudy_summary', {method:'POST'})).json();
                        await new Promise(resolve => window.showReport = resolve);
                        document.querySelector('#chat-window').insertAdjacentHTML('beforeend',
                          '<div class="msg-row assistant"><div class="msg-bubble">' + summary.result.data + '</div></div>');
                      };
                    };
                    </script>
                """

                async def route_request(route):
                    path = route.request.url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
                    if path == "avatar.test":
                        await route.fulfill(content_type="text/html", body=homepage)
                    elif path == "nw_analysis":
                        await route.fulfill(content_type="text/html", body=nw_page)
                    elif path == "set_log":
                        await route.fulfill(json={"success": True, "needs_ips": False})
                    elif path == "sleepstudy_plan":
                        await route.fulfill(json={"success": True, "points": [
                            {"index": 1, "driver_log_path": "wifi.log"},
                            {"index": 2, "driver_log_path": ""},
                        ]})
                    elif path == "sleepstudy_run_start":
                        selected.extend(json.loads(route.request.post_data))
                        await route.fulfill(json={"success": True, "conversation_id": "test-run"})
                    elif path == "analyze_sleepstudy_point":
                        event = {"type": "done", "result": {"point": {"index": 1, "status": "analyzed"}}}
                        await route.fulfill(content_type="text/event-stream", body="data: " + json.dumps(event) + "\n\n")
                    elif path == "sleepstudy_summary":
                        await route.fulfill(json={"success": True, "conversation_id": "test-run",
                                                  "result": {"type": "text", "data": (
                                                      '<section class="ss-report"><header class="ss-report-hero">'
                                                      '<h2>Sleep Study report</h2></header>'
                                                      '<span class="ss-section-kicker">OVERALL FINDING</span>'
                                                      '<span class="ss-section-kicker">CROSS-CHECK</span>'
                                                      '<p>Final analysis</p></section>')}})
                    else:
                        await route.fulfill(status=404)

                await page.route("**/*", route_request)
                await page.goto("http://avatar.test/")

                async def browse(test_page, source, pid):
                    await test_page.locator("#sleepstudy-path-input").fill(str(source))
                    await test_page.evaluate("() => { window.loadReport(); }")

                async def progress(value, message):
                    pass

                with patch("application.sleep_study._browse_report", browse), \
                     patch("application.sleep_study._STEP_DELAY_SECONDS", 0):
                    task = asyncio.create_task(_analyze_page(page, Path("report.html"), 1, progress))
                    try:
                        await page.wait_for_function("() => typeof window.showReport === 'function'", timeout=5000)
                        await asyncio.sleep(0.1)
                        self.assertFalse(task.done(), "Analysis returned before Sleep Study report appeared")
                        await page.evaluate("() => window.showReport()")
                        result = await asyncio.wait_for(task, 5)
                    finally:
                        if not task.done():
                            task.cancel()
                            await asyncio.gather(task, return_exceptions=True)
                self.assertEqual(selected, [1])
                self.assertIn("Final analysis", result["data"])
            finally:
                await browser.close()
