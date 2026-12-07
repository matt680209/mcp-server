from __future__ import annotations

import asyncio
import copy
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from mcp import Client

import web.server as server
from application.config import DEFAULT_SETTINGS, SettingsStore, validate_settings
from mcp_tools.mcp_server import create_mcp_server
from task_manager.manager import TaskManager
from tests.test_api import _test_mcp_session


def zip_bytes() -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("sample.txt", "synthetic")
    return output.getvalue()


def draft_settings() -> dict:
    settings = copy.deepcopy(DEFAULT_SETTINGS)
    settings["adapters"].append({
        "id": "future", "name": "Future", "kind": "unconfigured",
        "fields": [
            {"name": "extra1", "label": "First extra", "type": "zip", "required": True, "max_length": 1000},
            {"name": "extra2", "label": "Second extra", "type": "zip", "required": False, "max_length": 1000},
        ],
    })
    settings["applications"].append({**settings["applications"][0], "id": "future", "adapter": "future", "enabled": False})
    return settings


class ExtraZipConfigTests(unittest.TestCase):
    def test_limit_and_intelavatar_restriction(self) -> None:
        settings = validate_settings(draft_settings())
        self.assertEqual([field["type"] for field in settings["adapters"][1]["fields"]], ["zip", "zip"])
        third = {**settings["adapters"][1]["fields"][1], "name": "extra3"}
        settings["adapters"][1]["fields"].append(third)
        with self.assertRaisesRegex(ValueError, "at most two"):
            validate_settings(settings)
        settings = draft_settings()
        settings["adapters"][0]["fields"].append(settings["adapters"][1]["fields"][0])
        with self.assertRaisesRegex(ValueError, "does not support additional"):
            validate_settings(settings)


class ExtraZipWebTests(unittest.TestCase):
    def test_upload_validation_snapshot_and_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = SettingsStore(root / "settings.json")
            settings.update(draft_settings())
            settings.settings["applications"][1]["enabled"] = True
            captured = []
            async def handler(task, progress):
                captured.append(task.payload)
                return {"text": "ok", "files": []}
            manager = TaskManager(handler, root / "users")
            with patch.object(server, "SETTINGS", settings), patch.object(server, "MANAGER", manager), \
                 patch.object(server, "UPLOADS_ROOT", root / "uploads"), \
                 patch.object(server.MCP_SERVER.session_manager, "run", _test_mcp_session), TestClient(server.app) as client:
                data = {"application_id": "future", "fields_json": "{}"}
                def submit(extras):
                    return client.post("/api/tasks", data=data, files=[("upload", ("same.zip", zip_bytes()))] + extras)
                response = submit([])
                self.assertEqual(response.status_code, 422)
                self.assertIn("First extra is required", response.json()["detail"])
                response = submit([("file_field:extra1", ("bad.zip", b"not zip"))])
                self.assertEqual(response.status_code, 422)
                self.assertIn("valid ZIP", response.json()["detail"])
                response = submit([("file_field:extra1", ("archive.txt", zip_bytes()))])
                self.assertEqual(response.status_code, 422)
                self.assertIn(".zip extension", response.json()["detail"])
                response = submit([("file_field:unknown", ("bad.zip", zip_bytes()))])
                self.assertEqual(response.status_code, 422)
                response = submit([("file_field:extra1", ("same.zip", zip_bytes())), ("file_field:extra1", ("same.zip", zip_bytes()))])
                self.assertEqual(response.status_code, 422)
                self.assertEqual(list((root / "uploads").iterdir()), [])
                response = submit([("file_field:extra1", ("same.zip", zip_bytes())), ("file_field:extra2", ("same.zip", zip_bytes()))])
                self.assertEqual(response.status_code, 200, response.text)
                from tests.test_api import ApiFlowTests
                ApiFlowTests._wait_for_task(client, response.json()["task_id"])
                files = captured[0]["file_fields"]
                self.assertEqual(set(files), {"extra1", "extra2"})
                self.assertEqual(Path(files["extra1"]["path"]).read_bytes(), zip_bytes())
                self.assertNotEqual(files["extra1"]["path"], files["extra2"]["path"])
                self.assertNotEqual(files["extra1"]["path"], captured[0]["source_path"])
                with patch.dict("os.environ", {"MCP_ADMIN_PASSWORD": "test-password"}):
                    self.assertEqual(client.post("/api/admin/login", json={"password": "test-password"}).status_code, 200)
                    response = client.post("/api/admin/test", data=data, files=[
                        ("upload", ("primary.zip", zip_bytes())), ("file_field:extra1", ("required.zip", zip_bytes())),
                    ])
                    self.assertEqual(response.status_code, 200, response.text)
                    ApiFlowTests._wait_for_task(client, response.json()["task_id"])
                    self.assertEqual(set(captured[1]["file_fields"]), {"extra1"})


class ExtraZipMcpTests(unittest.IsolatedAsyncioTestCase):
    async def test_shared_extra_sources_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            allowed = root / "allowed"
            allowed.mkdir()
            source = allowed / "sample.zip"
            source.write_bytes(zip_bytes())
            invalid = allowed / "fake.zip"
            invalid.write_bytes(b"not zip")
            settings = SettingsStore(root / "settings.json")
            candidate = draft_settings()
            candidate["source_access"]["shared_roots"] = [str(allowed)]
            candidate["source_access"]["allowed_hosts"] = ["files.example.com"]
            settings.update(candidate)
            settings.settings["applications"][1]["enabled"] = True
            captured = []
            async def handler(task, progress):
                captured.append(task.payload)
                return {"text": "ok", "files": []}
            manager = TaskManager(handler, root / "users")
            async with Client(create_mcp_server(manager, settings, root)) as client:
                base = {"source_kind": "shared", "source_value": str(source), "application_id": "future"}
                missing = await client.call_tool("analyze_file", base)
                self.assertTrue(missing.is_error)
                bad = await client.call_tool("analyze_file", {**base, "file_fields": {"extra1": {"source_kind": "shared", "source_value": str(invalid)}}})
                self.assertTrue(bad.is_error)
                self.assertIn("valid ZIP", str(bad.content))
                outside = root / "outside.zip"
                outside.write_bytes(zip_bytes())
                denied = await client.call_tool("analyze_file", {**base, "file_fields": {"extra1": {"source_kind": "shared", "source_value": str(outside)}}})
                self.assertTrue(denied.is_error)
                self.assertIn("not allowed", str(denied.content))
                self.assertEqual(list((root / "uploads" / "mcp").iterdir()), [])
                response = await client.call_tool("analyze_file", {**base, "file_fields": {
                    "extra1": {"source_kind": "shared", "source_value": str(source)},
                    "extra2": {"source_kind": "shared", "source_value": str(source)},
                }})
                self.assertFalse(response.is_error, str(response.content))
                task_id = response.structured_content["task_id"]
                if task_id in manager.running:
                    await asyncio.wait_for(manager.running[task_id], timeout=2)
                self.assertEqual(set(captured[0]["file_fields"]), {"extra1", "extra2"})
                self.assertEqual(Path(captured[0]["file_fields"]["extra1"]["path"]).read_bytes(), zip_bytes())
                with patch("application.sources.socket.getaddrinfo", return_value=[(0, 0, 0, "", ("8.8.8.8", 443))]), \
                     patch("application.sources.urllib.request.build_opener") as opener:
                    opener.return_value.open.return_value = io.BytesIO(zip_bytes())
                    url = await client.call_tool("analyze_file", {**base, "file_fields": {
                        "extra1": {"source_kind": "url", "source_value": "https://files.example.com/extra.zip"},
                    }})
                    self.assertFalse(url.is_error, str(url.content))
                    task_id = url.structured_content["task_id"]
                    if task_id in manager.running:
                        await asyncio.wait_for(manager.running[task_id], timeout=2)
                    self.assertEqual(Path(captured[1]["file_fields"]["extra1"]["path"]).read_bytes(), zip_bytes())
                    rejected = await client.call_tool("analyze_file", {**base, "file_fields": {
                        "extra1": {"source_kind": "url", "source_value": "https://other.example.com/extra.zip"},
                    }})
                    self.assertTrue(rejected.is_error)
                    self.assertIn("not allowed", str(rejected.content))


if __name__ == "__main__":
    unittest.main()
