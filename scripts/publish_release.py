"""Publish a HACS release after a merge, keeping single-digit versions."""

import json
import os
import subprocess

from version import MANIFEST, next_version, parse_version


def run(*args: str) -> str:
    return subprocess.check_output(args, text=True).strip()


def main() -> None:
    head = run("git", "rev-parse", "HEAD")
    merge = os.environ.get("MERGE_SHA")
    if merge and merge != head:
        print("A newer main commit exists; its release workflow will handle it.")
        return
    version = json.loads(MANIFEST.read_text(encoding="utf-8"))["version"]
    parse_version(version)
    releases = json.loads(run("gh", "release", "list", "--limit", "100", "--json", "tagName,isDraft,isPrerelease"))
    published = []
    for release in releases:
        tag = release["tagName"]
        if release["isDraft"] or release["isPrerelease"] or not tag.startswith("v"):
            continue
        try:
            published.append(parse_version(tag[1:]))
        except ValueError:
            continue
    latest = max(published, default=None)
    if latest is not None:
        latest_tag = "v" + ".".join(map(str, latest))
        tagged = run("git", "rev-parse", f"{latest_tag}^{{commit}}")
        if tagged == head:
            print(f"{latest_tag} is already published at this commit.")
            return
    if latest is not None and parse_version(version) <= latest:
        version = next_version(".".join(map(str, latest)))
        # Set the exact version derived from the latest published release.
        content = json.loads(MANIFEST.read_text(encoding="utf-8"))
        content["version"] = version
        MANIFEST.write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        run("git", "config", "user.name", "github-actions[bot]")
        run("git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
        run("git", "add", str(MANIFEST))
        run("git", "commit", "-m", f"Release {version}")
        run("git", "push", "origin", "HEAD:main")
        head = run("git", "rev-parse", "HEAD")
    tag = f"v{version}"
    run("gh", "release", "create", tag, "--target", head, "--title", f"Hik Assistant {version}", "--generate-notes")
    print(f"Published {tag} at {head}")


if __name__ == "__main__":
    main()
