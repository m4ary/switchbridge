"""Accumulate GitHub clone and visit counts for the README badges.

GitHub keeps traffic for 14 days only, so daily counts are merged into history.json on
the ``traffic`` branch, next to one shields.io endpoint file per badge. Uses the ``gh`` CLI.

TRAFFIC_TOKEN reads traffic (repository "Administration: read"); GH_TOKEN writes the branch.
Locally, an authenticated ``gh`` covers both: python scripts/traffic.py owner/repo
"""

import base64
import json
import os
import subprocess
import sys

BRANCH = "traffic"
BADGES = {"clones": ("clones", "1f6bff"), "views": ("visits", "00b3a4")}


def gh(path: str, *, body: dict | None = None, method: str = "GET", token: str | None = None):
    command = ["gh", "api", "-X", method, path]
    if body is not None:
        command += ["--input", "-"]
    result = subprocess.run(
        command,
        input=json.dumps(body) if body is not None else None,
        env=os.environ | ({"GH_TOKEN": token} if token else {}),
        capture_output=True,
        text=True,
    )
    if result.returncode:
        if method == "GET" and "HTTP 404" in result.stderr:
            return None
        raise SystemExit(f"GitHub API failed: {method} {path}: {result.stderr.strip()}")
    return json.loads(result.stdout)


def merge(history: dict, days: list[dict]) -> dict:
    """Keep the highest count seen per day; today's count is partial until the day ends."""
    merged = dict(history)
    for day in days:
        date = day["timestamp"][:10]
        if day["count"]:
            merged[date] = max(merged.get(date, 0), day["count"])
    return dict(sorted(merged.items()))


def main(repo: str):
    token = os.environ.get("TRAFFIC_TOKEN")
    ref = gh(f"repos/{repo}/git/ref/heads/{BRANCH}")
    history = {}
    if ref is not None:
        stored = gh(f"repos/{repo}/contents/history.json?ref={BRANCH}")
        if stored is None:
            raise SystemExit("history.json is missing; refusing to overwrite saved totals")
        blob = gh(f"repos/{repo}/git/blobs/{stored['sha']}")
        history = json.loads(base64.b64decode(blob["content"]))
    files = {}
    for kind, (label, color) in BADGES.items():
        traffic = gh(f"repos/{repo}/traffic/{kind}", token=token)
        if traffic is None:
            raise SystemExit("Traffic is not readable with this token")
        history[kind] = merge(history.get(kind, {}), traffic[kind])
        total = sum(history[kind].values())
        files[f"{kind}.json"] = {
            "schemaVersion": 1,
            "label": label,
            "message": f"{total:,}",
            "color": color,
        }
        print(f"{label}: {total}")
    files["history.json"] = history
    tree = gh(
        f"repos/{repo}/git/trees",
        method="POST",
        body={
            "tree": [
                {
                    "path": name,
                    "mode": "100644",
                    "type": "blob",
                    "content": json.dumps(data, indent=1) + "\n",
                }
                for name, data in files.items()
            ]
        },
    )
    commit = gh(
        f"repos/{repo}/git/commits",
        method="POST",
        body={
            "message": "chore: update traffic counts",
            "tree": tree["sha"],
            "parents": [ref["object"]["sha"]] if ref else [],
            "author": {
                "name": "github-actions[bot]",
                "email": "41898282+github-actions[bot]@users.noreply.github.com",
            },
        },
    )
    if ref:
        gh(
            f"repos/{repo}/git/refs/heads/{BRANCH}",
            method="PATCH",
            body={"sha": commit["sha"]},
        )
    else:
        gh(
            f"repos/{repo}/git/refs",
            method="POST",
            body={"ref": f"refs/heads/{BRANCH}", "sha": commit["sha"]},
        )


if __name__ == "__main__":
    main(sys.argv[1])
