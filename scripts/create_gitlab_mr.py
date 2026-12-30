#!/usr/bin/env python3
"""Create a GitLab merge request via API v4 (used by promote-sync-gitlab workflow)."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request


def _require(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        print(f"ERROR: missing environment variable {name}", file=sys.stderr)
        sys.exit(1)
    return value


def _project_api_url(gitlab_url: str) -> str:
    clean = "".join(gitlab_url.split())
    host_and_path = clean.removeprefix("https://").removeprefix("http://")
    host = host_and_path.split("/", 1)[0]
    project_path = host_and_path.split("/", 1)[1] if "/" in host_and_path else ""
    project_path = project_path.removesuffix(".git").strip("/")
    if not project_path:
        print("ERROR: GITLAB_URL must include group and repo path", file=sys.stderr)
        sys.exit(1)
    encoded = urllib.parse.quote(project_path, safe="")
    return f"https://{host}/api/v4/projects/{encoded}/merge_requests"


def main() -> None:
    gitlab_url = _require("GITLAB_URL")
    token = _require("GITLAB_PROJECT_WRITE_TOKEN")
    source_branch = _require("SOURCE_BRANCH")
    target_branch = _require("TARGET_BRANCH")
    title = os.environ.get(
        "MR_TITLE", f"Promote incoming papers ({source_branch})"
    ).strip()
    description = os.environ.get(
        "MR_DESC",
        "Automated promotion from GitHub Actions (promote-sync-gitlab.yml).",
    ).strip()

    api_url = _project_api_url(gitlab_url)
    print(
        f"GitLab MR API: POST merge_requests "
        f"(source={source_branch!r}, target={target_branch!r})"
    )
    payload = {
        "source_branch": source_branch,
        "target_branch": target_branch,
        "title": title,
        "description": description,
        "remove_source_branch": True,
    }
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        api_url,
        data=body,
        method="POST",
        headers={
            "PRIVATE-TOKEN": token,
            "Content-Type": "application/json",
        },
    )

    try:
        with urllib.request.urlopen(req) as resp:
            status = resp.status
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        status = e.code
        raw = e.read().decode("utf-8", errors="replace")

    print(f"GitLab MR API HTTP status: {status}")
    if status == 201:
        data = json.loads(raw)
        print("Created MR:", data.get("web_url"))
        return
    if status == 409:
        print(f"Merge request already exists for {source_branch}.")
        return

    if status == 403:
        try:
            err = json.loads(raw)
        except json.JSONDecodeError:
            err = {}
        if err.get("error") == "insufficient_scope":
            print(
                "ERROR: GitLab rejected the token (insufficient_scope). "
                "Git push can succeed while the REST API for merge requests still "
                "requires a token with the api scope.",
                file=sys.stderr,
            )
            needed = err.get("scope") or err.get("error_description")
            if needed:
                print(f"HINT: GitLab indicated: {needed}", file=sys.stderr)
            print(
                "HINT: Create or edit a Project/Group access token with scope "
                "'api' (and role Developer or above on the project), then update "
                "GitHub repository secret GITLAB_PROJECT_WRITE_TOKEN.",
                file=sys.stderr,
            )
        print(raw, file=sys.stderr)
        sys.exit(1)

    print(raw, file=sys.stderr)
    sys.exit(1)


if __name__ == "__main__":
    main()