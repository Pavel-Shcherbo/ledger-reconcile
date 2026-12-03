"""Check review ZIP membership and manifest hashes without extracting files."""

import argparse
import hashlib
import json
import re
import zipfile
import zlib
from pathlib import Path

REPORT_FILES = {"report.json", "report.html", "exceptions.csv"}
MAX_MEMBER_BYTES = 64 * 1024 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024
MAX_ARCHIVE_BYTES = 256 * 1024 * 1024


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate manifest key")
        result[key] = value
    return result


def verify_bundle(path):
    """Verify internal byte integrity, not origin or accounting correctness."""
    if path.stat().st_size > MAX_ARCHIVE_BYTES:
        raise ValueError("Archive exceeds verification size limit")
    with zipfile.ZipFile(path) as archive:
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
    return {"verified_files": sorted(REPORT_FILES), "manifest_schema": 1}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    try:
        result = verify_bundle(args.archive)
    except (
        OSError,
        ValueError,
        zipfile.BadZipFile,
        zlib.error,
        RuntimeError,
        NotImplementedError,
    ) as error:
        parser.exit(2, f"{error}\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
