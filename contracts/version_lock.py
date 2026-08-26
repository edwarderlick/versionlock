# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }

from genlayer import *
from dataclasses import dataclass
import json
import re

# Error prefixes — see GenLayer error-classification convention.
ERROR_EXPECTED = "[EXPECTED]"  # deterministic business-logic errors

STATE_OPEN = "OPEN"
STATE_RESOLVED = "RESOLVED"

OUTCOME_PASS = "PASS"
OUTCOME_FAIL = "FAIL"
OUTCOME_INSUFFICIENT = "INSUFFICIENT"

MAX_OWNER_LEN = 100
MAX_REPO_LEN = 100
MAX_TAG_LEN = 100

_COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_ANY_SEMVER_RE = re.compile(r"\d+\.\d+\.\d+")


@gl.evm.contract_interface
class _PayoutTarget:
    """
    Recipients/funders are ordinary wallets (EOAs), not other Intelligent
    Contracts, so payouts must go through the external-message path (an
    EOA/EVM-contract interface), not gl.get_contract_at(...).emit_transfer
    which is IC-to-IC only and fails against a plain wallet address.
    """

    class View:
        pass

    class Write:
        pass


@allow_storage
@dataclass
class Claim:
    owner: str
    repo: str
    commit_sha: str
    tag: str
    recipient: Address
    funder: Address
    amount: u256
    state: str
    outcome: str
    readme_ver: str
    manifest_ver: str
    tag_manifest_ver: str


def _raw_url(owner: str, repo: str, ref: str, path: str) -> str:
    return f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{path}"


def _fetch_text(url: str) -> str:
    """
    Fetch a raw file's text content. One bounded retry on a failed/errored
    attempt, then treated as unavailable. Returns "" on any failure (404,
    non-200 status, decode error, or repeated exception) — callers treat an
    empty string as "fetch failed" for the purposes of INSUFFICIENT.
    """
    for attempt in range(2):
        try:
            response = gl.nondet.web.get(url)
        except Exception:
            continue  # bounded retry on a raised/network-level failure
        if response.status == 200:
            try:
                return response.body.decode("utf-8", errors="replace")
            except Exception:
                continue  # bounded retry on an undecodable body
        if response.status == 404:
            return ""  # definitive — no point retrying
        # any other status (5xx etc): bounded retry, then give up
    return ""


def _parse_readme_version(text: str) -> str:
    """
    First X.Y.Z-shaped substring in the README body. No partial semver,
    no prerelease/build-metadata handling. See README.md "Limitations".
    """
    m = _ANY_SEMVER_RE.search(text)
    return m.group(0) if m is not None else ""


def _parse_manifest_version(text: str) -> str:
    """
    Value of package.json's top-level "version" key, read structurally via
    json.loads — not a regex search over the raw text. A regex anchored to
    the literal `"version":` substring (even one requiring the exact key
    name) still can't distinguish "top-level" from "nested": a version key
    inside any sub-object (engines, a workspace/monorepo entry, a custom
    config block, ...) that happens to appear earlier in the byte stream
    than the real top-level key is indistinguishable to a regex, which has
    no concept of JSON structure. json.loads reads the document as a tree,
    so only the top-level "version" key is ever visible to this code path,
    regardless of what's nested elsewhere or how the file is laid out.
    Malformed JSON, a non-dict top level, a missing/non-string "version",
    or a value not shaped like X.Y.Z all return "" (INSUFFICIENT), same as
    any other unparseable body -- never a crash.
    """
    try:
        data = json.loads(text)
    except Exception:
        return ""
    if not isinstance(data, dict):
        return ""
    version = data.get("version")
    if not isinstance(version, str):
        return ""
    if _ANY_SEMVER_RE.fullmatch(version) is None:
        return ""
    return version


def _derive_outcome(readme_ver: str, manifest_ver: str, tag_manifest_ver: str) -> str:
    """
    Pure function of the three parsed version strings — single source of
    truth for PASS/FAIL/INSUFFICIENT. Both resolve_claim and
    recompute_resolution call this same function so the paid decision is
    always re-derivable from stored data alone.
    """
    if not readme_ver or not manifest_ver or not tag_manifest_ver:
        return OUTCOME_INSUFFICIENT
    if readme_ver == manifest_ver == tag_manifest_ver:
        return OUTCOME_PASS
    return OUTCOME_FAIL


class VersionLock(gl.Contract):
    next_id: u256
    claims: TreeMap[str, Claim]

    def __init__(self):
        self.next_id = u256(0)

    @gl.public.write.payable
    def create_claim(
        self, owner: str, repo: str, commit_sha: str, tag: str, recipient: Address
    ) -> str:
        owner = owner.strip()
        repo = repo.strip()
        tag = tag.strip()
        commit_sha = commit_sha.strip()

        if not (0 < len(owner) <= MAX_OWNER_LEN):
            raise gl.vm.UserError(f"{ERROR_EXPECTED} invalid owner length")
        if not (0 < len(repo) <= MAX_REPO_LEN):
            raise gl.vm.UserError(f"{ERROR_EXPECTED} invalid repo length")
        if not (0 < len(tag) <= MAX_TAG_LEN):
            raise gl.vm.UserError(f"{ERROR_EXPECTED} invalid tag length")
        if _COMMIT_SHA_RE.match(commit_sha) is None:
            raise gl.vm.UserError(
                f"{ERROR_EXPECTED} commit_sha must be a 40-character hex string"
            )

        # Non-numeric-looking id ("claim-0", not "0") — some ABI-generic
        # tooling (e.g. CLI arg parsers) auto-coerces a purely-numeric
        # string arg into an int regardless of the declared param type.
        claim_id = f"claim-{int(self.next_id)}"
        self.claims[claim_id] = Claim(
            owner=owner,
            repo=repo,
            commit_sha=commit_sha.lower(),
            tag=tag,
            recipient=recipient,
            funder=gl.message.sender_address,
            amount=u256(gl.message.value),
            state=STATE_OPEN,
            outcome="",
            readme_ver="",
            manifest_ver="",
            tag_manifest_ver="",
        )
        self.next_id = u256(int(self.next_id) + 1)
        return claim_id

    @gl.public.write
    def resolve_claim(self, claim_id: str) -> None:
        if claim_id not in self.claims:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} unknown claim_id")
        claim = self.claims[claim_id]
        if claim.state != STATE_OPEN:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} claim already resolved")

        owner = claim.owner
        repo = claim.repo
        commit_sha = claim.commit_sha
        tag = claim.tag

        def leader_fn() -> str:
            readme_text = _fetch_text(_raw_url(owner, repo, commit_sha, "README.md"))
            manifest_text = _fetch_text(
                _raw_url(owner, repo, commit_sha, "package.json")
            )
            tag_manifest_text = _fetch_text(
                _raw_url(owner, repo, tag, "package.json")
            )

            readme_ver = _parse_readme_version(readme_text)
            manifest_ver = _parse_manifest_version(manifest_text)
            tag_manifest_ver = _parse_manifest_version(tag_manifest_text)

            outcome = _derive_outcome(readme_ver, manifest_ver, tag_manifest_ver)

            # Canonical JSON string (sort_keys=True) — strict_eq needs a
            # byte-exact match across independently-executing validators,
            # and dict key ordering is not guaranteed stable.
            return json.dumps(
                {
                    "outcome": outcome,
                    "readme_ver": readme_ver,
                    "manifest_ver": manifest_ver,
                    "tag_manifest_ver": tag_manifest_ver,
                },
                sort_keys=True,
            )

        raw_result = gl.eq_principle.strict_eq(leader_fn)
        result = json.loads(raw_result)

        readme_ver = result["readme_ver"]
        manifest_ver = result["manifest_ver"]
        tag_manifest_ver = result["tag_manifest_ver"]

        # Never trust the returned "outcome" field on its own — re-derive it
        # from the three parsed versions before storing or paying out.
        outcome = _derive_outcome(readme_ver, manifest_ver, tag_manifest_ver)

        claim.state = STATE_RESOLVED
        claim.outcome = outcome
        claim.readme_ver = readme_ver
        claim.manifest_ver = manifest_ver
        claim.tag_manifest_ver = tag_manifest_ver
        self.claims[claim_id] = claim

        amount = claim.amount
        if amount > 0:
            payee = claim.recipient if outcome == OUTCOME_PASS else claim.funder
            _PayoutTarget(payee).emit_transfer(value=amount)

    @gl.public.view
    def recompute_resolution(self, claim_id: str) -> str:
        """
        Re-derives PASS/FAIL/INSUFFICIENT from the stored version strings
        alone, using the exact same pure function resolve_claim used. Lets
        anyone audit that the stored outcome matches what the stored data
        implies, without trusting a second, separately-reported field.
        """
        if claim_id not in self.claims:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} unknown claim_id")
        claim = self.claims[claim_id]
        return _derive_outcome(claim.readme_ver, claim.manifest_ver, claim.tag_manifest_ver)

    @gl.public.view
    def get_claim(self, claim_id: str) -> dict:
        if claim_id not in self.claims:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} unknown claim_id")
        claim = self.claims[claim_id]
        return {
            "owner": claim.owner,
            "repo": claim.repo,
            "commit_sha": claim.commit_sha,
            "tag": claim.tag,
            "recipient": str(claim.recipient),
            "funder": str(claim.funder),
            "amount": int(claim.amount),
            "state": claim.state,
            "outcome": claim.outcome,
            "readme_ver": claim.readme_ver,
            "manifest_ver": claim.manifest_ver,
            "tag_manifest_ver": claim.tag_manifest_ver,
        }
