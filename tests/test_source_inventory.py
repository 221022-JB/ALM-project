import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from alm_agent.source_inventory import inventory_sources


class SourceInventoryTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.source = self.root / "monthly.sql"
        self.content = b"CREATE PROCEDURE demo AS BEGIN NULL; END;\n"
        self.source.write_bytes(self.content)

    def test_selected_files_are_sorted_deduplicated_and_fingerprinted(self):
        (self.root / "daily.sql").write_bytes(b"")
        (self.root / "unselected.sql").write_bytes(b"")
        entries = inventory_sources(self.root, ["monthly.sql", "daily.sql", "./monthly.sql"])
        self.assertEqual([entry.relative_path for entry in entries], ["daily.sql", "monthly.sql"])
        self.assertEqual(entries[1].size_bytes, len(self.content))
        self.assertEqual(entries[1].sha256, hashlib.sha256(self.content).hexdigest())
        self.source.write_bytes(self.content.lower())
        self.assertNotEqual(inventory_sources(self.root, ["monthly.sql"])[0].sha256, entries[1].sha256)

    def test_invalid_paths_and_missing_files(self):
        for name in ("../monthly.sql", str(self.source), "."):
            with self.subTest(name=name), self.assertRaises(ValueError):
                inventory_sources(self.root, [name])
        with self.assertRaises(FileNotFoundError):
            inventory_sources(self.root, ["missing.sql"])

    def test_symlink_and_git_working_trees_are_rejected(self):
        with TemporaryDirectory() as directory:
            external_file = Path(directory) / "outside.sql"
            external_file.write_bytes(self.content)
            (self.root / "link.sql").symlink_to(external_file)
            with self.assertRaises(ValueError):
                inventory_sources(self.root, ["link.sql"])
        nested = self.root / "nested"
        nested.mkdir()
        (nested / ".git").touch()
        (nested / "source.sql").write_bytes(self.content)
        with self.assertRaises(ValueError):
            inventory_sources(self.root, ["nested/source.sql"])
        with self.assertRaises(ValueError):
            inventory_sources(nested, ["source.sql"])

    def test_cli_configuration_and_portable_output(self):
        env = dict(os.environ, ALM_SOURCE_ROOT=str(self.root))
        command = [sys.executable, "-m", "alm_agent", "inventory"]
        result = subprocess.run(command + ["monthly.sql"], env=env, capture_output=True, text=True, check=True)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["files"][0]["relative_path"], "monthly.sql")
        self.assertNotIn(str(self.root), result.stdout)
        env["ALM_SOURCE_ROOT"] = "missing-root"
        subprocess.run(command + ["--root", str(self.root), "monthly.sql"], env=env, capture_output=True, check=True)
        result = subprocess.run(command + ["monthly.sql"], env=env, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b"")
