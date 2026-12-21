"""Manage the project's three single-digit version components."""

import argparse
import json
from pathlib import Path
import re

MANIFEST = Path(__file__).resolve().parents[1] / "custom_components/hikvision_next/manifest.json"
VERSION_PATTERN = re.compile(r"[0-9]\.[0-9]\.[0-9]")


def parse_version(version: str) -> tuple[int, int, int]:
    """Validate and split a version."""
    if not VERSION_PATTERN.fullmatch(version):
        raise ValueError("Version must have the form X.Y.Z with one digit per component")
    major, minor, patch = map(int, version.split("."))
    return major, minor, patch


def next_version(version: str, component: str = "patch") -> str:
    """Increment a component, carrying at 9 and resetting lower components."""
    major, minor, patch = parse_version(version)
    step = {"major": 100, "minor": 10, "patch": 1}[component]
    number = ((major * 100 + minor * 10 + patch) // step + 1) * step
    if number > 999:
        raise ValueError("Version space exhausted at 9.9.9")
    return f"{number // 100}.{number // 10 % 10}.{number % 10}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check")
    check.add_argument("--tag", help="Release tag, including the v prefix")
    bump = commands.add_parser("bump")
    bump.add_argument("component", choices=("patch", "minor", "major"), default="patch", nargs="?")
    args = parser.parse_args()
    content = MANIFEST.read_text(encoding="utf-8")
    version = json.loads(content)["version"]
    try:
        parse_version(version)
        if args.command == "check":
            if args.tag and args.tag != f"v{version}":
                raise ValueError("Release tag must match the manifest version")
        else:
            updated = next_version(version, args.component)
            content, count = re.subn(
                r'("version"\s*:\s*")[^"]+(")', lambda match: match[1] + updated + match[2], content
            )
            if count != 1:
                raise ValueError("Expected exactly one manifest version")
            MANIFEST.write_text(content, encoding="utf-8")
            version = updated
    except ValueError as error:
        parser.error(str(error))
    print(version)


if __name__ == "__main__":
    main()
