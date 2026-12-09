import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from bundle import create_bundle
from verify_bundle import verify_bundle

ROOT = Path(__file__).parent


class VerifyBundleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.archive = self.root / "review.zip"
        source = ROOT / "examples/ledger.csv"
        create_bundle(source, ROOT / "examples/provider.csv", self.archive)

    def rewrite(self, mutate):
        with zipfile.ZipFile(self.archive) as z:
            files = {n: z.read(n) for n in z.namelist()}
        mutate(files)
        output = self.root / "changed.zip"
        with zipfile.ZipFile(output, "w") as z:
            for name, data in files.items():
                z.writestr(name, data)
        return output

    def test_cli_verifies_without_extraction_or_archive_changes(self):
        before = self.archive.read_bytes()
        result = subprocess.run(
            [sys.executable, str(ROOT / "verify_bundle.py"), str(self.archive)],
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(json.loads(result.stdout)["verified_files"]), 3)
        self.assertEqual(self.archive.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [self.archive])

    def test_tampering_missing_members_and_extra_paths_fail(self):
        for mutation in ("tamper", "missing", "extra"):
            with self.subTest(mutation=mutation):

                def change(files):
                    if mutation == "tamper":
                        files["report.html"] += b"changed"
                    elif mutation == "missing":
                        del files["report.json"]
                    else:
                        files["../unexpected"] = b"extra"

                output = self.rewrite(change)
                result = subprocess.run(
                    [sys.executable, str(ROOT / "verify_bundle.py"), str(output)],
                    capture_output=True,
                    timeout=30,
                )
                self.assertEqual(result.returncode, 2)
                self.assertNotIn(b"Traceback", result.stderr)
                self.assertFalse(result.stdout)

    def test_external_hash_detects_replacement_with_valid_internal_hashes(self):
        expected = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        self.assertEqual(
            len(verify_bundle(self.archive, expected)["verified_files"]), 3
        )

        def change(files):
            files["report.html"] += b"replacement"
            manifest = json.loads(files["manifest.json"])
            manifest["sha256"]["report.html"] = hashlib.sha256(
                files["report.html"]
            ).hexdigest()
            files["manifest.json"] = json.dumps(manifest).encode()

        output = self.rewrite(change)
        self.assertEqual(len(verify_bundle(output)["verified_files"]), 3)
        result = subprocess.run(
            [
                sys.executable,
                str(ROOT / "verify_bundle.py"),
                str(output),
                "--expected-sha256",
                expected,
            ],
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn(b"Archive SHA-256 mismatch", result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)
        self.assertFalse(result.stdout)

    def test_invalid_external_hash_and_archive_limit_fail(self):
        for value in ("", "a" * 63, "A" * 64, 123):
            with self.subTest(value=value), self.assertRaises(ValueError):
                verify_bundle(self.archive, value)
        with patch("verify_bundle.MAX_ARCHIVE_BYTES", 1):
            with self.assertRaises(ValueError):
                verify_bundle(self.archive, "a" * 64)

    def test_check_views_cli_accepts_generated_reports(self):
        result = subprocess.run(
            [
                sys.executable,
                str(ROOT / "verify_bundle.py"),
                str(self.archive),
                "--check-views",
            ],
            capture_output=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout)["verified_views"],
            ["report.html", "exceptions.csv"],
        )

    def test_check_views_rejects_rehashed_divergent_views_and_bad_json(self):
        for name, payload in (
            ("report.html", b"different HTML"),
            ("exceptions.csv", b"different CSV"),
            ("report.json", b'{"schema_version":1}'),
        ):
            with self.subTest(name=name):

                def change(files):
                    files[name] = payload
                    manifest = json.loads(files["manifest.json"])
                    manifest["sha256"][name] = hashlib.sha256(payload).hexdigest()
                    files["manifest.json"] = json.dumps(manifest).encode()

                output = self.rewrite(change)
                self.assertEqual(len(verify_bundle(output)["verified_files"]), 3)
                result = subprocess.run(
                    [
                        sys.executable,
                        str(ROOT / "verify_bundle.py"),
                        str(output),
                        "--check-views",
                    ],
                    capture_output=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(result.returncode, 2)
                self.assertFalse(result.stdout)
                self.assertNotIn(b"Traceback", result.stderr)

    def test_duplicate_members_bad_manifest_and_size_limit_fail(self):
        output = self.root / "duplicate.zip"
        with zipfile.ZipFile(self.archive) as z, zipfile.ZipFile(output, "w") as dest:
            for name in z.namelist():
                dest.writestr(name, z.read(name))
            dest.writestr("report.json", b"duplicate")
        with self.assertRaises(ValueError):
            verify_bundle(output)
        for payload in (
            b"[]",
            b'{"schema_version":1,"schema_version":1}',
            b'{"schema_version":true}',
            b'{"schema_version":1,"sha256":{}}',
        ):
            with self.subTest(payload=payload):
                output = self.rewrite(
                    lambda files: files.update({"manifest.json": payload})
                )
                with self.assertRaises(ValueError):
                    verify_bundle(output)
        with patch("verify_bundle.MAX_MEMBER_BYTES", 1):
            with self.assertRaises(ValueError):
                verify_bundle(self.archive)
