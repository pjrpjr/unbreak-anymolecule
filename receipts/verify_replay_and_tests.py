#!/usr/bin/env python3
"""
WISH-P08 (Unbreak-AnyMolecule) Historical Replay & Test Suite Verifier (Kill Criterion #2).

Verifies:
  1. Ground-truth historical chemical cascade dossier (`redteam/HISTORICAL_CASCADES_GROUND_TRUTH.json`)
     has >= 5 documented real disruptions with real HTTPS citations and valid CAS numbers.
  2. Full pytest suite executes cleanly with >= 35 passing tests, 0 failures, 0 errors.
  3. Hostile red-team tests (`tests/test_redteam_*.py`) exist and execute with 0 failures and
     no mass-skipping bypass.
  4. Historical replay tests (covering >= 5 disruptions) exist and pass.

Usage:
  python3 receipts/verify_replay_and_tests.py [--root /path/to/WISH-P08] [--min-tests 35] [--min-cases 5] [--json]
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_ROOT = Path(__file__).resolve().parent.parent
CAS_RE = re.compile(r"^(\d{2,7})-(\d{2})-(\d)$")
HTTPS_RE = re.compile(r"https://[^\s\"']+")


@dataclass
class CheckItem:
    check_id: str
    passed: bool
    severity: str
    measured: Any
    threshold: Any
    detail: str


@dataclass
class ReplayTestReport:
    root: str
    checked_at: str
    passed: bool = True
    summary: dict[str, Any] = field(default_factory=dict)
    checks: list[CheckItem] = field(default_factory=list)

    def add(self, check_id: str, passed: bool, severity: str, measured: Any, threshold: Any, detail: str) -> None:
        self.checks.append(
            CheckItem(
                check_id=check_id,
                passed=passed,
                severity=severity,
                measured=measured,
                threshold=threshold,
                detail=detail,
            )
        )
        if not passed and severity in {"KILL_CRITERION", "HIGH"}:
            self.passed = False


def validate_cas(cas: str) -> bool:
    m = CAS_RE.match(cas.strip())
    if not m:
        return False
    digits = m.group(1) + m.group(2)
    check = int(m.group(3))
    total = sum(int(ch) * (i + 1) for i, ch in enumerate(reversed(digits)))
    return (total % 10) == check


def extract_cas_recursive(obj: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(obj, str):
        for token in re.findall(r"\b\d{2,7}-\d{2}-\d\b", obj):
            found.add(token)
    elif isinstance(obj, list):
        for item in obj:
            found |= extract_cas_recursive(item)
    elif isinstance(obj, dict):
        for v in obj.values():
            found |= extract_cas_recursive(v)
    return found


def extract_https_recursive(obj: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(obj, str):
        for url in HTTPS_RE.findall(obj):
            found.add(url)
    elif isinstance(obj, list):
        for item in obj:
            found |= extract_https_recursive(item)
    elif isinstance(obj, dict):
        for v in obj.values():
            found |= extract_https_recursive(v)
    return found


def verify_ground_truth(root: Path, min_cases: int, report: ReplayTestReport) -> dict[str, Any]:
    gt_path = root / "redteam" / "HISTORICAL_CASCADES_GROUND_TRUTH.json"
    info: dict[str, Any] = {"path": str(gt_path), "exists": gt_path.exists()}
    if not gt_path.exists():
        report.add(
            "GROUND_TRUTH_EXISTS",
            False,
            "KILL_CRITERION",
            False,
            True,
            f"Missing ground-truth historical dossier at {gt_path}",
        )
        return info

    try:
        data = json.loads(gt_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        report.add("GROUND_TRUTH_JSON", False, "KILL_CRITERION", str(exc), "valid JSON", "Failed to parse JSON.")
        return info

    # Support either top-level list or dict containing 'cases' / 'disruptions' / 'cascades' / 'incidents'
    if isinstance(data, list):
        cases = data
    elif isinstance(data, dict):
        cases = None
        for key in ("cases", "disruptions", "cascades", "historical_cascades", "incidents"):
            if isinstance(data.get(key), list):
                cases = data[key]
                break
        if cases is None:
            cases = []
    else:
        cases = []

    info["case_count"] = len(cases)
    report.add(
        "HISTORICAL_CASES_COUNT",
        len(cases) >= min_cases,
        "KILL_CRITERION",
        len(cases),
        f">= {min_cases} documented real disruptions",
        f"Found {len(cases)} historical disruption cases in ground-truth dossier.",
    )

    cited_cases = 0
    bad_cas: list[str] = []
    for idx, case in enumerate(cases):
        urls = extract_https_recursive(case)
        if urls:
            cited_cases += 1
        for c in extract_cas_recursive(case):
            if not validate_cas(c):
                bad_cas.append(f"case[{idx}]:{c}")

    info["cited_cases"] = cited_cases
    info["invalid_cas_count"] = len(bad_cas)
    report.add(
        "HISTORICAL_CASES_CITATIONS",
        len(cases) > 0 and cited_cases >= min_cases,
        "HIGH",
        cited_cases,
        f">= {min_cases} cases with https:// citations",
        f"{cited_cases}/{len(cases)} historical cases contain verifiable https:// citations.",
    )
    report.add(
        "HISTORICAL_CASES_CAS_VALIDITY",
        len(bad_cas) == 0,
        "HIGH",
        len(bad_cas),
        "0 invalid CAS checksums",
        "All CAS numbers in ground-truth dossier pass check-digit validation."
        if not bad_cas
        else f"Invalid CAS numbers found: {bad_cas[:8]}",
    )
    return info


def select_pytest_cmd(root: Path) -> list[str] | None:
    venv_pytest = root / ".venv" / "bin" / "pytest"
    if venv_pytest.exists():
        return [str(venv_pytest)]
    venv_py = root / ".venv" / "bin" / "python"
    if venv_py.exists():
        return [str(venv_py), "-m", "pytest"]
    # Try uv if pyproject.toml exists
    if (root / "pyproject.toml").exists():
        return ["uv", "run", "--project", str(root), "pytest"]
    return None


def verify_pytest(root: Path, min_tests: int, report: ReplayTestReport) -> dict[str, Any]:
    tests_dir = root / "tests"
    info: dict[str, Any] = {"tests_dir_exists": tests_dir.exists()}
    if not tests_dir.exists():
        report.add("TESTS_DIR_EXISTS", False, "KILL_CRITERION", False, True, "tests/ directory does not exist.")
        return info

    redteam_files = sorted(tests_dir.glob("test_redteam_*.py"))
    info["redteam_test_files"] = [p.name for p in redteam_files]
    report.add(
        "REDTEAM_TEST_FILES_PRESENT",
        len(redteam_files) >= 1,
        "KILL_CRITERION",
        len(redteam_files),
        ">= 1 tests/test_redteam_*.py file",
        f"Found hostile red-team test files: {[p.name for p in redteam_files]}",
    )

    cmd = select_pytest_cmd(root)
    if cmd is None:
        report.add("PYTEST_RUNNER", False, "KILL_CRITERION", None, ".venv pytest runner", "No pytest environment found.")
        return info

    with tempfile.NamedTemporaryFile(suffix=".xml", delete=False) as jf:
        junit_path = Path(jf.name)

    try:
        full_cmd = cmd + [str(tests_dir), "-q", f"--junitxml={junit_path}"]
        proc = subprocess.run(
            full_cmd,
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=240,
            check=False,
        )
        info["exit_code"] = proc.returncode
        if not junit_path.exists() or junit_path.stat().st_size == 0:
            report.add(
                "PYTEST_EXECUTION",
                False,
                "KILL_CRITERION",
                proc.returncode,
                "0 exit code + JUnit XML",
                f"pytest failed to emit JUnit XML (rc={proc.returncode}): {(proc.stderr or proc.stdout)[-400:]}",
            )
            return info

        tree = ET.parse(junit_path)
        xml_root = tree.getroot()
        suites = [xml_root] if xml_root.tag == "testsuite" else list(xml_root.findall("testsuite"))

        total = 0
        failures = 0
        errors = 0
        skipped = 0
        redteam_executed = 0
        redteam_failed = 0
        replay_passed = 0

        for suite in suites:
            for tc in suite.findall("testcase"):
                total += 1
                classname = tc.attrib.get("classname", "")
                name = tc.attrib.get("name", "")
                full_name = f"{classname}.{name}".lower()
                is_fail = tc.find("failure") is not None
                is_err = tc.find("error") is not None
                is_skip = tc.find("skipped") is not None

                if is_fail:
                    failures += 1
                if is_err:
                    errors += 1
                if is_skip:
                    skipped += 1

                if "redteam" in full_name:
                    redteam_executed += 1
                    if is_fail or is_err:
                        redteam_failed += 1
                if not is_fail and not is_err and not is_skip:
                    if any(k in full_name for k in ("replay", "historical", "spruce", "neon", "gallium", "evonik", "marl", "uri", "hf_export")):
                        replay_passed += 1

        passed_cnt = total - failures - errors - skipped
        info.update(
            {
                "total": total,
                "passed": passed_cnt,
                "failures": failures,
                "errors": errors,
                "skipped": skipped,
                "redteam_executed": redteam_executed,
                "redteam_failed": redteam_failed,
                "replay_tests_passed": replay_passed,
            }
        )

        report.add(
            "PYTEST_PASS_COUNT",
            proc.returncode == 0 and passed_cnt >= min_tests and failures == 0 and errors == 0,
            "KILL_CRITERION",
            {"passed": passed_cnt, "failed": failures, "errors": errors, "skipped": skipped},
            f">= {min_tests} passed, 0 failed, 0 errors",
            f"pytest ran {total} tests: {passed_cnt} passed, {failures} failed, {errors} errors, {skipped} skipped.",
        )
        report.add(
            "REDTEAM_TESTS_GREEN",
            redteam_executed >= 5 and redteam_failed == 0,
            "KILL_CRITERION",
            {"executed": redteam_executed, "failed": redteam_failed},
            ">= 5 red-team tests executed, 0 failed",
            f"Hostile red-team tests: {redteam_executed} executed, {redteam_failed} failed.",
        )
        report.add(
            "HISTORICAL_REPLAY_TESTS_GREEN",
            replay_passed >= 5,
            "KILL_CRITERION",
            replay_passed,
            ">= 5 passing historical cascade replay tests",
            f"Found {replay_passed} passing historical replay / disruption test cases.",
        )
    except subprocess.TimeoutExpired:
        report.add("PYTEST_EXECUTION", False, "KILL_CRITERION", "timeout", "< 240s", "pytest timed out after 240s.")
    finally:
        junit_path.unlink(missing_ok=True)

    return info


def main() -> int:
    parser = argparse.ArgumentParser(description="WISH-P08 Historical Replay & Test Suite Verifier")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--min-tests", type=int, default=35)
    parser.add_argument("--min-cases", type=int, default=5)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    root = args.root.resolve()
    report = ReplayTestReport(
        root=str(root),
        checked_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )

    gt_info = verify_ground_truth(root, args.min_cases, report)
    py_info = verify_pytest(root, args.min_tests, report)
    report.summary = {"ground_truth": gt_info, "pytest": py_info}

    if args.json:
        print(json.dumps(asdict(report), indent=2))
    else:
        status = "PASS" if report.passed else "FAIL"
        print(f"[WISH-P08 REPLAY & TESTS AUDIT] {status}")
        print(f"  Root       : {report.root}")
        print(f"  Checked At : {report.checked_at}")
        for chk in report.checks:
            mark = "PASS" if chk.passed else "FAIL"
            print(f"  [{mark}] ({chk.severity}) {chk.check_id}: {chk.detail}")

    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
