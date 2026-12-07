from __future__ import annotations

import hmac
import copy
import os
import secrets
import shutil
import tempfile
from pathlib import Path
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from application.analyzer import ApplicationRouter
from application.config import SettingsStore
from application.fields import adapter_for, validate_fields, validate_file_fields
from application.sources import SourceError, acquire_source, validate_zip_file
from task_manager.manager import TaskLimitError, TaskManager, TaskNotFoundError


def create_mcp_server(
    manager: TaskManager,
    settings: SettingsStore,
    data_root: Path,
    router: ApplicationRouter | None = None,
) -> MCPServer:
    server = MCPServer("MCP Project Analyzer")
    application_router = router or ApplicationRouter()
    mcp_uploads = data_root / "uploads" / "mcp"
    mcp_uploads.mkdir(parents=True, exist_ok=True)

    async def submit_text_task(
        kind: str,
        log_text: str,
        question: str,
        time_value: str,
        application_id: str | None = None,
    ) -> dict[str, Any]:
        configured_apps = settings.settings["applications"]
        try:
            selected = application_router.select_application(configured_apps, "mcp-input.txt", question, application_id)
            adapter = adapter_for(settings.settings, selected)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        if adapter["kind"] == "intelavatar":
            raise ToolError("IntelAvatar requires a ZIP file; use analyze_file instead of text input.")
        raise ToolError(f"Adapter type {adapter['kind']} does not support text input.")

    @server.tool()
    async def list_applications() -> dict[str, Any]:
        """List enabled applications and their adapter-specific input field definitions."""
        return {"applications": [
            {"id": app["id"], "name": app["name"], "adapter": app["adapter"],
             "fields": adapter_for(settings.settings, app)["fields"]}
            for app in settings.settings["applications"] if app["enabled"]
        ]}

    @server.tool()
    async def analyze_log(log_text: str, question: str = "", time_value: str = "") -> dict[str, Any]:
        """Submit log text and a question for asynchronous analysis. Returns a task ID."""
        return await submit_text_task("analyze_log", log_text, question, time_value)

    @server.tool()
    async def analyze_file(
        application_id: str,
        source_kind: str = "",
        source_value: str = "",
        question: str | None = None,
        time_value: str | None = None,
        fields: dict[str, str] | None = None,
        file_fields: dict[str, dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        """Submit a file and optional ZIP fields. Each file_fields entry has source_kind and source_value."""
        if not application_id:
            raise ToolError("Select an enabled application.")
        applications = settings.settings["applications"]
        try:
            supplied = dict(fields or {})
            for name, value in (("question", question), ("time", time_value)):
                if value is not None:
                    if name in supplied and supplied[name] != value:
                        raise ValueError(f"Conflicting values for {name}.")
                    supplied[name] = value
            selected = application_router.select_application(applications, "", supplied.get("question", ""), application_id)
            adapter = adapter_for(settings.settings, selected)
            has_primary = bool(source_kind or source_value)
            if has_primary and (source_kind not in {"url", "shared"} or not source_value.strip()):
                raise ValueError("File source requires source_kind (url or shared) and source_value.")
            if not has_primary and adapter["kind"] != "sleep_study":
                raise ValueError("A primary file source is required.")
            validated = validate_fields(supplied, adapter["fields"])
            file_sources = file_fields if file_fields is not None else {}
            validate_file_fields(file_sources, adapter["fields"])
            for name, file_source in file_sources.items():
                if set(file_source) != {"source_kind", "source_value"} or file_source["source_kind"] not in {"url", "shared"} or not file_source["source_value"].strip():
                    raise ValueError(f"File field {name} requires source_kind (url or shared) and source_value.")
            if not has_primary and "sleep_study_report" not in file_sources:
                raise ValueError("Provide a Sleep Study HTML file or ZIP archive.")
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        source_dir = mcp_uploads / secrets.token_hex(12)
        source_dir.mkdir(parents=True, exist_ok=False)
        try:
            source_path = None
            source_name = ""
            if has_primary:
                source_path, source_name = await acquire_source(
                    source_kind, source_value, source_dir,
                    settings.settings["source_access"]["allowed_hosts"],
                    settings.settings["source_access"]["shared_roots"],
                )
            extra_files = {}
            extra_dir = Path(tempfile.mkdtemp(prefix="files-", dir=source_dir)) if file_sources else source_dir
            for index, (name, file_source) in enumerate(file_sources.items()):
                destination, filename = await acquire_source(
                    file_source["source_kind"], file_source["source_value"], extra_dir / str(index),
                    settings.settings["source_access"]["allowed_hosts"], settings.settings["source_access"]["shared_roots"],
                )
                definition = next(item for item in adapter["fields"] if item["name"] == name)
                validate_zip_file(destination, filename, definition["label"])
                extra_files[name] = {"path": str(destination), "name": filename}
            if not source_path:
                source_name = extra_files["sleep_study_report"]["name"]
            task = await manager.submit(
                "mcp",
                "analyze_log",
                {
                    "source_path": str(source_path) if source_path else "",
                    "source_name": source_name,
                    "fields": validated,
                    "file_fields": extra_files,
                    "applications": [copy.deepcopy(selected)],
                    "application_id": selected["id"],
                    "application_adapter": adapter["kind"],
                    "adapter_kind": adapter["kind"],
                    "adapter_snapshot": copy.deepcopy(adapter),
                    "result_dir": str(data_root / "results" / "{task_id}"),
                },
                selected["timeout_seconds"],
            )
        except (SourceError, TaskLimitError) as exc:
            shutil.rmtree(source_dir)
            raise ToolError(str(exc)) from exc
        except OSError as exc:
            shutil.rmtree(source_dir)
            raise ToolError(f"Unable to read or store the selected file: {exc}") from exc
        except Exception:
            if source_dir.exists():
                shutil.rmtree(source_dir)
            raise
        return {"task_id": task.task_id, "status": task.status, "message": task.message}

    @server.tool()
    async def run_test(
        admin_password: str,
        application_id: str,
        log_text: str,
        question: str = "Administrator test",
        time_value: str = "",
    ) -> dict[str, Any]:
        """Run an administrator-only test through the same analysis task pipeline."""
        expected = os.getenv("MCP_ADMIN_PASSWORD", "")
        if not expected or not hmac.compare_digest(admin_password, expected):
            raise ValueError("Administrator authentication failed.")
        return await submit_text_task("run_test", log_text, question, time_value, application_id)

    @server.tool()
    async def get_task_status(task_id: str) -> dict[str, Any]:
        """Get the status and progress of an MCP-submitted task."""
        try:
            task = manager.get(task_id, "mcp")
        except TaskNotFoundError as exc:
            raise ToolError("Task not found.") from exc
        return manager._public(task)

    @server.tool()
    async def get_result(task_id: str) -> dict[str, Any]:
        """Get the completed result of an MCP-submitted task."""
        try:
            task = manager.get(task_id, "mcp")
            manager.get_result(task_id, "mcp")
        except TaskNotFoundError as exc:
            raise ToolError(str(exc)) from exc
        except TaskLimitError as exc:
            raise ToolError(f"{task.status}: {task.error or task.message}") from exc
        return manager._public(task)["result"] or {}

    return server
