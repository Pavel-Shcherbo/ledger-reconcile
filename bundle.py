"""Create a portable reconciliation ZIP from two normalized CSV exports."""

import argparse
import csv
import hashlib
import json
import os
import tempfile
import zipfile
from pathlib import Path

from exceptions_csv import render_csv
from reconcile import load_export, reconcile
from report import render


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def create_bundle(left, right, output):
    """Publish a complete archive exclusively; input CSVs are not embedded."""
    a, ap = load_export(left)
    b, bp = load_export(right)
    report = reconcile(a, b)
    report["inputs"] = {"left": ap, "right": bp}
    files = {
        "report.json": json_bytes(report),
        "report.html": render(report).encode("utf-8"),
        "exceptions.csv": render_csv(report).encode("utf-8"),
    }
    files["manifest.json"] = json_bytes(
        {
            "schema_version": 1,
            "inputs": report["inputs"],
            "sha256": {
                n: hashlib.sha256(data).hexdigest() for n, data in files.items()
            },
        }
    )
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as stream:
            temporary = Path(stream.name)
            with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
                for name, data in files.items():
                    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                    info.create_system = 3
                    info.external_attr = 0o600 << 16
                    info.compress_type = zipfile.ZIP_DEFLATED
                    archive.writestr(info, data)
            stream.flush()
            os.fsync(stream.fileno())
        # Linking the finished file refuses existing files, including symlinks.
        os.link(temporary, output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return report["has_exceptions"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("left", type=Path)
    parser.add_argument("right", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        exceptions = create_bundle(args.left, args.right, args.output)
    except (OSError, ValueError, csv.Error) as error:
        parser.exit(2, f"{error}\n")
    parser.exit(1 if exceptions else 0)


if __name__ == "__main__":
    main()
