"""Compare a local OSV PyPI export to the exact packages of the Fedora profile."""

import argparse
from collections import defaultdict
import hashlib
import json
import re
from pathlib import Path
from zipfile import ZipFile
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version


def compare(version, affected):
    for listed in affected.get("versions", []):
        try:
            if Version(listed).public == version.public:
                return True
        except InvalidVersion:
            continue
    for interval in affected.get("ranges", []):
        if interval["type"] != "ECOSYSTEM":
            continue
        active = False
        for event in interval["events"]:
            key, value = next(iter(event.items()))
            # Some Torch PYSEC records append a CUDA build to an upstream version.
            if affected["package"]["name"] == "torch" and (
                name := re.fullmatch(r"(\d+(?:\.\d+)+)-(?:cu\d+|NA)", value)
            ):
                value = name[1]
            bound = Version(value)
            if key == "introduced":
                if version >= bound:
                    active = True
            elif key in ("fixed", "limit") and version >= bound:
                active = False
            elif key == "last_affected" and version > bound:
                active = False
        if active:
            return True
    return False


def audit(archive, lock):
    pins = {
        canonicalize_name(k): Version(v.split("+")[0])
        for k, v in (s.split("==") for s in lock.read_text().splitlines() if "==" in s)
    }
    matches = defaultdict(list)
    uncertain = set()
    n = 0
    with ZipFile(archive) as z:
        for name in z.namelist():
            if not name.endswith(".json"):
                continue
            doc = json.loads(z.read(name))
            if doc.get("withdrawn"):
                continue
            n += 1
            for affected in doc.get("affected", []):
                pkg = affected["package"]
                key = canonicalize_name(pkg["name"])
                if pkg["ecosystem"] != "PyPI" or key not in pins:
                    continue
                try:
                    if compare(pins[key], affected):
                        matches[key].append(
                            dict(
                                id=doc["id"],
                                aliases=doc.get("aliases", []),
                                summary=doc.get("summary", ""),
                            )
                        )
                    elif not affected.get("versions") and not any(
                        r["type"] == "ECOSYSTEM" for r in affected.get("ranges", [])
                    ):
                        uncertain.add(doc["id"])
                except InvalidVersion:
                    uncertain.add(doc["id"])
    return dict(
        archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
        packages=len(pins),
        active_advisories_scanned=n,
        matches=matches,
        manual_review=sorted(uncertain),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("lock", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.archive, args.lock), indent=2))
