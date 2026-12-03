#!/usr/bin/env python3
"""Check a shipped bundle: the binary, the headers and the manifest agree.

The public repository has no build. Everything that proves the committed binary
matches the committed headers has to be checked against the files themselves, so
this reads a bundle directory and compares:

  * the binary's image: native x64, and on Windows without a CLR header, so a
    framework-dependent build cannot be mistaken for the published library;
  * its export table against the function declarations in
    ``include/SantecLibrary.h``;
  * every sha256 in ``lib/<platform>/versions.json`` against the file it names;
  * the manifest against the fields it promises:
    version, ABI number, platform, supported OS, build commit, Python package;
  * that the Python package in the bundle is the version the manifest announces,
    and that ``python/pyproject.toml`` takes its version from the package rather
    than declaring one of its own;
  * that the binary licence and the third-party notices it makes part of its terms
    travel with the files, and that every link in the notices names a file the
    bundle carries.

A bundle carries one platform, because each is built on its own runner. The
``--platform`` option says which one to check; without it the platform is read from
the single ``lib/`` directory the bundle carries.

Text files are hashed in their LF form, because that is how a repository stores
them: a hash that only matched on one machine's line endings would fail the first
time someone verified a release from a different checkout.

``--write-manifest`` writes the manifest the check reads, so the format and the
hashing rules live here rather than being repeated in the release pipeline.
``--write-notices`` copies ``THIRD-PARTY-NOTICES.md`` into a bundle for the same
reason. The repository carries both platforms and its README, a bundle one platform
and a README.txt, so a link into another platform's folder is pointed at this one's,
and a link to a file the bundle does not carry at that file in the public repository.

It runs in the release pipeline, against each staged bundle and then against the whole
tree the release exports, and in the public repository's own CI, against the committed
files.

Usage
    python tests/check_bundle.py --root Santec.Library-1.8.0-win-x64
    python tests/check_bundle.py --root Santec.Library-1.8.0-linux-x64 --platform linux-x64
    python tests/check_bundle.py --write-manifest --root <bundle> --version 1.8.0 --built-from <sha>
    python tests/check_bundle.py --write-notices --root <bundle> --platform linux-x64
    python tests/check_bundle.py                       # the repository itself

Exit code 0 when the bundle is consistent, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from abi_surface import RUNTIME_EXPORTS, header_entry_points, native_exports, native_image
from common import FAILURES, VERSION_PATTERN, digest, report, version_tuple

PACKAGE_VERSION = re.compile(r'^PACKAGE_VERSION\s*=\s*"([^"]+)"', re.MULTILINE)
PYPROJECT_DYNAMIC = re.compile(r'^\s*dynamic\s*=\s*\[\s*"version"\s*\]', re.MULTILINE)
PYPROJECT_VERSION = re.compile(r'^version\s*=\s*"([^"]+)"', re.MULTILINE)

#: The notices the binary licence makes part of its terms. A bundle carries them at its
#: root, where the repository keeps them.
NOTICES = "THIRD-PARTY-NOTICES.md"

#: Where a link goes that a bundle cannot follow: the same file in the public repository.
PUBLIC_FILES = "https://github.com/santec-corporation/Santec.Library/blob/main/"

#: The target of an inline Markdown link, which is the only kind the notices use.
LINK = re.compile(r"\]\(([^)\s]+)\)")

#: The ABI number moves when an entry point's signature or behaviour changes: 2
#: because SetConnections() takes the polarization controller, which is a different
#: argument list.
ABI = 2

#: What a bundle carries per platform: the names the linker produces, and the
#: compatibility statement its manifest makes. A shared object has no import
#: library, because a caller links against the object itself.
PLATFORMS = {
    "win-x64": {
        "library": "Santec.Library.dll",
        "importLibrary": "Santec.Library.lib",
        "supportedOs": "Windows 8 or later (x64)",
    },
    "linux-x64": {
        "library": "Santec.Library.so",
        "importLibrary": None,
        "supportedOs": "Linux x64, glibc 2.35 or later",
    },
}


def library_path(platform: str) -> str:
    """Where a bundle keeps the binary for a platform."""
    return f"lib/{platform}/{PLATFORMS[platform]['library']}"


def required_files(platform: str) -> list[str]:
    """What a bundle must contain, relative to its root."""
    files = ["include/SantecLibrary.h", "include/SantecLibrary.hpp", library_path(platform)]
    import_library = PLATFORMS[platform]["importLibrary"]
    if import_library:
        files.append(f"lib/{platform}/{import_library}")
    files.extend([f"lib/{platform}/versions.json", f"lib/{platform}/LICENSE.txt", NOTICES])
    return files


def hashed_files(platform: str) -> list[str]:
    """The files the manifest hashes.

    The binary and both headers: enough to prove the committed binary matches the
    committed headers, which is all the public repository can check without building
    anything. The import library is a second artefact of the same Windows link, so
    it is hashed there as well.
    """
    files = [library_path(platform), "include/SantecLibrary.h", "include/SantecLibrary.hpp"]
    import_library = PLATFORMS[platform]["importLibrary"]
    if import_library:
        files.insert(1, f"lib/{platform}/{import_library}")
    return files


def detect_platform(root: Path) -> str | None:
    """The platform a bundle was built for, when its layout says so unambiguously."""
    found = [name for name in PLATFORMS if (root / "lib" / name).is_dir()]
    return found[0] if len(found) == 1 else None


def summarise(names: list[str], limit: int = 5) -> str:
    """A name list short enough for a CI log line."""
    if len(names) <= limit:
        return str(names)
    return f"{names[:limit]} and {len(names) - limit} more"


def check_layout(root: Path, platform: str) -> bool:
    required = required_files(platform)
    missing = [name for name in required if not (root / name).is_file()]
    report(f"{platform} bundle layout", not missing, f"missing: {missing}" if missing else f"{len(required)} files")
    return not missing


def link_path(target: str) -> str | None:
    """The file a link names, relative to the bundle root; None for a URL or an anchor."""
    if target.startswith("#") or re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", target):
        return None
    return target.split("#", 1)[0]


def check_notices(root: Path) -> None:
    """Every relative link in the notices names a file the bundle carries."""
    text = (root / NOTICES).read_text(encoding="utf-8")
    broken = [target for target in LINK.findall(text)
              if (path := link_path(target)) is not None and not (root / path).exists()]
    report(f"{NOTICES} links only to files in the bundle", not broken,
           f"unresolved: {summarise(broken)}" if broken else "")


def check_binary(binary: Path, header: Path) -> None:
    machine, managed = native_image(binary)
    if managed:
        report(f"{binary.name} is the native library", False, "managed assembly with a CLR header")
        return
    report(f"{binary.name} is a native x64 image", machine == "x64", machine)

    declared = header_entry_points(header)
    exported = set(native_exports(binary))
    absent = sorted(declared - exported)
    report(f"{binary.name} exports the {len(declared)} entry points of {header.name}",
           not absent, f"absent: {summarise(absent)}" if absent else "")
    extra = sorted(exported - declared - RUNTIME_EXPORTS)
    report(f"{binary.name} exports nothing the header does not declare", not extra,
           f"undeclared: {summarise(extra)}" if extra else "")


def check_manifest(root: Path, platform: str) -> tuple[str, str]:
    """Check the manifest's fields and hashes. Returns (version, platform)."""
    path = root / "lib" / platform / "versions.json"
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        report("the manifest is valid JSON", False, str(error))
        return "", ""
    if not isinstance(manifest, dict):
        report("the manifest is a JSON object", False, type(manifest).__name__)
        return "", ""

    version = str(manifest.get("version", ""))
    stated = str(manifest.get("platform", ""))
    report("the manifest carries a version", bool(VERSION_PATTERN.match(version)), version or "absent")
    for field, kind in (("abi", int), ("platform", str), ("supportedOs", str),
                        ("builtFrom", str), ("pythonPackage", str)):
        report(f"the manifest carries {field}", isinstance(manifest.get(field), kind) and bool(manifest.get(field)),
               str(manifest.get(field, "absent")))
    report("the manifest describes the bundle's platform", stated == platform, stated or "absent")
    report("the manifest states the platform it supports",
           manifest.get("supportedOs") == PLATFORMS[platform]["supportedOs"],
           str(manifest.get("supportedOs", "absent")))

    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        report("the manifest lists the files it hashes", False, "no 'files' object")
        return version, stated

    for name, expected in sorted(files.items()):
        member = root / name
        if not member.is_file():
            report(f"{name} is in the bundle", False, "listed in the manifest but absent")
        elif not isinstance(expected, str) or digest(member) != expected.lower():
            report(f"{name} matches its sha256", False, f"manifest {expected}")
        else:
            report(f"{name} matches its sha256", True)

    for name in hashed_files(platform):
        if name not in files:
            report(f"the manifest hashes {name}", False, "not listed")

    return version, stated


def check_python_package(root: Path, manifest_version: str) -> None:
    package = package_version(root)
    if not package:
        report("the bundle carries the Python package", False,
               f"not found: {root / 'python' / 'santec_library' / '_version.py'}")
        return

    report("the Python package is the announced version",
           version_tuple(package) == version_tuple(manifest_version) if VERSION_PATTERN.match(manifest_version) else False,
           f"package {package}, manifest {manifest_version}")

    # One declaration: the distribution metadata takes its version from the package,
    # so the two cannot drift. A literal here would shadow the version the release
    # job writes, which is the state this check exists to catch.
    metadata = pyproject_version(root)
    dynamic = bool(PYPROJECT_DYNAMIC.search(pyproject_text(root)))
    report("pyproject.toml takes its version from the package",
           dynamic and not metadata,
           f"dynamic {dynamic}, literal {metadata or 'none'}")


def package_version(root: Path) -> str:
    """The version the bundle's own Python package declares."""
    source = root / "python" / "santec_library" / "_version.py"
    if not source.is_file():
        return ""
    match = PACKAGE_VERSION.search(source.read_text(encoding="utf-8", errors="replace"))
    return match.group(1) if match else ""


def pyproject_text(root: Path) -> str:
    source = root / "python" / "pyproject.toml"
    return source.read_text(encoding="utf-8", errors="replace") if source.is_file() else ""


def pyproject_version(root: Path) -> str:
    """The version pyproject.toml declares as a literal, if it declares one."""
    match = PYPROJECT_VERSION.search(pyproject_text(root))
    return match.group(1) if match else ""


def write_manifest(root: Path, version: str, built_from: str, platform: str) -> int:
    """Write lib/<platform>/versions.json, the compatibility matrix the bundle ships."""
    if not VERSION_PATTERN.match(version):
        print(f"{version} is not a release version: expected two to four dot-separated numbers and an optional +label")
        return 1

    hashed = hashed_files(platform)
    missing = [name for name in hashed if not (root / name).is_file()]
    if missing:
        print(f"cannot describe the bundle: {root} is missing {missing}")
        return 1

    package = package_version(root)
    if not package:
        print(f"cannot describe the bundle: {root / 'python' / 'santec_library' / '_version.py'} "
              "is missing, so the Python package version is unknown")
        return 1

    manifest = {
        "version": version,
        "abi": ABI,
        "platform": platform,
        "supportedOs": PLATFORMS[platform]["supportedOs"],
        "builtFrom": built_from,
        "pythonPackage": package,
        "files": {name: digest(root / name) for name in hashed},
    }
    target = root / "lib" / platform / "versions.json"
    target.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {target}: {version}, {len(hashed)} hashed files, python package {package}")
    return 0


def write_notices(root: Path, platform: str) -> int:
    """Copy the notices into a bundle, with every link one the bundle can follow.

    Run it after the platform's files are in place: a link is only redirected when the
    bundle does not carry the file it names.
    """
    source = Path(__file__).resolve().parent.parent / NOTICES
    if not source.is_file():
        print(f"cannot add the notices: {source} is missing")
        return 1

    def follow(match: re.Match[str]) -> str:
        target = match.group(1)
        path = link_path(target)
        if path is None or (root / path).exists():
            return match.group(0)
        anchor = target[len(path):]
        here = re.sub(r"^lib/[^/]+/", f"lib/{platform}/", path)
        if here != path and (root / here).exists():
            return f"]({here}{anchor})"
        return f"]({PUBLIC_FILES}{path}{anchor})"

    text, count = LINK.subn(follow, source.read_text(encoding="utf-8"))
    target = root / NOTICES
    target.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {target} for {platform}: {count} links")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent,
                        help="bundle directory to check (default: this repository)")
    parser.add_argument("--platform", choices=sorted(PLATFORMS),
                        help="platform the bundle was built for (default: the one lib/ carries)")
    writers = parser.add_mutually_exclusive_group()
    writers.add_argument("--write-manifest", action="store_true",
                         help="write lib/<platform>/versions.json for the bundle in --root")
    writers.add_argument("--write-notices", action="store_true",
                         help=f"copy {NOTICES} into the bundle in --root, with links it can follow")
    parser.add_argument("--version", help="the version to record when writing the manifest")
    parser.add_argument("--built-from", default="", help="the commit the bundle was built from")
    args = parser.parse_args()

    root = args.root.resolve()
    platform = args.platform or detect_platform(root)
    if platform is None:
        print(f"cannot tell which platform {root} is for: pass --platform {', '.join(sorted(PLATFORMS))}")
        return 1

    if args.write_notices:
        return write_notices(root, platform)

    if args.write_manifest:
        if not args.version:
            print("--write-manifest needs --version")
            return 1
        return write_manifest(root, args.version, args.built_from, platform)

    print(f"checking {root} ({platform})\n")

    if not check_layout(root, platform):
        print("\nBUNDLE CHECK FAILED")
        for failure in FAILURES:
            print(f"  - {failure}")
        return 1

    check_notices(root)
    check_binary(root / "lib" / platform / PLATFORMS[platform]["library"], root / "include" / "SantecLibrary.h")

    version, stated = check_manifest(root, platform)
    check_python_package(root, version)

    print()
    if FAILURES:
        print(f"BUNDLE CHECK FAILED ({len(FAILURES)})")
        for failure in FAILURES:
            print(f"  - {failure}")
        return 1

    print(f"Bundle check passed: {version} ({stated}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
