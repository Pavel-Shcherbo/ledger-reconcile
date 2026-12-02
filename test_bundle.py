import csv
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from bundle import create_bundle

ROOT = Path(__file__).parent


class BundleTests(unittest.TestCase):
    def test_cli_bundle_members_hashes_and_exit_codes(self):
        for right, expected in (("provider.csv", 1), ("ledger.csv", 0)):
            with self.subTest(right=right), tempfile.TemporaryDirectory() as folder:
                output = Path(folder) / "review.zip"
                left = ROOT / "examples/ledger.csv"
                command = [
                    sys.executable,
                    str(ROOT / "bundle.py"),
                    str(left),
                    str(ROOT / "examples" / right),
                    "--output",
                    str(output),
                ]
                result = subprocess.run(command, capture_output=True, timeout=30)
                self.assertEqual(result.returncode, expected, result.stderr)
                with zipfile.ZipFile(output) as archive:
                    self.assertIsNone(archive.testzip())
                    self.assertEqual(
                        set(archive.namelist()),
                        {
                            "report.json",
                            "report.html",
                            "exceptions.csv",
                            "manifest.json",
                        },
                    )
                    manifest = json.loads(archive.read("manifest.json"))
                    for name, digest in manifest["sha256"].items():
                        self.assertEqual(
                            hashlib.sha256(archive.read(name)).hexdigest(), digest
                        )
                    self.assertEqual(
                        manifest["inputs"]["left"]["sha256"],
                        hashlib.sha256(left.read_bytes()).hexdigest(),
                    )
                    rows = list(
                        csv.DictReader(
                            io.StringIO(archive.read("exceptions.csv").decode())
                        )
                    )
                    self.assertEqual(len(rows), 4 if expected else 0)
                self.assertEqual(
                    subprocess.run(command, capture_output=True, timeout=30).returncode,
                    2,
                )
                self.assertEqual(list(Path(folder).iterdir()), [output])

    def test_publication_failure_leaves_no_partial_archive(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "review.zip"
            source = ROOT / "examples/ledger.csv"
            before = source.read_bytes()
            with patch("bundle.os.link", side_effect=OSError("injected failure")):
                with self.assertRaises(OSError):
                    create_bundle(source, source, output)
            self.assertEqual(list(Path(folder).iterdir()), [])
            self.assertEqual(source.read_bytes(), before)

    def test_invalid_input_creates_no_output(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "invalid.csv"
            source.write_text("wrong header\n")
            output = Path(folder) / "review.zip"
            with self.assertRaises(ValueError):
                create_bundle(source, source, output)
            self.assertEqual(list(Path(folder).iterdir()), [source])
