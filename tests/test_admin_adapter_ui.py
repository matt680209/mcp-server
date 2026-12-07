from __future__ import annotations

import copy
import os
import shutil
import unittest
from pathlib import Path

from playwright.sync_api import sync_playwright

from application.config import DEFAULT_SETTINGS, validate_settings


WEB_ROOT = Path(__file__).resolve().parents[1] / "web"


def chrome_available() -> bool:
    if shutil.which("google-chrome") or shutil.which("google-chrome-stable"):
        return True
    for key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        root = os.environ.get(key)
        if root and (Path(root) / "Google" / "Chrome" / "Application" / "chrome.exe").is_file():
            return True
    return False


@unittest.skipUnless(chrome_available(), "Google Chrome is required for administrator UI tests.")
class AdminAdapterUiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = copy.deepcopy(DEFAULT_SETTINGS)
        self.settings["adapters"].append({"id": "sleep", "name": "Sleep Study", "kind": "unconfigured", "fields": []})
        self.settings["applications"].append({
            **self.settings["applications"][0], "id": "sleep", "name": "Sleep Study", "adapter": "sleep", "enabled": False,
        })
        self.saved = []
        self.requests = []
        self.errors = []
        self.playwright = sync_playwright().start()
        self.browser = self.playwright.chromium.launch(channel="chrome", headless=True)
        self.page = self.browser.new_page()
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.route("**/*", self._route)
        self.page.goto("http://admin.test/admin")
        self.page.locator("#settings-view:not([hidden])").wait_for()

    def tearDown(self) -> None:
        self.browser.close()
        self.playwright.stop()
        self.assertEqual(self.errors, [])

    def _route(self, route) -> None:
        path = route.request.url.split("admin.test", 1)[-1]
        if path == "/admin":
            route.fulfill(content_type="text/html", body=(WEB_ROOT / "admin.html").read_text(encoding="utf-8"))
        elif path == "/":
            route.fulfill(content_type="text/html", body=(WEB_ROOT / "index.html").read_text(encoding="utf-8"))
        elif path in ("/admin.js", "/app.js", "/style.css"):
            route.fulfill(content_type="text/javascript" if path.endswith(".js") else "text/css",
                          body=(WEB_ROOT / path[1:]).read_text(encoding="utf-8"))
        elif path == "/api/session":
            route.fulfill(json={"session": "ready"})
        elif path == "/api/form-config":
            route.fulfill(json={"applications": [
                {"id": app["id"], "name": app["name"], "enabled": app["enabled"], "fields": next(
                    adapter["fields"] for adapter in self.settings["adapters"] if adapter["id"] == app["adapter"])}
                for app in self.settings["applications"] if app["enabled"] or any(
                    adapter["id"] == app["adapter"] and adapter["kind"] == "unconfigured" for adapter in self.settings["adapters"])
            ]})
        elif path == "/api/tasks" and route.request.method == "GET":
            route.fulfill(json=[])
        elif path in ("/api/tasks", "/api/admin/test") and route.request.method == "POST":
            self.requests.append(route.request.post_data_buffer)
            route.fulfill(status=422, json={"detail": "Synthetic test response"})
        elif path == "/api/admin/status":
            route.fulfill(json={"authenticated": True, "password_configured": True})
        elif path == "/api/admin/settings":
            if route.request.method == "PUT":
                self.settings = validate_settings(route.request.post_data_json)
                self.saved.append(copy.deepcopy(self.settings))
                route.fulfill(json={"settings": self.settings, "restart_required": False})
            else:
                route.fulfill(json={"settings": self.settings})
        else:
            route.fulfill(status=404, body="")

    def _select(self, text: str) -> None:
        self.page.locator("#adapter-select").select_option(label=text)

    def test_saved_sleep_fields_are_previewed_and_cannot_submit(self) -> None:
        self._select("Sleep Study (sleep)")
        sleep = self.page.locator(".adapter-row").nth(1)
        sleep.get_by_role("button", name="Add input field").click()
        sleep.locator('.field-row [data-key="name"]').fill("subject")
        sleep.locator('.field-row [data-key="label"]').fill("Subject")
        self.page.get_by_role("button", name="Save settings").click()
        self.assertEqual(self.saved[0]["adapters"][1]["fields"][0]["name"], "subject")
        self.page.goto("http://admin.test/")
        self.page.locator("#application-id:not([disabled])").wait_for()
        self.page.locator("#application-id").select_option("sleep")
        self.assertEqual(self.page.locator('#dynamic-fields input[name="subject"]').count(), 1)
        self.assertTrue(self.page.locator("#submit-task").is_disabled())
        self.assertTrue(self.page.locator("#application-preview").is_visible())
        self.page.locator("#application-id").select_option("intelavatar")
        self.assertFalse(self.page.locator("#submit-task").is_disabled())
        self.assertFalse(self.page.locator("#application-preview").is_visible())
        self.assertEqual(self.requests, [])

    def test_existing_adapter_display_name_is_saved_and_assignment_preserved(self) -> None:
        self._select("Sleep Study (sleep)")
        sleep = self.page.locator(".adapter-row").nth(1)
        self.assertTrue(sleep.locator('[data-key="id"]').get_attribute("readonly") is not None)
        sleep.get_by_label("Adapter display name").fill("Sleep Analysis")
        application = self.page.locator(".app-row").nth(1).locator('select[data-key="adapter"]')
        self.assertEqual(application.input_value(), "sleep")
        self.assertEqual(application.locator("option:checked").inner_text(), "Sleep Analysis")
        self._select("IntelAvatar (intelavatar)")
        self._select("Sleep Analysis (sleep)")
        self.assertEqual(sleep.get_by_label("Adapter display name").input_value(), "Sleep Analysis")
        self.page.get_by_role("button", name="Save settings").click()
        self.assertEqual(self.saved[0]["adapters"][1]["name"], "Sleep Analysis")
        self.assertEqual(self.saved[0]["adapters"][1]["id"], "sleep")
        self.assertEqual(self.saved[0]["applications"][1]["adapter"], "sleep")
        self.page.reload()
        self.page.locator("#settings-view:not([hidden])").wait_for()
        self._select("Sleep Analysis (sleep)")
        self.assertEqual(self.page.locator(".adapter-row").nth(1).get_by_label("Adapter display name").input_value(), "Sleep Analysis")
        self.assertEqual(self.page.locator(".app-row").nth(1).locator('select[data-key="adapter"]').input_value(), "sleep")

    def test_switch_create_update_reference_and_save_all_drafts(self) -> None:
        rows = self.page.locator(".adapter-row")
        avatar, sleep = rows.nth(0), rows.nth(1)
        self.assertTrue(avatar.is_visible())
        self.assertFalse(sleep.is_visible())
        avatar.locator('.field-row [data-key="label"]').first.fill("Edited time")
        self._select("Sleep Study (sleep)")
        sleep.get_by_role("button", name="Add input field").click()
        sleep.locator('.field-row [data-key="name"]').fill("subject")
        sleep.locator('.field-row [data-key="label"]').fill("Subject")
        self._select("IntelAvatar (intelavatar)")
        self.assertEqual(avatar.locator('.field-row [data-key="label"]').first.input_value(), "Edited time")
        self._select("＋ Add new adapter")
        new = rows.nth(2)
        new.locator('[data-key="id"]').fill("draft")
        new.locator('[data-key="name"]').fill("Draft")
        application = self.page.locator(".app-row").nth(1).locator('select[data-key="adapter"]')
        application.select_option("draft")
        new.locator('[data-key="id"]').fill("draft2")
        self.assertEqual(application.input_value(), "draft2")
        new.get_by_role("button", name="Remove adapter").click()
        self.assertEqual(rows.count(), 3)
        self.assertIn("used by", self.page.locator("#settings-message").inner_text())
        self.page.get_by_role("button", name="Save settings").click()
        self.assertEqual(len(self.saved), 1)
        self.assertEqual(self.saved[0]["adapters"][0]["fields"][0]["label"], "Edited time")
        self.assertEqual(self.saved[0]["adapters"][1]["fields"][0]["name"], "subject")
        self.assertEqual(self.saved[0]["adapters"][2]["id"], "draft2")
        self.assertEqual(self.saved[0]["applications"][1]["adapter"], "draft2")
        self.assertIn("Draft (draft2)", self.page.locator("#adapter-select").locator("option:checked").inner_text())

    def test_hidden_invalid_adapter_is_selected_and_not_saved(self) -> None:
        self._select("Sleep Study (sleep)")
        sleep = self.page.locator(".adapter-row").nth(1)
        sleep.get_by_role("button", name="Add input field").click()
        sleep.locator('.field-row [data-key="name"]').fill("subject")
        self._select("IntelAvatar (intelavatar)")
        self.page.get_by_role("button", name="Save settings").click()
        self.assertTrue(sleep.is_visible())
        self.assertIn("Adapter sleep: Input field subject", self.page.locator("#settings-message").inner_text())
        self.assertIn("Input field subject", self.page.locator("#adapter-error").inner_text())
        self.assertEqual(self.saved, [])
        sleep.locator('.field-row [data-key="label"]').fill("Subject")
        sleep.locator('.field-row [data-key="max_length"]').fill("0")
        self._select("IntelAvatar (intelavatar)")
        self.page.get_by_role("button", name="Save settings").click()
        self.assertTrue(sleep.is_visible())
        self.assertIn("character limit", self.page.locator("#settings-message").inner_text())
        self.assertEqual(self.saved, [])

    def test_locked_fields_and_unreferenced_draft_removal(self) -> None:
        avatar = self.page.locator(".adapter-row").first
        self.assertTrue(avatar.locator('.field-row [data-key="name"]').first.get_attribute("readonly") is not None)
        self.assertTrue(avatar.locator('.field-row [data-key="type"]').first.is_disabled())
        self.assertEqual(avatar.locator(".field-row .remove-button").count(), 0)
        self._select("＋ Add new adapter")
        draft = self.page.locator(".adapter-row").last
        draft.locator('[data-key="id"]').fill("unused")
        draft.locator('[data-key="name"]').fill("Unused")
        draft.get_by_role("button", name="Remove adapter").click()
        self.assertEqual(self.page.locator(".adapter-row").count(), 2)
        self.assertEqual(self.page.locator("#adapter-select").locator("option:checked").inner_text(), "IntelAvatar (intelavatar)")
        self.page.get_by_role("button", name="Save settings").click()
        self.assertEqual(len(self.saved), 1)
        self.assertEqual([adapter["id"] for adapter in self.saved[0]["adapters"]], ["intelavatar", "sleep"])

    def test_zip_fields_are_available_only_for_drafts_and_limited_to_two(self) -> None:
        avatar = self.page.locator(".adapter-row").first
        avatar.get_by_role("button", name="Add input field").click()
        self.assertEqual(avatar.locator('.field-row').last.locator('[data-key="type"] option[value="zip"]').count(), 0)
        avatar.locator(".field-row").last.get_by_role("button", name="Remove input field").click()
        self._select("Sleep Study (sleep)")
        sleep = self.page.locator(".adapter-row").nth(1)
        for index in range(3):
            sleep.get_by_role("button", name="Add input field").click()
            field = sleep.locator(".field-row").last
            field.locator('[data-key="name"]').fill(f"extra{index}")
            field.locator('[data-key="label"]').fill(f"Extra {index}")
            field.locator('[data-key="type"]').select_option("zip")
        self.page.get_by_role("button", name="Save settings").click()
        self.assertIn("At most two additional ZIP fields", self.page.locator("#adapter-error").inner_text())
        self.assertEqual(self.saved, [])
        sleep.locator(".field-row").last.get_by_role("button", name="Remove input field").click()
        self.page.get_by_role("button", name="Save settings").click()
        self.assertEqual([field["type"] for field in self.saved[0]["adapters"][1]["fields"]], ["zip", "zip"])

    def test_browser_and_admin_test_submit_zip_fields_and_preserve_switch_draft(self) -> None:
        self.settings["adapters"][1]["fields"] = [
            {"name": "extra", "label": "Extra ZIP", "type": "zip", "required": True, "max_length": 1000, "placeholder": ""},
        ]
        self.settings["applications"][1]["enabled"] = True
        self.page.goto("http://admin.test/")
        self.page.locator("#application-id:not([disabled])").wait_for()
        self.page.locator("#application-id").select_option("sleep")
        extra = self.page.locator('#dynamic-fields input[name="extra"]')
        extra.set_input_files({"name": "extra.zip", "mimeType": "application/zip", "buffer": b"synthetic extra"})
        self.page.locator("#application-id").select_option("intelavatar")
        self.page.locator("#application-id").select_option("sleep")
        self.assertIn("extra.zip", extra.input_value())
        self.page.locator("#upload-file").set_input_files({"name": "primary.zip", "mimeType": "application/zip", "buffer": b"synthetic primary"})
        self.page.get_by_role("button", name="Submit analysis").click()
        self.assertIn(b'name="file_field:extra"', self.requests[0])
        self.assertIn(b"synthetic extra", self.requests[0])
        self.page.goto("http://admin.test/admin")
        self.page.locator("#settings-view:not([hidden])").wait_for()
        self.page.locator("#test-application").select_option("sleep")
        self.page.locator("#test-file").set_input_files({"name": "primary.zip", "mimeType": "application/zip", "buffer": b"primary"})
        self.page.locator('#test-fields input[name="extra"]').set_input_files({"name": "extra.zip", "mimeType": "application/zip", "buffer": b"admin extra"})
        self.page.get_by_role("button", name="Run test task").click()
        self.assertIn(b'name="file_field:extra"', self.requests[1])
        self.assertIn(b"admin extra", self.requests[1])


if __name__ == "__main__":
    unittest.main()
