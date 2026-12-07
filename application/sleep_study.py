from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psutil
from playwright.async_api import Page, Response, Route, TimeoutError as PlaywrightTimeoutError, async_playwright

from application.intelavatar import (
    _AVATAR_LOCK, _executable, _finish_avatar, _open_avatar_home, _running_avatars,
    _skip_case, _track_processes, _watch_explorers,
)
from application.report import build_sleep_study_report, save_report
from application.sleep_study_input import prepare_sleep_study_input
from task_manager.manager import ProgressCallback, Task


_REPORT_RENDER_TIMEOUT_MS = 300000
_STEP_DELAY_SECONDS = 2


def _input_source(payload: dict[str, Any]) -> Path:
    primary = payload.get("source_path")
    if primary:
        source = Path(primary)
        if source.suffix.casefold() not in {".html", ".htm", ".zip"}:
            raise ValueError("The primary Sleep Study file must be HTML or ZIP.")
        return source
    files = payload.get("file_fields", {})
    report = files.get("sleep_study_report")
    if not isinstance(report, dict) or not report.get("path"):
        raise ValueError("Provide a Sleep Study HTML file or ZIP archive.")
    return Path(report["path"])


async def _browse_report(page: Page, source: Path, avatar_pid: int) -> None:
    env = os.environ.copy()
    env["MCP_AVATAR_INPUT_FILE"] = str(source)
    env["MCP_AVATAR_PID"] = str(avatar_pid)
    env["MCP_AVATAR_DIALOG_TITLE"] = "Select log file"
    helper = subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
         str(Path(__file__).with_name("select_file.ps1"))],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    try:
        await page.bring_to_front()
        await asyncio.sleep(_STEP_DELAY_SECONDS)
        await page.locator('#sleepstudy-path-input + .btn-browse').click(no_wait_after=True)
        while helper.poll() is None:
            await asyncio.sleep(0.2)
        _, error = helper.communicate()
        if helper.returncode:
            raise RuntimeError(f"Sleep Study file picker failed: {error.decode(errors='replace').strip()}")
    finally:
        if helper.poll() is None:
            helper.terminate()
            await asyncio.to_thread(helper.wait)
    await page.wait_for_function(
        "() => Boolean(document.querySelector('#sleepstudy-path-input')?.value)", timeout=15000,
    )
    selected = await page.locator("#sleepstudy-path-input").input_value()
    if os.path.normcase(os.path.normpath(selected)) != os.path.normcase(os.path.normpath(str(source))):
        raise RuntimeError("Sleep Study selected a different file than the requested report.")


def _response_name(response: Response) -> str:
    return urlsplit(response.url).path.rstrip("/").rsplit("/", 1)[-1]


async def _json_result(response: Response, action: str) -> dict[str, Any]:
    try:
        data = await response.json()
    except (ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Sleep Study {action} returned invalid JSON.") from exc
    if not response.ok or not isinstance(data, dict) or not data.get("success"):
        detail = data.get("error", response.status) if isinstance(data, dict) else response.status
        raise RuntimeError(f"Sleep Study {action} failed: {detail}")
    return data


async def _point_result(response: Response, *, report_only: bool = False) -> int:
    if not response.ok:
        raise RuntimeError(f"Sleep Study driver analysis failed: HTTP {response.status}.")
    events = []
    for line in (await response.text()).splitlines():
        if line.startswith("data:"):
            try:
                events.append(json.loads(line[5:].strip()))
            except json.JSONDecodeError as exc:
                raise RuntimeError("Sleep Study driver analysis returned invalid events.") from exc
    errors = [event for event in events if event.get("type") == "error"]
    if errors:
        raise RuntimeError(f"Sleep Study driver analysis failed: {errors[-1].get('content', 'unknown error')}")
    completed = [event for event in events if event.get("type") == "done"]
    if len(completed) != 1:
        raise RuntimeError("Sleep Study driver analysis did not complete.")
    point = completed[0].get("result", {}).get("point", {})
    expected_status = "no_driver_log" if report_only else "analyzed"
    if point.get("status") != expected_status or not isinstance(point.get("index"), int):
        raise RuntimeError(f"Sleep Study driver analysis was incomplete: {point.get('message', point.get('status'))}")
    return point["index"]


async def _wait_for_rendered_report(page: Page, html: str, previous_count: int) -> None:
    missing = await page.evaluate(
        """html => {
            const template = document.createElement('template');
            template.innerHTML = html;
            const report = template.content.querySelector('section.ss-report');
            const header = report?.querySelector('.ss-report-hero h2');
            const labels = Array.from(report?.querySelectorAll('.ss-section-kicker') || [])
                .map(el => el.textContent.trim());
            return [
                ...(header?.textContent.trim() === 'Sleep Study report' ? [] : ['Sleep Study report']),
                ...(labels.includes('OVERALL FINDING') ? [] : ['OVERALL FINDING']),
                ...(labels.includes('CROSS-CHECK') ? [] : ['CROSS-CHECK'])
            ];
        }""",
        html,
    )
    if missing:
        raise RuntimeError(f"Sleep Study summary is incomplete; missing: {', '.join(missing)}.")
    try:
        await page.wait_for_function(
            """({html, previousCount}) => {
                const template = document.createElement('template');
                template.innerHTML = html;
                const expected = template.content.querySelector('section.ss-report');
                const heading = expected?.querySelector('.ss-report-hero h2');
                if (!expected || heading?.textContent.trim() !== 'Sleep Study report') {
                    throw new Error('Sleep Study summary is not a report');
                }
                const normalize = text => text.replace(/\\s+/g, ' ').trim();
                const expectedText = normalize(expected.textContent);
                const reports = document.querySelectorAll(
                    '#chat-window .msg-row.assistant .msg-bubble section.ss-report'
                );
                const visible = el => el && el.getClientRects().length > 0
                    && getComputedStyle(el).visibility === 'visible';
                return Array.from(reports).slice(previousCount).some(report => {
                    const title = report.querySelector('.ss-report-hero h2');
                    const labels = Array.from(report.querySelectorAll('.ss-section-kicker'));
                    return visible(report) && visible(title)
                        && title.textContent.trim() === 'Sleep Study report'
                        && ['OVERALL FINDING', 'CROSS-CHECK'].every(label =>
                            labels.some(el => el.textContent.trim() === label && visible(el)))
                        && normalize(report.textContent) === expectedText;
                });
            }""",
            arg={"html": html, "previousCount": previous_count},
            timeout=_REPORT_RENDER_TIMEOUT_MS,
        )
    except PlaywrightTimeoutError as exc:
        raise RuntimeError("Sleep Study report did not appear on the analysis page.") from exc


async def _analyze_page(page: Page, source: Path, avatar_pid: int, progress: ProgressCallback) -> dict[str, Any]:
    responses: asyncio.Queue[Response] = asyncio.Queue()
    tracked = {"set_log", "sleepstudy_plan", "sleepstudy_run_start", "analyze_sleepstudy_point", "sleepstudy_summary"}

    def observe(response: Response) -> None:
        if _response_name(response) in tracked:
            responses.put_nowait(response)

    page.on("response", observe)
    await page.locator('a[href="/nw_analysis/"]').click()
    await page.locator("#sleepstudy-path-input").wait_for(state="visible", timeout=60000)

    async def pace_analysis(route: Route) -> None:
        if route.request.method == "POST" and urlsplit(route.request.url).path.rstrip("/").rsplit("/", 1)[-1] in tracked:
            await asyncio.sleep(_STEP_DELAY_SECONDS)
        await route.fallback()

    await page.route("**/nw_analysis/**", pace_analysis)
    await progress(15, "Selecting the Sleep Study report")
    await _browse_report(page, source, avatar_pid)
    await asyncio.sleep(_STEP_DELAY_SECONDS)

    loaded = await responses.get()
    if _response_name(loaded) != "set_log":
        raise RuntimeError("Sleep Study returned an unexpected response while loading.")
    load_data = await _json_result(loaded, "report loading")
    if load_data.get("needs_ips"):
        await _skip_case(page, delay_seconds=_STEP_DELAY_SECONDS)
    planned = await responses.get()
    if _response_name(planned) != "sleepstudy_plan":
        raise RuntimeError("Sleep Study returned an unexpected response while planning.")
    plan = await _json_result(planned, "planning")
    points = plan.get("points")
    if not isinstance(points, list):
        raise RuntimeError("Sleep Study returned an invalid time point list.")

    selected: set[int] = set()
    has_driver_logs = any(isinstance(point, dict) and point.get("driver_log_path") for point in points)
    for point in points:
        if not isinstance(point, dict) or not isinstance(point.get("index"), int):
            raise RuntimeError("Sleep Study returned an invalid time point.")
        index = point["index"]
        checkbox = page.locator(f'.ss-check[data-index="{index}"]')
        await checkbox.wait_for(state="visible", timeout=30000)
        if has_driver_logs:
            await asyncio.sleep(_STEP_DELAY_SECONDS)
            if point.get("driver_log_path"):
                await checkbox.check()
            else:
                await checkbox.uncheck()
        if await checkbox.is_checked():
            selected.add(index)
    await progress(35, "Running Sleep Study analysis")
    previous_reports = await page.locator(
        "#chat-window .msg-row.assistant .msg-bubble section.ss-report"
    ).count()
    await asyncio.sleep(_STEP_DELAY_SECONDS)
    await page.locator("#chat-window .ss-run").last.click()

    started = False
    conversation_id = ""
    completed: set[int] = set()
    while True:
        response = await responses.get()
        name = _response_name(response)
        if name == "sleepstudy_run_start":
            start = await _json_result(response, "analysis start")
            conversation_id = start.get("conversation_id")
            if not isinstance(conversation_id, str) or not conversation_id:
                raise RuntimeError("Sleep Study analysis did not create a conversation.")
            started = True
        elif name == "analyze_sleepstudy_point":
            index = await _point_result(response, report_only=not has_driver_logs)
            if index not in selected or index in completed:
                raise RuntimeError("Sleep Study returned an unexpected driver analysis result.")
            completed.add(index)
        elif name == "sleepstudy_summary":
            summary = await _json_result(response, "summary")
            if not started or completed != selected:
                raise RuntimeError("Sleep Study did not complete every selected driver analysis.")
            if summary.get("conversation_id") != conversation_id:
                raise RuntimeError("Sleep Study summary belongs to a different conversation.")
            result = summary.get("result")
            if not isinstance(result, dict) or result.get("type") != "text" or not isinstance(result.get("data"), str) or not result["data"].strip():
                raise RuntimeError("Sleep Study returned an empty or invalid final report.")
            await progress(90, "Waiting for the Sleep Study report to appear")
            await _wait_for_rendered_report(page, result["data"], previous_reports)
            await asyncio.sleep(_STEP_DELAY_SECONDS)
            return result
        else:
            raise RuntimeError(f"Sleep Study returned an unexpected response during analysis: {name}.")


class SleepStudyAnalyzer:
    async def execute(self, task: Task, progress: ProgressCallback) -> dict[str, Any]:
        if sys.platform != "win32":
            raise RuntimeError("Sleep Study requires Windows and an interactive desktop.")
        original = _input_source(task.payload).resolve(strict=True)
        with tempfile.TemporaryDirectory(prefix="sleep-study-", dir=original.parent) as folder:
            extracting = asyncio.create_task(
                asyncio.to_thread(prepare_sleep_study_input, original, Path(folder) / "files")
            )
            try:
                source = await asyncio.shield(extracting)
            except asyncio.CancelledError:
                await extracting
                raise
            await progress(1, "Waiting for exclusive access to IntelAvatar")
            async with _AVATAR_LOCK, _watch_explorers(source) as warnings:
                if _running_avatars():
                    raise RuntimeError("IntelAvatar is already running. Close it before starting this task.")
                executable = _executable()
                process = subprocess.Popen(
                    [str(executable)], cwd=str(executable.parent),
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                parent = psutil.Process(process.pid)
                targets = {parent.pid: parent}
                tracker = asyncio.create_task(_track_processes(parent, targets))
                completed: dict[str, Any] | None = None
                try:
                    await progress(5, "Starting IntelAvatar")
                    async with async_playwright() as playwright:
                        browser = await playwright.chromium.launch(channel="chrome", headless=False)
                        try:
                            page = await browser.new_page()
                            await _open_avatar_home(page, parent)
                            result = await _analyze_page(page, source, process.pid, progress)
                            report = build_sleep_study_report(result)
                            text = report["markdown"]
                            files = await asyncio.to_thread(save_report, Path(task.payload["result_dir"]), text, report)
                            completed = {"text": text, "report": report, "files": files, "warnings": warnings}
                            await progress(95, "Saving Sleep Study analysis")
                            return completed
                        finally:
                            await browser.close()
                finally:
                    tracker.cancel()
                    try:
                        await tracker
                    except asyncio.CancelledError:
                        pass
                    finally:
                        await _finish_avatar(process, targets, completed)
