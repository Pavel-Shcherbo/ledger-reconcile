"""Check review ZIP membership and manifest hashes without extracting files."""

import argparse
import csv
import hashlib
import json
import os
import re
import zipfile
import zlib
from pathlib import Path

from exceptions_csv import render_csv
from report import render

REPORT_FILES = {"report.json", "report.html", "exceptions.csv"}
MAX_MEMBER_BYTES = 64 * 1024 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024
MAX_ARCHIVE_BYTES = 256 * 1024 * 1024


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def verify_bundle(path, expected_sha256=None, check_views=False):
    """Verify internal byte integrity, not origin or accounting correctness."""
    if expected_sha256 is not None and (
        not isinstance(expected_sha256, str)
        or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256)
    ):
        raise ValueError("Expected SHA-256 must be 64 lowercase hexadecimal characters")
    with path.open("rb") as source:
        if os.fstat(source.fileno()).st_size > MAX_ARCHIVE_BYTES:
            raise ValueError("Archive exceeds verification size limit")
        if expected_sha256 is not None:
            digest = hashlib.sha256()
            remaining = MAX_ARCHIVE_BYTES + 1
            while remaining:
                chunk = source.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                digest.update(chunk)
            if not remaining:
                raise ValueError("Archive exceeds verification size limit")
            if digest.hexdigest() != expected_sha256:
                raise ValueError("Archive SHA-256 mismatch")
            source.seek(0)
        return verify_contents(source, check_views)


def verify_contents(source, check_views=False):
    with zipfile.ZipFile(source) as archive:
        names = archive.namelist()
        if len(names) != 4 or set(names) != REPORT_FILES | {"manifest.json"}:
            raise ValueError("Expected exactly four unique review package files")

        def read_member(name, limit):
            info = archive.getinfo(name)
            if info.file_size > limit:
                raise ValueError("Member exceeds verification size limit")
            with archive.open(info) as stream:
                data = stream.read(limit + 1)
            if len(data) > limit:
                raise ValueError("Member exceeds verification size limit")
            return data

        manifest = json.loads(
            read_member("manifest.json", MAX_MANIFEST_BYTES),
            object_pairs_hook=unique_object,
        )
        if (
            not isinstance(manifest, dict)
            or type(manifest.get("schema_version")) is not int
            or manifest["schema_version"] != 1
        ):
            raise ValueError("Unsupported manifest schema")
        hashes = manifest.get("sha256")
        if not isinstance(hashes, dict) or set(hashes) != REPORT_FILES:
            raise ValueError("Manifest must hash all three report files")
        for name in sorted(REPORT_FILES):
            digest = hashes[name]
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError("Invalid SHA-256 digest")
            actual = hashlib.sha256(read_member(name, MAX_MEMBER_BYTES)).hexdigest()
            if actual != digest:
                raise ValueError(f"SHA-256 mismatch: {name}")
        if check_views:
            report = json.loads(
                read_member("report.json", MAX_MEMBER_BYTES),
                object_pairs_hook=unique_object,
            )
            for name, renderer in (
                ("report.html", render),
                ("exceptions.csv", render_csv),
            ):
                expected = renderer(report).encode("utf-8")
                if expected != read_member(name, MAX_MEMBER_BYTES):
                    raise ValueError(f"Report view mismatch: {name}")
    result = {"verified_files": sorted(REPORT_FILES), "manifest_schema": 1}
    if check_views:
        result["verified_views"] = ["report.html", "exceptions.csv"]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--expected-sha256", help="Archive hash from a trusted source")
    parser.add_argument(
        "--check-views", action="store_true", help="Regenerate views using this version"
    )
    args = parser.parse_args()
    try:
        result = verify_bundle(args.archive, args.expected_sha256, args.check_views)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        csv.Error,
        zipfile.BadZipFile,
        zlib.error,
        RuntimeError,
        NotImplementedError,
    ) as error:
        parser.exit(2, f"{error}\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
