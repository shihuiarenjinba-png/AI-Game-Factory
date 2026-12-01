"""Fail-closed hosted revision preflight for Signal Sprint.

A missing Git object or ancestry-check problem is recorded as a machine-readable
HOLD, not as a failed cloud job. Physical UIA remains blocked unless the exact
frozen product source contains the required WIN/LOSE revision.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Callable

SOURCE = "1a349faa41663c417c40710140a4d50c79b62b78"
REQUIRED_REVISION = "9ccd7ff4389b3ca0e45c8407d7369a00f4302cf2"
SHA40 = re.compile(r"^[a-f0-9]{40}$")
POSITIVE_ID = re.compile(r"^[1-9][0-9]*$")


def _record(
    status: str,
    expected_head: str | None,
    actual_head: str | None,
    actions_run_id: str | None,
    *,
    source_exists: bool | None = None,
    revision_exists: bool | None = None,
    ancestry_exit_code: int | None = None,
    failure_reason: str | None = None,
) -> dict:
    return {
        "schema": "signal-sprint-cloud-revision-preflight-v2",
        "status": status,
        "product_source": SOURCE,
        "required_revision": REQUIRED_REVISION,
        "workflow_head_sha": expected_head,
        "actual_workflow_head_sha": actual_head,
        "actions_run_id": int(actions_run_id) if isinstance(actions_run_id, str) and POSITIVE_ID.fullmatch(actions_run_id) else None,
        "source_exists": source_exists,
        "revision_exists": revision_exists,
        "ancestry_exit_code": ancestry_exit_code,
        "revision_included": status == "PASS_REVISION_INCLUDED",
        "failure_reason": failure_reason,
        "physical_gui_verified": False,
        "independent_build_verified": False,
        "product_acceptance": False,
    }


def evaluate_revision_preflight(
    git_runner: Callable = subprocess.run,
    expected_workflow_head: str | None = None,
    actions_run_id: str | None = None,
) -> dict:
    """Evaluate Git lineage without converting fixable preflight problems to job failure."""
    if not isinstance(expected_workflow_head, str) or not SHA40.fullmatch(expected_workflow_head):
        return _record("HOLD_WORKFLOW_HEAD_INVALID", expected_workflow_head, None, actions_run_id)
    if not isinstance(actions_run_id, str) or not POSITIVE_ID.fullmatch(actions_run_id):
        return _record("HOLD_ACTIONS_RUN_ID_INVALID", expected_workflow_head, None, actions_run_id)

    def call(*args):
        try:
            result = git_runner(["git", *args], capture_output=True, text=True, check=False)
        except Exception as exc:
            return None, type(exc).__name__
        if type(getattr(result, "returncode", None)) is not int:
            return None, "GIT_RETURN_CODE_INVALID"
        return result, None

    head_result, error = call("rev-parse", "HEAD")
    if error:
        return _record("HOLD_GIT_EXECUTION_ERROR", expected_workflow_head, None, actions_run_id, failure_reason=error)
    if head_result.returncode != 0:
        return _record("HOLD_WORKFLOW_HEAD_READ_FAILED", expected_workflow_head, None, actions_run_id,
                       failure_reason="GIT_REV_PARSE_EXIT_" + str(head_result.returncode))
    actual_head = str(head_result.stdout or "").strip()
    if not SHA40.fullmatch(actual_head):
        return _record("HOLD_WORKFLOW_HEAD_READ_INVALID", expected_workflow_head, actual_head, actions_run_id)
    if actual_head != expected_workflow_head:
        return _record("HOLD_WORKFLOW_HEAD_MISMATCH", expected_workflow_head, actual_head, actions_run_id)

    source_result, error = call("cat-file", "-e", SOURCE + "^{commit}")
    if error:
        return _record("HOLD_GIT_EXECUTION_ERROR", expected_workflow_head, actual_head, actions_run_id,
                       failure_reason=error)
    if source_result.returncode != 0:
        status = "HOLD_SOURCE_COMMIT_NOT_AVAILABLE" if source_result.returncode == 1 else "HOLD_SOURCE_OBJECT_CHECK_ERROR"
        return _record(status, expected_workflow_head, actual_head, actions_run_id,
                       source_exists=False, failure_reason="GIT_CAT_FILE_EXIT_" + str(source_result.returncode))

    revision_result, error = call("cat-file", "-e", REQUIRED_REVISION + "^{commit}")
    if error:
        return _record("HOLD_GIT_EXECUTION_ERROR", expected_workflow_head, actual_head, actions_run_id,
                       source_exists=True, failure_reason=error)
    if revision_result.returncode != 0:
        status = "HOLD_REQUIRED_REVISION_NOT_AVAILABLE" if revision_result.returncode == 1 else "HOLD_REVISION_OBJECT_CHECK_ERROR"
        return _record(status, expected_workflow_head, actual_head, actions_run_id,
                       source_exists=True, revision_exists=False,
                       failure_reason="GIT_CAT_FILE_EXIT_" + str(revision_result.returncode))

    ancestry_result, error = call("merge-base", "--is-ancestor", REQUIRED_REVISION, SOURCE)
    if error:
        return _record("HOLD_GIT_EXECUTION_ERROR", expected_workflow_head, actual_head, actions_run_id,
                       source_exists=True, revision_exists=True, failure_reason=error)
    if ancestry_result.returncode == 0:
        return _record("PASS_REVISION_INCLUDED", expected_workflow_head, actual_head, actions_run_id,
                       source_exists=True, revision_exists=True, ancestry_exit_code=0)
    if ancestry_result.returncode == 1:
        return _record("HOLD_REVISION_NOT_IN_FROZEN_SOURCE", expected_workflow_head, actual_head, actions_run_id,
                       source_exists=True, revision_exists=True, ancestry_exit_code=1)
    return _record("HOLD_REVISION_ANCESTRY_CHECK_ERROR", expected_workflow_head, actual_head, actions_run_id,
                   source_exists=True, revision_exists=True, ancestry_exit_code=ancestry_result.returncode,
                   failure_reason="GIT_MERGE_BASE_EXIT_" + str(ancestry_result.returncode))


def write_evidence(record: dict, output_path: str | Path, github_output_path: str | None = None) -> None:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    if github_output_path:
        with open(github_output_path, "a", encoding="utf-8") as output:
            output.write("revision_included=" + ("true" if record["revision_included"] else "false") + "\n")
            output.write("preflight_status=" + record["status"] + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--expected-workflow-head", default=os.environ.get("EXPECTED_WORKFLOW_HEAD") or os.environ.get("GITHUB_SHA"))
    parser.add_argument("--actions-run-id", default=os.environ.get("ACTIONS_RUN_ID") or os.environ.get("GITHUB_RUN_ID"))
    parser.add_argument("--github-output", default=os.environ.get("GITHUB_OUTPUT"))
    args = parser.parse_args(argv)
    record = evaluate_revision_preflight(
        expected_workflow_head=args.expected_workflow_head,
        actions_run_id=args.actions_run_id,
    )
    write_evidence(record, args.output, args.github_output)
    print(record["status"])
    # All lineage/preflight states are evidence-bearing PASS/HOLD records.
    # Only failure to write the receipt itself is an infrastructure failure.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
