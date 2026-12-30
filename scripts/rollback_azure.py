"""
Module 25: Safe Azure Container Apps Revision Rollback Helper.

Safety Rules:
- Requires an explicit `--target-revision` (never guesses or auto-picks).
- Runs in DRY-RUN mode by default; requires BOTH `--execute` and `--confirm`
  to invoke Azure CLI.
- Uses list-form subprocess execution (`shell=False`) and strict identifier
  regex validation to prevent command injection.
- Preserves immutable image tags and optionally validates health after rollback.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import urllib.error
import urllib.request
from typing import Callable, List, Optional, Sequence

_SAFE_AZURE_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{1,127}$")


def validate_identifier(value: str, field_name: str) -> str:
    cleaned = (value or "").strip()
    if not _SAFE_AZURE_NAME_RE.match(cleaned):
        raise ValueError(
            f"Invalid {field_name} '{value}'. Must contain only alphanumeric characters, dots, underscores, or hyphens."
        )
    return cleaned


def build_rollback_commands(
    *,
    resource_group: str,
    app_name: str,
    target_revision: str,
    deactivate_revision: Optional[str] = None,
) -> List[List[str]]:
    """Construct validated, shell-safe `az` commands for revision rollback."""
    rg = validate_identifier(resource_group, "resource_group")
    app = validate_identifier(app_name, "app_name")
    target = validate_identifier(target_revision, "target_revision")

    commands: List[List[str]] = [
        [
            "az",
            "containerapp",
            "revision",
            "activate",
            "--name",
            app,
            "--resource-group",
            rg,
            "--revision",
            target,
        ],
        [
            "az",
            "containerapp",
            "ingress",
            "traffic",
            "set",
            "--name",
            app,
            "--resource-group",
            rg,
            "--revision-weight",
            f"{target}=100",
        ],
    ]

    if deactivate_revision:
        bad = validate_identifier(deactivate_revision, "deactivate_revision")
        if bad == target:
            raise ValueError("deactivate_revision cannot be the same as target_revision.")
        commands.append(
            [
                "az",
                "containerapp",
                "revision",
                "deactivate",
                "--name",
                app,
                "--resource-group",
                rg,
                "--revision",
                bad,
            ]
        )

    return commands


def probe_health_url(health_url: str, timeout: float = 15.0) -> bool:
    """Return True if the provided health URL returns HTTP 200."""
    try:
        with urllib.request.urlopen(health_url, timeout=timeout) as resp:
            return int(resp.status) == 200
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def execute_rollback(
    *,
    resource_group: str,
    app_name: str,
    target_revision: str,
    deactivate_revision: Optional[str] = None,
    execute: bool = False,
    confirm: bool = False,
    health_url: Optional[str] = None,
    runner: Optional[Callable[[List[str]], int]] = None,
) -> int:
    """Validate, preview (dry-run), or execute a confirmed revision rollback."""
    commands = build_rollback_commands(
        resource_group=resource_group,
        app_name=app_name,
        target_revision=target_revision,
        deactivate_revision=deactivate_revision,
    )

    if not execute:
        print("DRY RUN — No Azure changes executed. Commands that would run:")
        for cmd in commands:
            print("  " + " ".join(cmd))
        return 0

    if not confirm:
        print(
            "ERROR: Explicit --confirm is required alongside --execute before modifying Azure revisions.",
            file=sys.stderr,
        )
        return 1

    exec_fn = runner or (lambda cmd: subprocess.run(cmd, check=False, shell=False).returncode)
    for cmd in commands:
        rc = exec_fn(cmd)
        if rc != 0:
            print(f"ERROR: Command failed (exit {rc}): {' '.join(cmd)}", file=sys.stderr)
            return rc

    if health_url:
        if probe_health_url(health_url):
            print(f"[PASS] Post-rollback health check succeeded: {health_url}")
        else:
            print(f"[FAIL] Post-rollback health check failed: {health_url}", file=sys.stderr)
            return 1

    print(f"Rollback completed to revision '{target_revision}'.")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Safe Azure Container Apps revision rollback helper (dry-run by default)."
    )
    parser.add_argument("--resource-group", required=True)
    parser.add_argument("--app-name", required=True)
    parser.add_argument("--target-revision", required=True)
    parser.add_argument("--deactivate-revision", default=None)
    parser.add_argument("--health-url", default=None)
    parser.add_argument("--execute", action="store_true", help="Execute Azure CLI commands.")
    parser.add_argument("--confirm", action="store_true", help="Explicit operator confirmation.")
    args = parser.parse_args(argv)

    try:
        return execute_rollback(
            resource_group=args.resource_group,
            app_name=args.app_name,
            target_revision=args.target_revision,
            deactivate_revision=args.deactivate_revision,
            execute=args.execute,
            confirm=args.confirm,
            health_url=args.health_url,
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
