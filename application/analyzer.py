from __future__ import annotations

from typing import Any

from task_manager.manager import ProgressCallback, Task
from application.intelavatar import IntelAvatarAnalyzer
from application.sleep_study import SleepStudyAnalyzer


class ApplicationRouter:
    def __init__(self) -> None:
        self.adapters = {"intelavatar": IntelAvatarAnalyzer(), "sleep_study": SleepStudyAnalyzer()}

    def select_application(
        self,
        applications: list[dict[str, Any]],
        source_name: str,
        question: str,
        preferred_id: str | None = None,
    ) -> dict[str, Any]:
        enabled = [item for item in applications if item.get("enabled", True)]
        if preferred_id:
            selected = next((item for item in enabled if item.get("id") == preferred_id), None)
            if selected is None:
                raise ValueError("The selected application is unavailable.")
            return selected
        searchable = f"{source_name} {question}".casefold()
        return next(
            (
                item for item in enabled
                if any(term.casefold() in searchable for term in item.get("match_terms", []))
            ),
            next(iter(enabled), None),
        ) or _raise_no_application()

    async def execute(self, task: Task, progress: ProgressCallback) -> dict[str, Any]:
        applications = task.payload.get("applications", [])
        selected = self.select_application(
            applications,
            str(task.payload.get("source_name", "")),
            str(task.payload.get("fields", {}).get("question", "")),
            str(task.payload["application_id"]) if task.payload.get("application_id") else None,
        )
        adapter = self.adapters.get(task.payload.get("adapter_kind", selected.get("adapter", "")))
        if adapter is None:
            raise ValueError("The selected application adapter is not registered.")
        payload = dict(task.payload)
        payload["application_id"] = selected["id"]
        payload["application_name"] = selected["name"]
        routed_task = Task(**{**task.__dict__, "payload": payload})
        result = await adapter.execute(routed_task, progress)
        result["application_id"] = selected["id"]
        result["application_name"] = selected["name"]
        return result


def _raise_no_application() -> dict[str, Any]:
    raise ValueError("No enabled application is configured.")
