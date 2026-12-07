from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from application.config import DEFAULT_SETTINGS, SettingsStore, validate_settings
from application.fields import adapter_for, validate_fields


class AdapterConfigTests(unittest.TestCase):
    def test_unconfigured_adapter_has_independent_fields_and_cannot_be_enabled(self) -> None:
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        settings["adapters"].append({"id": "sleep-study", "name": "Sleep Study", "kind": "unconfigured", "fields": []})
        settings["applications"].append({**settings["applications"][0], "id": "sleep", "name": "Sleep Study",
                                         "adapter": "sleep-study", "enabled": False})
        settings = validate_settings(settings)
        self.assertEqual(adapter_for(settings, settings["applications"][1])["fields"], [])
        self.assertEqual({f["name"] for f in settings["adapters"][0]["fields"]}, {"question", "time"})
        settings["applications"][1]["enabled"] = True
        with self.assertRaisesRegex(ValueError, "not ready"):
            validate_settings(settings)

    def test_only_one_intelavatar_backend_can_be_configured(self) -> None:
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        duplicate = copy.deepcopy(settings["adapters"][0])
        duplicate["id"] = "another-avatar"
        settings["adapters"].append(duplicate)
        with self.assertRaisesRegex(ValueError, "one IntelAvatar"):
            validate_settings(settings)

    def test_draft_configuration_persists_and_invalid_saved_state_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            store = SettingsStore(path)
            settings = store.public()
            settings["adapters"].append({"id": "sleep", "name": "Sleep Study", "kind": "unconfigured",
                                         "fields": [{"name": "question", "label": "Sleep question", "type": "text",
                                                     "required": False, "max_length": 100}]})
            settings["applications"].append({**settings["applications"][0], "id": "sleep", "adapter": "sleep",
                                             "enabled": False})
            saved = store.update(settings)
            self.assertEqual(SettingsStore(path).public(), saved)
            saved["applications"][1]["enabled"] = True
            path.write_text(json.dumps(saved), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "not ready"):
                SettingsStore(path)

    def test_migration_preserves_applications_fields_and_persists(self) -> None:
        old = copy.deepcopy(DEFAULT_SETTINGS)
        old.pop("adapters")
        old.pop("migration_notices")
        old["fields"] = [
            {"name": "time", "label": "Time", "type": "text", "required": True, "max_length": 40},
            {"name": "extra", "label": "Extra", "type": "text", "required": False, "max_length": 100},
        ]
        old["applications"] = [{"id": "old", "name": "Old", "adapter": "demo", "enabled": True}]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            path.write_text(json.dumps(old), encoding="utf-8")
            store = SettingsStore(path)
            settings = store.settings
            self.assertFalse(settings["applications"][0]["enabled"])
            self.assertEqual(settings["applications"][0]["adapter"], "")
            self.assertTrue(settings["applications"][1]["enabled"])
            fields = settings["adapters"][0]["fields"]
            self.assertEqual({field["name"] for field in fields}, {"time", "question", "extra"})
            self.assertEqual(next(field for field in fields if field["name"] == "time")["type"], "datetime")
            self.assertTrue(settings["migration_notices"])
            self.assertEqual(SettingsStore(path).settings, settings)

    def test_adapters_validate_independent_fields_and_references(self) -> None:
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        second = {"id": "second", "name": "Second", "kind": "unconfigured", "fields": []}
        second["fields"].append({"name": "case", "label": "Case", "type": "text", "required": True, "max_length": 5})
        settings["adapters"].append(second)
        app = {**settings["applications"][0], "id": "second", "adapter": "second", "enabled": False}
        settings["applications"].append(app)
        settings = validate_settings(settings)
        adapter = adapter_for(settings, app)
        self.assertEqual(validate_fields({"case": "123"}, adapter["fields"])["case"], "123")
        with self.assertRaisesRegex(ValueError, "Case is required"):
            validate_fields({}, adapter["fields"])
        with self.assertRaisesRegex(ValueError, "Unexpected input"):
            validate_fields({"question": "why", "case": "123"}, settings["adapters"][0]["fields"])
        settings["adapters"].pop()
        with self.assertRaisesRegex(ValueError, "unavailable adapter"):
            validate_settings(settings)

    def test_existing_avatar_application_stays_enabled_after_migration(self) -> None:
        old = copy.deepcopy(DEFAULT_SETTINGS)
        old["fields"] = old.pop("adapters")[0]["fields"]
        old.pop("migration_notices")
        old["applications"][0]["id"] = "0001"
        old["applications"].append({**old["applications"][0], "id": "0002", "adapter": "demo"})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            path.write_text(json.dumps(old), encoding="utf-8")
            apps = SettingsStore(path).settings["applications"]
            self.assertEqual([(app["id"], app["adapter"], app["enabled"]) for app in apps], [
                ("0001", "intelavatar", True), ("0002", "", False),
            ])

    def test_builtin_required_fields_cannot_be_removed_or_changed(self) -> None:
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        settings["adapters"][0]["fields"][1]["required"] = False
        with self.assertRaisesRegex(ValueError, "must retain question"):
            validate_settings(settings)


if __name__ == "__main__":
    unittest.main()
