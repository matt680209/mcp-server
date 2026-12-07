from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit

import psutil
from playwright.async_api import async_playwright

from application.intelavatar import (
    _executable, _finish_avatar, _open_avatar_home, _running_avatars,
    _track_processes, _watch_explorers,
)
from application.sleep_study import _analyze_page


@unittest.skipUnless(
    sys.platform == "win32" and os.getenv("MCP_TEST_SLEEP_STUDY_DESKTOP") == "1",
    "Requires an interactive Windows desktop and explicit opt-in.",
)
class SleepStudyDesktopTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_navigation_and_picker_with_mocked_analysis(self) -> None:
        if _running_avatars():
            self.fail("IntelAvatar is already running; close it before the desktop test.")
        with tempfile.TemporaryDirectory(prefix="mcp-sleep-desktop-") as folder:
            real_source = os.getenv("MCP_TEST_SLEEP_STUDY_REPORT")
            if real_source:
                source = Path(real_source).resolve(strict=True)
                sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "MCP_tool" / "IntelAvatar" / "_internal"))
                from services import sleepstudy_pipeline
                plan = sleepstudy_pipeline.plan(str(source), search_root=str(source))
            else:
                source = Path(folder) / "sleepstudy.html"
                source.write_text("<html><body>Synthetic test report</body></html>", encoding="utf-8")
                point = {"device": "wifi", "device_label": "Wi-Fi", "session_id": 1,
                         "window_start": "2026-01-01 10:00", "window_end": "2026-01-01 11:00",
                         "sw_drip_pct": 20, "html_verdict": "", "driver_log_files": []}
                plan = {"points": [
                    {**point, "index": 1, "driver_log_path": str(source.parent / "wifi.log")},
                    {**point, "index": 2, "driver_log_path": ""},
                ], "criteria": {}, "total_sessions": 2, "qualifying_count": 2}
            executable = _executable()
            process = subprocess.Popen(
                [str(executable)], cwd=str(executable.parent),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            parent = psutil.Process(process.pid)
            targets = {parent.pid: parent}
            tracker = asyncio.create_task(_track_processes(parent, targets))
            try:
                async with async_playwright() as playwright:
                    browser = await playwright.chromium.launch(channel="chrome", headless=False)
                    try:
                        page = await browser.new_page()
                        page.set_default_timeout(10000)
                        await page.add_init_script("window.marked = {parse: (text) => text};")
                        diagnostics: list[str] = []
                        selections: list[int] = []
                        page.on("pageerror", lambda error: diagnostics.append(str(error)))
                        page.on("console", lambda message: diagnostics.append(message.text) if message.type == "error" else None)
                        async with _watch_explorers(source) as warnings:
                            await _open_avatar_home(page, parent)

                            async def route_request(route):
                                request = route.request
                                parsed = urlsplit(request.url)
                                if parsed.hostname not in {"127.0.0.1", "localhost"}:
                                    await route.abort()
                                    return
                                endpoint = parsed.path.rstrip("/").rsplit("/", 1)[-1]
                                if request.method == "POST":
                                    diagnostics.append(f"POST {parsed.path}")
                                if request.method == "POST" and endpoint == "set_log":
                                    await route.fulfill(json={"success": True, "needs_ips": False})
                                elif request.method == "POST" and endpoint == "sleepstudy_plan":
                                    await route.fulfill(json={"success": True, **plan})
                                elif request.method == "POST" and endpoint == "sleepstudy_run_start":
                                    selections.extend(json.loads(request.post_data)["selected"])
                                    await route.fulfill(json={"success": True, "conversation_id": "synthetic"})
                                elif request.method == "POST" and endpoint == "analyze_sleepstudy_point":
                                    index = json.loads(request.post_data)["index"]
                                    point = next(p for p in plan["points"] if p["index"] == index)
                                    status = "analyzed" if point.get("driver_log_path") else "no_driver_log"
                                    event = {"type": "done", "result": {"type": "text", "data": "Synthetic",
                                             "point": {"index": index, "status": status, "session_id": 1}}}
                                    await route.fulfill(content_type="text/event-stream",
                                                        body="data: " + json.dumps(event) + "\n\n")
                                elif request.method == "POST" and endpoint == "sleepstudy_summary":
                                    await route.fulfill(json={"success": True, "conversation_id": "synthetic",
                                                              "user_message": "Synthetic", "result": {
                                                                  "type": "text", "data": (
                                                                      '<section class="ss-report"><header class="ss-report-hero">'
                                                                      '<h2>Sleep Study report</h2></header>'
                                                                      '<span class="ss-section-kicker">OVERALL FINDING</span>'
                                                                      '<span class="ss-section-kicker">CROSS-CHECK</span>'
                                                                      '<p>Synthetic report</p></section>')}})
                                elif request.method == "POST":
                                    await route.abort()
                                else:
                                    await route.continue_()

                            await page.route("**/*", route_request)

                            async def progress(value, message):
                                pass

                            try:
                                result = await asyncio.wait_for(_analyze_page(page, source, process.pid, progress), 120)
                            except Exception as exc:
                                self.fail(f"{exc}\nBrowser errors: {diagnostics}")
                            self.assertIn("Synthetic report", result["data"])
                            has_driver_logs = any(p.get("driver_log_path") for p in plan["points"])
                            self.assertEqual(selections, [
                                p["index"] for p in plan["points"]
                                if (bool(p.get("driver_log_path")) if has_driver_logs
                                    else p.get("analyse_default") is not False)
                            ])
                        self.assertEqual(warnings, [])
                    finally:
                        await browser.close()
            finally:
                tracker.cancel()
                try:
                    await tracker
                except asyncio.CancelledError:
                    pass
                finally:
                    await _finish_avatar(process, targets, None)
