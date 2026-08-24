import pytest

from conftest import capture_transfers, mock_claim_files, mock_raw_file

CONTRACT = "contracts/version_lock.py"
OWNER = "acme"
REPO = "widget"
COMMIT_SHA = "a" * 40
TAG = "v1.4.2"
FUNDED = 1_000_000_000_000_000_000  # 1 token


def _to_address(raw_bytes: bytes):
    # Deferred import: `genlayer` only lands on sys.path once direct_deploy runs.
    from genlayer.py.types import Address

    return Address(raw_bytes)


def _create_claim(direct_vm, contract, sender, recipient, commit_sha=COMMIT_SHA, tag=TAG, value=FUNDED):
    direct_vm.sender = sender
    direct_vm.value = value
    claim_id = contract.create_claim(OWNER, REPO, commit_sha, tag, _to_address(recipient))
    direct_vm.value = 0
    return claim_id


def test_pass_all_versions_match(direct_vm, direct_deploy, direct_alice, direct_bob):
    contract = direct_deploy(CONTRACT)
    claim_id = _create_claim(direct_vm, contract, direct_alice, direct_bob)
    transfers = capture_transfers(direct_vm)

    mock_claim_files(
        direct_vm, OWNER, REPO, COMMIT_SHA, TAG,
        readme_ver="1.4.2", manifest_ver="1.4.2", tag_manifest_ver="1.4.2",
    )

    direct_vm.sender = direct_alice
    contract.resolve_claim(claim_id)

    claim = contract.get_claim(claim_id)
    assert claim["outcome"] == "PASS"
    assert claim["state"] == "RESOLVED"
    assert claim["readme_ver"] == "1.4.2"
    assert claim["manifest_ver"] == "1.4.2"
    assert claim["tag_manifest_ver"] == "1.4.2"

    # recipient paid, funder not refunded
    assert len(transfers) == 1
    assert transfers[0]["address"] == direct_bob
    assert transfers[0]["value"] == FUNDED


def test_fail_mismatched_versions(direct_vm, direct_deploy, direct_alice, direct_bob):
    contract = direct_deploy(CONTRACT)
    claim_id = _create_claim(direct_vm, contract, direct_alice, direct_bob)
    transfers = capture_transfers(direct_vm)

    mock_claim_files(
        direct_vm, OWNER, REPO, COMMIT_SHA, TAG,
        readme_ver="1.4.2", manifest_ver="1.4.1", tag_manifest_ver="1.4.1",
    )

    direct_vm.sender = direct_alice
    contract.resolve_claim(claim_id)

    claim = contract.get_claim(claim_id)
    assert claim["outcome"] == "FAIL"

    # funder refunded, recipient not paid
    assert len(transfers) == 1
    assert transfers[0]["address"] == direct_alice
    assert transfers[0]["value"] == FUNDED


def test_insufficient_readme_404(direct_vm, direct_deploy, direct_alice, direct_bob):
    contract = direct_deploy(CONTRACT)
    claim_id = _create_claim(direct_vm, contract, direct_alice, direct_bob)
    transfers = capture_transfers(direct_vm)

    mock_raw_file(direct_vm, OWNER, REPO, COMMIT_SHA, "README.md", 404)
    mock_raw_file(direct_vm, OWNER, REPO, COMMIT_SHA, "package.json", 200, '{"version": "1.4.2"}')
    mock_raw_file(direct_vm, OWNER, REPO, TAG, "package.json", 200, '{"version": "1.4.2"}')

    direct_vm.sender = direct_alice
    contract.resolve_claim(claim_id)

    claim = contract.get_claim(claim_id)
    assert claim["outcome"] == "INSUFFICIENT"
    assert claim["readme_ver"] == ""

    # INSUFFICIENT also refunds the funder
    assert len(transfers) == 1
    assert transfers[0]["address"] == direct_alice
    assert transfers[0]["value"] == FUNDED


def test_insufficient_tag_manifest_404(direct_vm, direct_deploy, direct_alice, direct_bob):
    """Tag doesn't exist / repo private -> the tag-ref fetch 404s -> INSUFFICIENT."""
    contract = direct_deploy(CONTRACT)
    claim_id = _create_claim(direct_vm, contract, direct_alice, direct_bob)

    mock_raw_file(direct_vm, OWNER, REPO, COMMIT_SHA, "README.md", 200, "version 1.4.2")
    mock_raw_file(direct_vm, OWNER, REPO, COMMIT_SHA, "package.json", 200, '{"version": "1.4.2"}')
    mock_raw_file(direct_vm, OWNER, REPO, TAG, "package.json", 404)

    direct_vm.sender = direct_alice
    contract.resolve_claim(claim_id)

    claim = contract.get_claim(claim_id)
    assert claim["outcome"] == "INSUFFICIENT"
    assert claim["tag_manifest_ver"] == ""


def test_insufficient_no_parseable_version(direct_vm, direct_deploy, direct_alice, direct_bob):
    """Body fetched fine but contains no X.Y.Z pattern -> INSUFFICIENT, not a crash."""
    contract = direct_deploy(CONTRACT)
    claim_id = _create_claim(direct_vm, contract, direct_alice, direct_bob)

    mock_raw_file(direct_vm, OWNER, REPO, COMMIT_SHA, "README.md", 200, "no version info here")
    mock_raw_file(direct_vm, OWNER, REPO, COMMIT_SHA, "package.json", 200, '{"name": "demo"}')
    mock_raw_file(direct_vm, OWNER, REPO, TAG, "package.json", 200, '{"name": "demo"}')

    direct_vm.sender = direct_alice
    contract.resolve_claim(claim_id)

    claim = contract.get_claim(claim_id)
    assert claim["outcome"] == "INSUFFICIENT"


def test_malformed_commit_sha_rejected_before_fetch(direct_vm, direct_deploy, direct_alice, direct_bob):
    contract = direct_deploy(CONTRACT)
    direct_vm.sender = direct_alice
    direct_vm.value = FUNDED
    # No mock_web registered at all — if a fetch were attempted, mock_web
    # would raise/mismatch. Rejection must happen before any fetch.
    with direct_vm.expect_revert():
        contract.create_claim(OWNER, REPO, "not-a-real-sha", TAG, _to_address(direct_bob))
    direct_vm.value = 0


def test_malformed_commit_sha_too_short(direct_vm, direct_deploy, direct_alice, direct_bob):
    contract = direct_deploy(CONTRACT)
    direct_vm.sender = direct_alice
    direct_vm.value = FUNDED
    with direct_vm.expect_revert():
        contract.create_claim(OWNER, REPO, "a" * 39, TAG, _to_address(direct_bob))
    direct_vm.value = 0


def test_double_resolve_rejected(direct_vm, direct_deploy, direct_alice, direct_bob):
    contract = direct_deploy(CONTRACT)
    claim_id = _create_claim(direct_vm, contract, direct_alice, direct_bob)

    mock_claim_files(
        direct_vm, OWNER, REPO, COMMIT_SHA, TAG,
        readme_ver="1.4.2", manifest_ver="1.4.2", tag_manifest_ver="1.4.2",
    )

    direct_vm.sender = direct_alice
    contract.resolve_claim(claim_id)

    with direct_vm.expect_revert():
        contract.resolve_claim(claim_id)


def test_recompute_resolution_matches_stored_outcome(direct_vm, direct_deploy, direct_alice, direct_bob):
    contract = direct_deploy(CONTRACT)
    claim_id = _create_claim(direct_vm, contract, direct_alice, direct_bob)

    mock_claim_files(
        direct_vm, OWNER, REPO, COMMIT_SHA, TAG,
        readme_ver="1.4.2", manifest_ver="1.4.1", tag_manifest_ver="1.4.1",
    )

    direct_vm.sender = direct_alice
    contract.resolve_claim(claim_id)

    claim = contract.get_claim(claim_id)
    assert contract.recompute_resolution(claim_id) == claim["outcome"] == "FAIL"


def test_unknown_claim_id_rejected(direct_vm, direct_deploy, direct_alice):
    contract = direct_deploy(CONTRACT)
    direct_vm.sender = direct_alice
    with direct_vm.expect_revert():
        contract.resolve_claim("999")


# --- Adversarial: package.json version-field targeting ---
#
# The naive approach ("first X.Y.Z substring anywhere in the file") is
# exploitable against package.json specifically: a malicious repo owner can
# place a decoy dependency version ahead of the real "version" field so a
# generic regex reports the decoy instead of the package's own version. This
# would let a PASS get stored even though the package's actual declared
# version differs from what the README advertises.
#
# We guard against this for package.json (a fixed, parseable schema) by
# matching the "version" key specifically, not the first semver-shaped
# substring. This test proves the decoy does NOT fool the implementation.
def test_adversarial_package_json_decoy_version_is_not_used(direct_vm, direct_deploy, direct_alice, direct_bob):
    contract = direct_deploy(CONTRACT)
    claim_id = _create_claim(direct_vm, contract, direct_alice, direct_bob)

    # Decoy "9.9.9" (a dependency pin) appears before the real "version" key.
    decoy_manifest = (
        '{"name": "demo", "dependencies": {"left-pad": "9.9.9"}, "version": "1.4.2"}'
    )

    mock_raw_file(direct_vm, OWNER, REPO, COMMIT_SHA, "README.md", 200, "version 1.4.2")
    mock_raw_file(direct_vm, OWNER, REPO, COMMIT_SHA, "package.json", 200, decoy_manifest)
    mock_raw_file(direct_vm, OWNER, REPO, TAG, "package.json", 200, decoy_manifest)

    direct_vm.sender = direct_alice
    contract.resolve_claim(claim_id)

    claim = contract.get_claim(claim_id)
    # Must have extracted "1.4.2" (the real version field), not "9.9.9"
    # (the decoy dependency pin) — and thus correctly PASS.
    assert claim["manifest_ver"] == "1.4.2"
    assert claim["tag_manifest_ver"] == "1.4.2"
    assert claim["outcome"] == "PASS"


def test_adversarial_package_json_decoy_would_have_fooled_naive_regex(direct_vm, direct_deploy, direct_alice, direct_bob):
    """
    Demonstrates the vulnerability directly: a naive "first X.Y.Z anywhere"
    regex applied to the same decoy body extracts the wrong value. This is
    the failing case the targeted "version"-key regex above fixes.
    """
    import re

    decoy_manifest = (
        '{"name": "demo", "dependencies": {"left-pad": "9.9.9"}, "version": "1.4.2"}'
    )
    naive_match = re.search(r"\d+\.\d+\.\d+", decoy_manifest)
    assert naive_match.group(0) == "9.9.9"  # naive approach: wrong answer

    targeted_match = re.search(r'"version"\s*:\s*"(\d+\.\d+\.\d+)"', decoy_manifest)
    assert targeted_match.group(1) == "1.4.2"  # our approach: correct answer
