"""Cloud-only negative/positive provenance contract fixture; never certifies a real EXE or GUI."""
import hashlib
import os
import json
import pathlib
import re
import sys
import traceback
from urllib.parse import urlsplit

REPO = "shihuiarenjinba-png/AI-Game-Factory"
PR30 = "a377043d3c9ab0c71d9a100cdb841dd7000313b9"
SOURCE = "1a349faa41663c417c40710140a4d50c79b62b78"
HEAD = "9ccd7ff4389b3ca0e45c8407d7369a00f4302cf2"
BUTTONS = {
    "EN": ["Start / Retry (R)", "Undo (U)", "Save (Ctrl+S)", "Load (L)", "日本語 (J)"],
    "JP": ["開始 / 再挑戦 (R)", "1手戻す (U)", "保存 (Ctrl+S)", "読込 (L)", "English (J)"],
}
LOST = {"EN": "LOST", "JP": "失敗"}

def validate(receipt, exe, expected_sha, expected_source):
    digest = hashlib.sha256(exe).hexdigest()
    assert re.fullmatch(r"[a-f0-9]{64}", expected_sha), "expected SHA format"
    assert digest == expected_sha, "EXE_SHA_MISMATCH"
    assert isinstance(receipt.get("exe_sha256"), str) and re.fullmatch(r"[a-fA-F0-9]{64}", receipt["exe_sha256"]), "RECEIPT_SHA_INVALID"
    assert receipt["exe_sha256"].lower() == digest, "RECEIPT_SHA_MISMATCH"
    assert isinstance(receipt.get("source_commit"), str) and re.fullmatch(r"[a-f0-9]{40}", receipt["source_commit"]), "RECEIPT_SOURCE_INVALID"
    assert receipt["source_commit"] == expected_source, "SOURCE_MISMATCH"
    assert isinstance(receipt.get("build_run_url"), str) and receipt["build_run_url"], "BUILD_RUN_URL_INVALID"
    url = urlsplit(receipt["build_run_url"])
    assert (url.scheme, url.hostname, url.port, url.username, url.password) == ("https", "github.com", None, None, None), "UNTRUSTED_URL"
    assert not url.query and not url.fragment, "URL_EXTRAS"
    assert re.fullmatch(rf"/{REPO}/actions/runs/[1-9][0-9]*", url.path), "RUN_PATH"
    return digest

def negative(label, fn):
    try:
        fn()
    except (AssertionError, ValueError, KeyError):
        return {"case": label, "result": "PASS_REJECTED"}
    raise AssertionError("NEGATIVE_ACCEPTED:" + label)

def assert_gate_contract(gate):
    for language in ("EN", "JP"):
        assert len(BUTTONS[language]) == len(set(BUTTONS[language])) == 5
        for name in BUTTONS[language]:
            assert "'" + name + "'" in gate, "UIA_BUTTON_CONTRACT_MISSING:" + language + ":" + name
        assert LOST[language] in gate, "UIA_LOST_LABEL_MISSING:" + language


def assert_independent_verifier_with_mock_api(results):
    """Execute verifier against deterministic API/ZIP bytes, never a real GitHub build."""
    import importlib.util
    import io
    import tempfile
    import zipfile
    spec = importlib.util.spec_from_file_location("independent_build", "qa/signal_sprint_independent_build_verify.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    exe = b"synthetic-test-exe-only"
    sha = hashlib.sha256(exe).hexdigest()
    run_id, artifact_id, member = 123456, 789012, "build/SignalSprint.exe"
    build_commit = "b" * 40
    url = f"https://github.com/{REPO}/actions/runs/{run_id}"
    receipt = {"source_commit": SOURCE, "build_commit": build_commit, "ux_revision": HEAD, "exe_sha256": sha, "build_run_url": url,
               "artifact_id": artifact_id, "artifact_exe_path": member, "build_workflow_id": 427222317,
               "build_job_id": 123789, "build_job_name": "windows-frozen-source-exe", "build_workflow_path": ".github/workflows/signal-sprint-gdk-build.yml", "compiled_source_commit": SOURCE}
    run = {"id": run_id, "repository": {"full_name": REPO},
           "status": "completed", "conclusion": "success", "head_sha": build_commit, "workflow_id": 427222317}
    workflow = {"id": 427222317, "path": ".github/workflows/signal-sprint-gdk-build.yml"}
    artifact = {"id": artifact_id, "expired": False,
                "workflow_run": {"id": run_id, "head_sha": build_commit}}
    def archive_for(data):
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as z:
            z.writestr(member, data)
        return output.getvalue()
    archive = archive_for(exe)
    good_jobs = {"jobs": [{"id": 123789, "run_id": run_id, "name": "windows-frozen-source-exe", "status": "completed", "conclusion": "success", "head_sha": build_commit}]}
    def make_fetch(run_obj, artifact_obj, zip_bytes, jobs_obj=good_jobs, workflow_obj=workflow):
        def fetch(url, token, accept="application/vnd.github+json"):
            if url.startswith(f"{module.API}/compare/"):
                base = url.split("/compare/",1)[1].split("...",1)[0]
                return json.dumps({"status":"ahead","merge_base_commit":{"sha":base}}).encode()
            if url == f"{module.API}/actions/workflows/427222317":
                return json.dumps(workflow_obj).encode()
            if url == f"{module.API}/actions/runs/{run_id}/jobs?per_page=100":
                return json.dumps(jobs_obj).encode()
            if url == f"{module.API}/actions/runs/{run_id}":
                return json.dumps(run_obj).encode()
            if url == f"{module.API}/actions/artifacts/{artifact_id}":
                return json.dumps(artifact_obj).encode()
            if url == f"{module.API}/actions/artifacts/{artifact_id}/zip":
                return zip_bytes
            raise AssertionError("UNEXPECTED_API_URL")
        return fetch
    with tempfile.TemporaryDirectory() as temp:
        exe_path = pathlib.Path(temp) / "synthetic.exe"
        exe_path.write_bytes(exe)
        fetch = make_fetch(run, artifact, archive)
        good = module.verify(receipt, exe_path, "mock-token", fetch=fetch)
        assert good["status"] == "PASS_INDEPENDENT_BUILD_ONLY"
        assert good["exe_sha256"] == sha and good["physical_gui_verified"] is False
        results.append({"case": "mock API run/artifact/EXE positive", "result": "PASS_SYNTHETIC"})
        mutations = [
            ("failed build run", receipt, {**run, "conclusion": "failure"}, artifact, archive, exe),
            ("in-progress build run", receipt, {**run, "status": "in_progress", "conclusion": None}, artifact, archive, exe),
            ("completed run without success conclusion", receipt, {**run, "status": "completed", "conclusion": None}, artifact, archive, exe),
            ("wrong run build commit", receipt, {**run, "head_sha": HEAD}, artifact, archive, exe),
            ("artifact belongs to other run", receipt, run, {**artifact, "workflow_run": {"id": run_id + 1, "head_sha": SOURCE}}, archive, exe),
            ("artifact build commit mismatch", receipt, run, {**artifact, "workflow_run": {"id": run_id, "head_sha": HEAD}}, archive, exe),
            ("tampered artifact EXE", receipt, run, artifact, archive_for(exe + b"tampered"), exe),
            ("tampered local EXE", receipt, run, artifact, archive, exe + b"tampered"),
            ("expired artifact", receipt, run, {**artifact, "expired": True}, archive, exe),
            ("wrong run repository", receipt, {**run, "repository": {"full_name": "other/repo"}}, artifact, archive, exe),
            ("wrong artifact id", {**receipt, "artifact_id": artifact_id + 1}, run, artifact, archive, exe),
            ("missing artifact path", {**receipt, "artifact_exe_path": "missing.exe"}, run, artifact, archive, exe),
        ]
        for label, candidate, run_obj, art_obj, zipped, local in mutations:
            exe_path.write_bytes(local)
            results.append(negative("mock API " + label, lambda c=candidate, r=run_obj, a=art_obj, z=zipped:
                module.verify(c, exe_path, "mock-token", fetch=make_fetch(r, a, z))))
        exe_path.write_bytes(exe)
        bad_jobs = [
            {"jobs": []},
            {"jobs": [{**good_jobs["jobs"][0], "conclusion": "failure"}]},
            {"jobs": [{**good_jobs["jobs"][0], "status": "in_progress", "conclusion": None}]},
            {"jobs": [{**good_jobs["jobs"][0], "head_sha": HEAD}]},
            {"jobs": [{**good_jobs["jobs"][0], "name": "unrelated-job"}]},
            {"jobs": [{**good_jobs["jobs"][0]}, {**good_jobs["jobs"][0]}]},
        ]
        for label, candidate in [
            ("missing build job", bad_jobs[0]),
            ("failed build job", bad_jobs[1]),
            ("in-progress build job", bad_jobs[2]),
            ("wrong build job head", bad_jobs[3]),
            ("wrong build job name", bad_jobs[4]),
            ("duplicate build job id", bad_jobs[5]),
        ]:
            results.append(negative("mock API " + label, lambda j=candidate:
                module.verify(receipt, exe_path, "mock-token", fetch=make_fetch(run, artifact, archive, j))))
        results.append(negative("mock API wrong workflow id", lambda:
            module.verify({**receipt, "build_workflow_id": 999}, exe_path, "mock-token", fetch=make_fetch(run, artifact, archive))))
        results.append(negative("mock API prototype EXE workflow rejected as GDK", lambda:
            module.verify(receipt, exe_path, "mock-token", fetch=make_fetch(
                run, artifact, archive,
                workflow_obj={"id": 427222317, "path": module.PROTOTYPE_WORKFLOW_PATH}))))
        results.append(negative("mock API wrong compiled source", lambda:
            module.verify({**receipt, "compiled_source_commit": HEAD}, exe_path, "mock-token", fetch=make_fetch(run, artifact, archive))))

def assert_exact_head_ancestry(expected_head):
    """Verify the checked-out commit contains both immutable source and UX revision."""
    import subprocess
    def git(*args):
        proc = subprocess.run(["git", *args], text=True, capture_output=True)
        if proc.returncode != 0:
            raise AssertionError("GIT_PROVENANCE_CHECK_FAILED:" + " ".join(args) + ":" + proc.stderr.strip())
        return proc.stdout.strip()
    actual = git("rev-parse", "HEAD")
    assert re.fullmatch(r"[a-f0-9]{40}", expected_head or ""), "EXPECTED_HEAD_MISSING_OR_INVALID"
    assert actual == expected_head, "CLOUD_CHECKOUT_NOT_EXACT_HEAD"
    # Preserve immutable PR30 and verify the full source lineage.
    for label, ancestor, descendant in (
        ("PR30 fixed source", PR30, SOURCE),
        ("fixed product source", SOURCE, actual),
        ("WIN_LOSE UX revision", HEAD, actual),
    ):
        git("cat-file", "-e", ancestor + "^{commit}")
        proc = subprocess.run(["git", "merge-base", "--is-ancestor", ancestor, descendant],
                              text=True, capture_output=True)
        assert proc.returncode == 0, "REVISION_NOT_INCLUDED:" + label + ":" + ancestor
    return {"actual_head": actual, "pr30_fixed_source": PR30,
            "pr30_to_product_source_verified": True, "fixed_source_ancestor": SOURCE,
            "win_lose_revision_ancestor": HEAD, "ancestry_verified": True}


def run_checks(results):
    exe = b"synthetic-fixture-only-not-a-shipping-executable"
    digest = hashlib.sha256(exe).hexdigest()
    receipt = {"source_commit": SOURCE, "exe_sha256": digest, "build_run_url": f"https://github.com/{REPO}/actions/runs/123456"}
    results.append({"case": "matching synthetic receipt", "result": "PASS_SYNTHETIC", "sha256": validate(receipt, exe, digest, SOURCE)})
    for name, update in [
        ("tampered exe", {"exe": exe + b"x"}),
        ("wrong expected SHA", {"expected_sha": "0" * 64}),
        ("wrong receipt SHA", {"receipt": {**receipt, "exe_sha256": "0" * 64}}),
        ("short receipt SHA", {"receipt": {**receipt, "exe_sha256": "abc"}}),
        ("nonstring receipt SHA", {"receipt": {**receipt, "exe_sha256": None}}),
        ("nonstring source", {"receipt": {**receipt, "source_commit": None}}),
        ("nonstring build URL", {"receipt": {**receipt, "build_run_url": None}}),
        ("wrong source", {"receipt": {**receipt, "source_commit": HEAD}}),
        ("spoofed host", {"receipt": {**receipt, "build_run_url": f"https://github.com.evil.test/{REPO}/actions/runs/123456"}}),
        ("wrong repository", {"receipt": {**receipt, "build_run_url": "https://github.com/other/repo/actions/runs/123456"}}),
        ("query suffix", {"receipt": {**receipt, "build_run_url": receipt["build_run_url"] + "?x=1"}}),
        ("invalid run id", {"receipt": {**receipt, "build_run_url": f"https://github.com/{REPO}/actions/runs/0"}}),
        ("missing receipt sha", {"receipt": {"source_commit": SOURCE, "build_run_url": receipt["build_run_url"]}}),
        ("http scheme", {"receipt": {**receipt, "build_run_url": f"http://github.com/{REPO}/actions/runs/123456"}}),
        ("userinfo spoof", {"receipt": {**receipt, "build_run_url": f"https://attacker@github.com/{REPO}/actions/runs/123456"}}),
        ("fragment suffix", {"receipt": {**receipt, "build_run_url": receipt["build_run_url"] + "#artifact"}}),
        ("malformed expected sha", {"expected_sha": "not-a-sha"}),
        ("missing build run url", {"receipt": {"source_commit": SOURCE, "exe_sha256": digest}}),
        ("empty build run url", {"receipt": {**receipt, "build_run_url": ""}}),
        ("missing source commit", {"receipt": {"exe_sha256": digest, "build_run_url": receipt["build_run_url"]}}),
        ("trailing slash", {"receipt": {**receipt, "build_run_url": receipt["build_run_url"] + "/"}}),
        ("explicit alternate port", {"receipt": {**receipt, "build_run_url": f"https://github.com:444/{REPO}/actions/runs/123456"}}),
        ("wrong actions route", {"receipt": {**receipt, "build_run_url": f"https://github.com/{REPO}/actions/workflows/123456"}}),
        ("wrong product source", {"expected_source": HEAD}),
        ("uppercase expected hash", {"expected_sha": digest.upper()}),
        ("wrong receipt source length", {"receipt": {**receipt, "source_commit": SOURCE[:-1]}}),
        ("encoded repository path", {"receipt": {**receipt, "build_run_url": f"https://github.com/{REPO.replace('/', '%2F')}/actions/runs/123456"}}),
        ("URL path traversal", {"receipt": {**receipt, "build_run_url": f"https://github.com/{REPO}/actions/runs/../123456"}}),
    ]:
        kwargs = {"receipt": receipt, "exe": exe, "expected_sha": digest, "expected_source": SOURCE}
        kwargs.update(update)
        results.append(negative(name, lambda kw=kwargs: validate(**kw)))
    assert_independent_verifier_with_mock_api(results)
    # Keep the cloud fixture aligned with the actual Windows preflight contract.
    workflow = pathlib.Path(".github/workflows/signal-sprint-windows-uia-evidence.yml").read_text(encoding="utf-8")
    assert "$productSource = '" + SOURCE + "'" in workflow, "WORKFLOW_PRODUCT_SOURCE_DRIFT"
    assert SOURCE != HEAD, "PRODUCT_SOURCE_REFERENCE_ALIGNMENT_CHANGED_REVIEW_REQUIRED"
    assert "signal-sprint-cloud-provenance-fixture" in workflow, "CLOUD_ARTIFACT_UPLOAD_MISSING"
    assert "signal-sprint-uia-receipt" in workflow, "WINDOWS_ARTIFACT_UPLOAD_MISSING"
    # Assert evidence upload semantics, not merely artifact-name strings.
    cloud_job = workflow.split("  cloud-provenance-fixture:", 1)[1].split("  bilingual-uia:", 1)[0]
    windows_job = workflow.split("  bilingual-uia:", 1)[1]
    assert "runs-on: ubuntu-latest" in cloud_job, "CLOUD_JOB_NOT_HOSTED"
    assert "python3 qa/signal_sprint_cloud_provenance_fixture.py" in cloud_job, "CLOUD_FIXTURE_NOT_EXECUTED"
    assert "if: always()" in cloud_job, "CLOUD_FAILURE_EVIDENCE_NOT_GUARANTEED"
    assert "if-no-files-found: error" in cloud_job, "CLOUD_MISSING_EVIDENCE_NOT_FATAL"
    assert "path: evidence/cloud-provenance-fixture.json" in cloud_job, "CLOUD_EVIDENCE_PATH_DRIFT"
    assert "self-hosted, Windows, interactive-desktop, signal-sprint-gdk" in windows_job, "GDK_RUNNER_CONTRACT_DRIFT"
    assert "qa/signal_sprint_uia_dynamic_gate.ps1" in windows_job, "WINDOWS_UIA_GATE_NOT_EXECUTED"
    assert "if: always()" in windows_job, "WINDOWS_FAILURE_EVIDENCE_NOT_GUARANTEED"
    # A green synthetic fixture must not hide removal of real Windows provenance guards.
    required_preflight = {
        "exact dispatch HEAD": "DISPATCH_HEAD_MISMATCH",
        "checkout HEAD": "CHECKOUT_HEAD_MISMATCH",
        "EXE file hash": "Get-FileHash -LiteralPath $env:EXE_PATH -Algorithm SHA256",
        "EXE expected hash": "EXE_SHA256_MISMATCH",
        "build receipt file": "BUILD_RECEIPT_MISSING",
        "receipt file SHA calculation": "Get-FileHash -LiteralPath $env:BUILD_RECEIPT_PATH -Algorithm SHA256",
        "receipt SHA evidence field": "build_receipt_sha256=$receiptFileSha",
        "build receipt source": "BUILD_SOURCE_MISMATCH",
        "build receipt EXE hash": "BUILD_RECEIPT_EXE_SHA_MISMATCH",
        "trusted build run": "BUILD_RUN_URL_INVALID_OR_UNTRUSTED",
        "independent build disclaimer": "RECEIPT_MATCHED_NOT_INDEPENDENTLY_VERIFIED",
        "physical GUI disclaimer": "NOT_YET_TESTED",
    }
    for label, token in required_preflight.items():
        assert token in windows_job, "WINDOWS_PREFLIGHT_GUARD_MISSING:" + label
        results.append({"case": "Windows preflight guard " + label, "result": "PASS_STATIC_ONLY"})
    assert "if: github.event_name == 'workflow_dispatch'" in windows_job, "UIA_MUST_REQUIRE_DISPATCH"
    assert "if-no-files-found: warn" in windows_job, "WINDOWS_FAILURE_EVIDENCE_POLICY_DRIFT"
    # The Windows binding must reject incomplete, duplicated, or cross-language UIA evidence.
    # Static checks only: these do not certify a physical GUI run or an independent build.
    binding_guards = {
        "receipt status and total": "UIA_NOT_PASS_OR_INCOMPLETE",
        "source label binding": "UIA_SOURCE_LABEL_MISMATCH",
        "measured EXE hash binding": "UIA_EXE_SHA_NOT_PREFLIGHT_SHA",
        "per-language semantic side effects": "UIA_LANGUAGE_COVERAGE_OR_SEMANTIC_FAILURE",
        "exact button set and duplicate rejection": "UIA_BUTTON_EXACT_SET_OR_DUPLICATE",
        "localized LOST nodes": "UIA_LOCALIZED_LOST_NOT_OBSERVED",
        "independent build verified in UIA binding": "independent_build_verified=$true",
        "independent run and EXE binding": "INDEPENDENT_BUILD_UIA_BINDING_MISMATCH",
        "independent build failure": "INDEPENDENT_BUILD_NOT_VERIFIED",
    }
    for label, token in binding_guards.items():
        assert token in windows_job, "WINDOWS_UIA_BINDING_GUARD_MISSING:" + label
        results.append({"case": "Windows UIA binding guard " + label, "result": "PASS_STATIC_ONLY"})
    # Mutation-test the Windows receipt-binding contract itself. A static green
    # fixture must fail when a critical receipt guard is removed from the workflow.
    def assert_binding_contract(candidate):
        for label, token in binding_guards.items():
            assert token in candidate, "WINDOWS_UIA_BINDING_GUARD_MISSING:" + label
    for label, token in binding_guards.items():
        changed = windows_job.replace(token, "REMOVED_BY_MUTATION_TEST")
        assert changed != windows_job, "BINDING_MUTATION_NO_EFFECT:" + label
        results.append(negative("Windows binding mutation reject " + label,
                                lambda candidate=changed: assert_binding_contract(candidate)))
    assert "signal-sprint-uia-hash-binding-v1" in windows_job, "UIA_BINDING_SCHEMA_MISSING"
    assert "path: evidence/" in windows_job, "UIA_BINDING_ARTIFACT_PATH_MISSING"
    assert "PASS_HASH_BOUND_INDEPENDENT_BUILD_AND_PHYSICAL_UIA" in windows_job, "UIA_INDEPENDENCE_BINDING_MISSING"
    assert "qa/signal_sprint_independent_build_verify.py" in windows_job, "INDEPENDENT_VERIFIER_NOT_EXECUTED"
    assert "actions: read" in workflow, "GITHUB_ACTIONS_READ_PERMISSION_MISSING"
    verifier = pathlib.Path("qa/signal_sprint_independent_build_verify.py").read_text(encoding="utf-8")
    for token in ("RUN_NOT_SUCCESS", "RUN_BUILD_COMMIT_MISMATCH", "BUILD_WORKFLOW_ID_MISMATCH", "BUILD_WORKFLOW_PATH_IDENTITY_MISMATCH", "WINDOWS_EXE_PROTOTYPE_NOT_GDK_BUILD", "BUILD_JOB_ID_NOT_UNIQUE_OR_MISSING", "BUILD_JOB_NOT_SUCCESS", "BUILD_JOB_HEAD_SHA_MISMATCH", "COMPILED_SOURCE_COMMIT_MISMATCH", "ARTIFACT_RUN_MISMATCH", "ARTIFACT_BUILD_COMMIT_MISMATCH", "BUILD_COMMIT_ANCESTRY_MISMATCH", "ARTIFACT_EXE_SHA_MISMATCH", "LOCAL_EXE_SHA_MISMATCH", "PASS_INDEPENDENT_BUILD_ONLY"):
        assert token in verifier, "INDEPENDENT_VERIFIER_GUARD_MISSING:" + token
    results.append({"case": "workflow source and evidence upload contract", "result": "PASS_STATIC_ONLY"})
    # Check the real UIA gate source, not only self-declared fixture constants.
    gate = pathlib.Path("qa/signal_sprint_uia_dynamic_gate.ps1").read_text(encoding="utf-8")
    assert_gate_contract(gate)
    for language in ("EN", "JP"):
        results.append({"case": language + " 5-button/LOST source contract", "result": "PASS_STATIC_ONLY"})
    # Each mutation must make the complete contract validator fail, not just
    # reduce the number of occurrences of a string.
    for language in ("EN", "JP"):
        for label in [*BUTTONS[language], LOST[language]]:
            needle = "'" + label + "'" if label in BUTTONS[language] else label
            assert needle in gate, "MISSING_CONTRACT:" + language + ":" + label
            mutated = gate.replace(needle, "REMOVED_BY_FIXTURE")
            assert mutated != gate, "MUTATION_DID_NOT_REMOVE:" + label
            results.append(negative(language + " mutation reject " + label,
                                    lambda changed=mutated: assert_gate_contract(changed)))
    for assertion in ("BILINGUAL_BUTTON_COVERAGE_INCOMPLETE", "LOST_UIA_NOT_OBSERVED",
                      "ACTION_SEMANTIC_STATE_NOT_OBSERVABLE", "side_effect_verified",
                      "GetCurrentPattern", "Invoke()", "lost_uia_nodes"):
        assert assertion in gate, "UIA_ASSERTION_MISSING:" + assertion
    results.append({"case": "dynamic UIA semantic assertions present", "result": "PASS_STATIC_ONLY"})
def main():
    results = []
    status = "FAIL"
    failure = None
    try:
        expected_head = os.environ.get("EXPECTED_HEAD")
        if expected_head is not None:
            assert re.fullmatch(r"[a-f0-9]{40}", expected_head), "WORKFLOW_HEAD_INVALID"
        actions_run_id = os.environ.get("ACTIONS_RUN_ID")
        if actions_run_id is not None:
            assert re.fullmatch(r"[1-9][0-9]*", actions_run_id), "ACTIONS_RUN_ID_INVALID"
        ancestry = assert_exact_head_ancestry(expected_head) if expected_head is not None else None
        if ancestry is not None:
            results.append({"case": "exact checkout and immutable source/revision ancestry", "result": "PASS_GIT_OBJECT_VERIFIED", **ancestry})
        run_checks(results)
        status = "PASS"
    except Exception as exc:
        failure = {"type": type(exc).__name__, "message": str(exc),
                   "traceback": traceback.format_exc(limit=8)}
    finally:
        out = pathlib.Path("evidence")
        out.mkdir(parents=True, exist_ok=True)
        (out / "cloud-provenance-fixture.json").write_text(json.dumps({
            "workflow_head": os.environ.get("EXPECTED_HEAD"),
            "actions_run_id": os.environ.get("ACTIONS_RUN_ID"),
            "fixture_source_sha256": hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest(),
            "uia_gate_source_sha256": hashlib.sha256(pathlib.Path("qa/signal_sprint_uia_dynamic_gate.ps1").read_bytes()).hexdigest(),
            "schema": "signal-sprint-cloud-fixture-v2",
            "status": status, "failure": failure,
            "pr30_fixed_source": PR30, "product_source": SOURCE, "reference_win_lose_head": HEAD,
            "source_alignment": ("VERIFIED_PR30_TO_PRODUCT_AND_UX_ANCESTRY"
                                 if ancestry is not None and ancestry.get("pr30_to_product_source_verified")
                                 else "UNVERIFIED"),
            "functional_gate": "HOLD_REAL_WINDOWS_UIA",
            "delivery_gate": "HOLD_GDK_PACKAGE",
            "independent_build_verified": False, "physical_gui_verified": False,
            "results": results
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Cloud fixture:", status, len(results), "checks; NOT physical GUI or independent build proof")
    if failure:
        print(failure["traceback"], file=sys.stderr)
        raise SystemExit(1)

if __name__ == "__main__":
    main()