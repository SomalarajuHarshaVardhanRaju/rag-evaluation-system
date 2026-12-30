"""
Module 25: Release Readiness Checker.

Verifies production release criteria without fabricating results:
1. Automated test results (JUnit XML report)
2. RAGAS quality regression gate status
3. Docker image build availability (optional, via `docker image inspect`)
4. Required environment configuration (names only — never prints secret values)
5. API health and readiness probes (optional, via `--api-url`)
6. Security scan results (`pip-audit` JSON report)
7. SLO compliance where telemetry data exists
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

PROJECT_ROOT = Path(__file__).resolve().parent.parent

from src.api_auth import is_auth_configured
from src.regression_gate import DEFAULT_REPORT_PATH, ReportLoadError, evaluate_report
from src.slo_engine import evaluate_slos


@dataclass(frozen=True)
class ReadinessCheck:
    name: str
    status: str  # "PASS" | "FAIL" | "UNAVAILABLE"
    required: bool
    detail: str


def check_junit_tests(junit_path: Path) -> ReadinessCheck:
    if not junit_path.exists():
        return ReadinessCheck(
            name="automated_tests",
            status="UNAVAILABLE",
            required=True,
            detail=f"JUnit XML report not found: {junit_path}",
        )
    try:
        root = ET.parse(str(junit_path)).getroot()
        suites = [root] if root.tag == "testsuite" else list(root.findall("testsuite"))
        total = sum(int(s.attrib.get("tests", 0)) for s in suites)
        failures = sum(int(s.attrib.get("failures", 0)) for s in suites)
        errors = sum(int(s.attrib.get("errors", 0)) for s in suites)
    except Exception as exc:
        return ReadinessCheck(
            name="automated_tests",
            status="FAIL",
            required=True,
            detail=f"Failed to parse JUnit XML: {exc}",
        )

    if total == 0:
        return ReadinessCheck("automated_tests", "FAIL", True, "JUnit XML reports 0 tests executed.")
    if failures > 0 or errors > 0:
        return ReadinessCheck(
            "automated_tests",
            "FAIL",
            True,
            f"Tests failed: total={total}, failures={failures}, errors={errors}.",
        )
    return ReadinessCheck("automated_tests", "PASS", True, f"All {total} tests passed.")


def check_regression_gate(report_path: Path) -> ReadinessCheck:
    try:
        result = evaluate_report(report_path)
    except ReportLoadError as exc:
        return ReadinessCheck("regression_gate", "FAIL", True, str(exc))

    if result.passed:
        return ReadinessCheck(
            "regression_gate",
            "PASS",
            True,
            "All RAGAS regression gate thresholds passed.",
        )
    return ReadinessCheck(
        "regression_gate",
        "FAIL",
        True,
        "Gate failed: " + "; ".join(result.errors),
    )


def check_docker_images(images: Sequence[str]) -> ReadinessCheck:
    missing: List[str] = []
    for image in images:
        try:
            proc = subprocess.run(
                ["docker", "image", "inspect", image],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                shell=False,
                timeout=10,
            )
            if proc.returncode != 0:
                missing.append(image)
        except (OSError, subprocess.TimeoutExpired):
            return ReadinessCheck(
                "docker_images",
                "UNAVAILABLE",
                False,
                "Docker CLI/daemon unavailable to inspect local images.",
            )

    if missing:
        return ReadinessCheck(
            "docker_images",
            "FAIL",
            True,
            f"Missing built image(s): {', '.join(missing)}",
        )
    return ReadinessCheck(
        "docker_images",
        "PASS",
        True,
        f"Verified image(s): {', '.join(images)}",
    )


def check_environment_config() -> ReadinessCheck:
    missing: List[str] = []
    if not os.getenv("GOOGLE_API_KEY", "").strip():
        missing.append("GOOGLE_API_KEY")
    if not is_auth_configured():
        missing.append("RAG_API_KEY")

    if missing:
        return ReadinessCheck(
            "environment_config",
            "FAIL",
            True,
            f"Missing required environment variable(s): {', '.join(missing)}",
        )
    return ReadinessCheck(
        "environment_config",
        "PASS",
        True,
        "Required API credentials are configured (values not printed).",
    )


def check_api_probes(api_url: Optional[str]) -> ReadinessCheck:
    if not api_url:
        return ReadinessCheck(
            "api_health_readiness",
            "UNAVAILABLE",
            False,
            "No --api-url provided; live HTTP probe skipped.",
        )
    clean_url = api_url.rstrip("/")
    for endpoint in ("/health", "/ready"):
        target = f"{clean_url}{endpoint}"
        try:
            with urllib.request.urlopen(target, timeout=10) as resp:
                if int(resp.status) != 200:
                    return ReadinessCheck(
                        "api_health_readiness",
                        "FAIL",
                        True,
                        f"{target} returned HTTP {resp.status}.",
                    )
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return ReadinessCheck(
                "api_health_readiness",
                "FAIL",
                True,
                f"{target} probe failed: {exc}",
            )
    return ReadinessCheck(
        "api_health_readiness",
        "PASS",
        True,
        f"{clean_url}/health and /ready returned HTTP 200.",
    )


def check_security_scan(pip_audit_path: Path) -> ReadinessCheck:
    if not pip_audit_path.exists():
        return ReadinessCheck(
            "security_scan",
            "UNAVAILABLE",
            False,
            f"pip-audit JSON report not found: {pip_audit_path}",
        )
    try:
        raw = json.loads(pip_audit_path.read_text(encoding="utf-8"))
        deps = raw.get("dependencies", []) if isinstance(raw, dict) else []
        vuln_count = sum(len(dep.get("vulns", [])) for dep in deps if isinstance(dep, dict))
    except Exception as exc:
        return ReadinessCheck(
            "security_scan",
            "FAIL",
            True,
            f"Malformed pip-audit report: {exc}",
        )

    if vuln_count > 0:
        return ReadinessCheck(
            "security_scan",
            "FAIL",
            True,
            f"pip-audit reported {vuln_count} vulnerability/vulnerabilities.",
        )
    return ReadinessCheck(
        "security_scan",
        "PASS",
        True,
        "Zero known vulnerabilities in pip-audit report.",
    )


def check_slo_compliance(
    db_path: Optional[Path] = None,
    slo_config_path: Optional[Path] = None,
) -> ReadinessCheck:
    report = evaluate_slos(db_path=db_path, config_path=slo_config_path)
    overall = report["overall_status"]
    if overall == "NO_DATA":
        return ReadinessCheck(
            "slo_compliance",
            "UNAVAILABLE",
            False,
            "No telemetry data available in observability DB yet (SLO not fabricated).",
        )
    if overall == "BREACH":
        return ReadinessCheck(
            "slo_compliance",
            "FAIL",
            True,
            "SLO breach(es) detected: " + ", ".join(report["breaches"]),
        )
    return ReadinessCheck(
        "slo_compliance",
        "PASS",
        True,
        f"All measured SLOs within target ({report['window_days']}d window).",
    )


def run_release_readiness(
    *,
    junit_path: Path = PROJECT_ROOT / "test-results" / "pytest-junit.xml",
    regression_report_path: Path = DEFAULT_REPORT_PATH,
    pip_audit_path: Path = PROJECT_ROOT / "security-reports" / "pip-audit.json",
    docker_images: Sequence[str] = ("rag-evaluation-api:ci", "rag-evaluation-ui:ci"),
    skip_docker: bool = False,
    api_url: Optional[str] = None,
    obs_db_path: Optional[Path] = None,
    slo_config_path: Optional[Path] = None,
) -> Dict[str, Any]:
    checks: List[ReadinessCheck] = [
        check_junit_tests(junit_path),
        check_regression_gate(regression_report_path),
        check_environment_config(),
        check_security_scan(pip_audit_path),
        check_slo_compliance(db_path=obs_db_path, slo_config_path=slo_config_path),
        check_api_probes(api_url),
    ]
    if not skip_docker:
        checks.append(check_docker_images(docker_images))

    has_required_failure = any(
        check.required and check.status == "FAIL" for check in checks
    )
    has_required_missing = any(
        check.required and check.status == "UNAVAILABLE" for check in checks
    )
    ready = not has_required_failure and not has_required_missing

    return {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "ready": ready,
        "status": "READY" if ready else "NOT_READY",
        "checks": [asdict(c) for c in checks],
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Check production release readiness.")
    parser.add_argument("--junit", type=Path, default=PROJECT_ROOT / "test-results" / "pytest-junit.xml")
    parser.add_argument("--regression-report", type=Path, default=DEFAULT_REPORT_PATH)
    parser.add_argument("--pip-audit", type=Path, default=PROJECT_ROOT / "security-reports" / "pip-audit.json")
    parser.add_argument("--api-url", default=None)
    parser.add_argument("--db", type=Path, default=None)
    parser.add_argument("--skip-docker", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    result = run_release_readiness(
        junit_path=args.junit,
        regression_report_path=args.regression_report,
        pip_audit_path=args.pip_audit,
        skip_docker=args.skip_docker,
        api_url=args.api_url,
        obs_db_path=args.db,
    )

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print("=" * 78)
        print(f"RELEASE READINESS: {result['status']}")
        print("=" * 78)
        for chk in result["checks"]:
            req = "REQ" if chk["required"] else "OPT"
            print(f"[{chk['status']:<11}] ({req}) {chk['name']:<24} — {chk['detail']}")
        print("=" * 78)

    return 0 if result["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
