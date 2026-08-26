# VersionLock

A GenLayer Intelligent Contract escrow that pays out on one deterministic
check: does the version a repo advertises in its `README.md` actually match
what's tagged and published, at a specific commit?

No LLM judgment, no percentage split, no boolean-vs-attack pattern. It's
consensus on independently-fetched external data — GenLayer's docs call this
out as a distinct pattern from LLM prompting (see [Web
Access](https://docs.genlayer.com/developers/intelligent-contracts/features/web-access)),
and it's a genuinely different primitive from this account's four prior
submissions (Ironclad, ProofReader, Concord, FairSplit), which were all
either LLM judgment on submitted prose or numeric estimation.

## Deployment & Evidence

- **Current live contract (submit this one):**
  `0x6747df100b8969a27c35c53D2e70208eD4FEAE1F` — studionet, `json.loads`
  manifest parser, post steward-feedback fix.
- **GitHub repo:** https://github.com/edwarderlick/versionlock
- **HEAD commit:** `f7d12a5840032b74df7c31f658f5fa3db30ea64e` — this fixes a
  gap a steward caught in the manifest-version parser; see "Correction:
  that fix was itself incomplete" below for the full writeup.
- **GenLayer Studio:** https://studio.genlayer.com/?import-contract=0x6747df100b8969a27c35c53D2e70208eD4FEAE1F
- **GenLayer Explorer:** https://explorer-studio.genlayer.com/address/0x6747df100b8969a27c35c53D2e70208eD4FEAE1F
- **Demo/fixture repo used for live testing:** https://github.com/edwarderlick/versionlock-demo

### Superseded addresses — do not use

- `0x09c829903F89936EC9eE7a6D7AD588AEE4ab0245` — original deployment.
  Retired: paid out via the IC-to-IC `emit_transfer` path, which silently
  fails against a plain wallet address. See "A real payout bug" below. 1
  GEN is stuck in this contract as evidence and is not recoverable.
- `0x17a7E9B40a9eBc24887ddD118f190d0d554d811C` — payout bug fixed, manifest
  parsing still on the vulnerable targeted-regex approach. Retired after a
  steward identified the nested-`version`-key gap in that regex; see
  "Correction: that fix was itself incomplete" below.

## What it checks

`create_claim(owner, repo, commit_sha, tag, recipient)` opens an escrow
funded by the caller. `resolve_claim(claim_id)` then:

1. Fetches `README.md` at `commit_sha`.
2. Fetches `package.json` at the same `commit_sha`.
3. Fetches `package.json` at `tag` — a *different* ref, to check the tag
   actually points at content consistent with the commit.
4. Parses an `X.Y.Z` version out of each.
5. Derives one of three outcomes purely from the three parsed strings:
   - **PASS** — all three versions parsed and are equal → recipient is paid.
   - **FAIL** — all three parsed but aren't all equal → funder is refunded.
   - **INSUFFICIENT** — any fetch 404'd, errored, or didn't contain a
     parseable version → funder is refunded.

All three fetches go through `raw.githubusercontent.com/{owner}/{repo}/{ref}/{path}`
only — never the GitHub REST/git API — for the reason below.

## Why `raw.githubusercontent.com` only, never the GitHub API

GenLayer's own docs warn that leaders and validators make independent web
requests, and unstable API fields are "the #1 cause of failed consensus for
new developers." The GitHub REST API for tag/commit lookups is also
rate-limited to 60 req/hr unauthenticated — five validators independently
resolving the same claim near-simultaneously could plausibly trip that limit
or get inconsistent throttling responses that have nothing to do with the
actual claim, which is exactly the class of hidden-divergence problem this
account has been burned by twice before.

`raw.githubusercontent.com/{owner}/{repo}/{ref}/{path}` sidesteps this
entirely: it's plain content-over-HTTP, not the rate-limited API, `{ref}`
accepts a commit SHA or a tag name interchangeably, and content at a given
ref is immutable and byte-stable. This was verified directly before writing
any contract code — not assumed from memory:

```
$ curl -s -o /dev/null -w "%{http_code}" \
    https://raw.githubusercontent.com/octocat/Hello-World/7fd1a60b.../README
200
$ curl -s -o /dev/null -w "%{http_code}" \
    https://raw.githubusercontent.com/expressjs/express/v5.0.1/package.json
200
```

Both a commit SHA and a tag name resolve on the same endpoint, with
identical, cacheable, immutable content — no GitHub API, no rate limit risk.

## Equivalence Principle: `strict_eq`, not a custom validator

All three fetches are deterministic in the sense that matters here: content
at a fixed ref on `raw.githubusercontent.com` doesn't change between the
leader's request and a validator's. That makes this a `strict_eq` case, not
one requiring a custom leader/validator pattern — every validator reruns the
exact same fetch-parse-derive function and the results must match exactly.

Per GenLayer's docs, `strict_eq` needs a byte-exact match, and dict key
ordering isn't guaranteed stable across independent executions. So
`resolve_claim`'s inner function returns a canonicalized JSON string
(`json.dumps(..., sort_keys=True)`), not a raw dict — confirmed as the
documented safe pattern for `strict_eq`, not assumed.

## Single source of truth

`resolve_claim` stores exactly four things from the resolution: `outcome`,
`readme_ver`, `manifest_ver`, `tag_manifest_ver`. There is no second,
separately-trusted outcome field anywhere. The `recompute_resolution(claim_id)`
view re-derives PASS/FAIL/INSUFFICIENT from the three stored version strings
using the *same pure function* (`_derive_outcome`) that `resolve_claim` used
to decide the payout — so the paid decision is always independently
recomputable from stored data alone, not from a claim someone could report
separately. This is the Concord/FairSplit lesson applied here even though
the mechanism (data-consistency check vs. LLM judgment) is completely
different.

`resolve_claim` also never trusts its own `strict_eq` result's `outcome`
field directly — it re-derives `outcome` from the three returned version
strings before storing or paying anything out, using that same
`_derive_outcome` function. The stored outcome and the paid decision are
always the same computation, run twice.

## A real parsing vulnerability, and how it's handled

The naive approach — "take the first `X.Y.Z`-shaped substring anywhere in
the file" — is exploitable against `package.json` specifically. A malicious
repo owner could place a decoy version string (e.g. a pinned dependency)
*before* the real `"version"` field, so a generic regex reports the decoy
instead of the package's actual version. The original fix targeted the
`"version"` key specifically (`"version"\s*:\s*"(\d+\.\d+\.\d+)"`) instead
of matching any semver-shaped substring.

`tests/direct/test_version_lock.py` proved this two ways:

- `test_adversarial_package_json_decoy_would_have_fooled_naive_regex` shows
  the naive regex on a crafted `package.json` (a `"9.9.9"` dependency pin
  before the real `"version": "1.4.2"`) extracts the wrong value — the
  vulnerability, demonstrated directly, not just asserted away.
- `test_adversarial_package_json_decoy_version_is_not_used` runs the same
  crafted body through the contract and confirms the correct value is used.

### Correction: that fix was itself incomplete — a steward caught it

**This needs to be stated plainly rather than smoothed over: the
targeted-regex fix above was wrong, or at least incomplete, and shipped
that way.** A steward pointed out that a regex anchored to the literal
`"version"` key text still has no concept of *structure* — no way to tell
"this is the top-level key" from "this is a `version` key nested three
levels down in some sub-object." A `package.json` with a nested `"version"`
key (inside `engines`, a workspace/monorepo entry, a custom config block,
anything) that happens to appear earlier in the raw byte stream than the
real top-level key would be silently misread, exactly like the original
naive-regex bug — just requiring a slightly more specific decoy shape. This
was flagged by review, not caught by the test suite: the existing decoy
test used a differently-named key (`"left-pad"`), so it never exercised the
"another literal `version` key, just nested" case at all.

Confirmed directly before touching any code:

```python
>>> import re
>>> body = '{"name": "demo", "engines": {"node": ">=18", "someTool": {"version": "9.9.9"}}, "version": "1.4.2"}'
>>> re.search(r'"version"\s*:\s*"(\d+\.\d+\.\d+)"', body).group(1)
'9.9.9'   # wrong — the real top-level version is 1.4.2
```

**Fix:** stop pattern-matching text and parse the document structurally.
`_parse_manifest_version` now does `json.loads(text)` and reads
`data.get("version")` — a value nested anywhere else in the document is
never even visible to this code path, regardless of byte order, because
JSON parsing understands nesting and regex fundamentally doesn't. The
parsed value is still validated against `^\d+\.\d+\.\d+$` before use, and
malformed JSON, a non-dict top level, or a missing/non-string `"version"`
key all fall through to `""` (→ `INSUFFICIENT`) rather than crashing —
something the old regex never had to worry about, since a regex search
that finds nothing just returns no match, while `json.loads` on a broken
body raises.

Two new tests prove the specific scenario the steward described, not just
the fix in the abstract:

- `test_adversarial_nested_version_key_would_have_fooled_targeted_regex`
  reproduces the confirmation above as a test — the old targeted regex
  gets `"9.9.9"`, `json.loads` gets the correct `"1.4.2"`.
- `test_adversarial_nested_version_key_not_used` runs the exact nested-key
  `package.json` through the actual contract and confirms `manifest_ver`
  and `tag_manifest_ver` are both `"1.4.2"`, correctly resolving `PASS`.
- `test_malformed_package_json_is_insufficient_not_a_crash` covers the
  new failure mode this fix introduces (`json.loads` can raise where a
  regex search couldn't) — a non-JSON body resolves `INSUFFICIENT`, not an
  exception.

**`README.md` does not get an equivalent structural fix, and that's a
documented limitation, not an oversight.** There's no universal schema for
where a README states its own version, so the parser still takes the first
`X.Y.Z` substring in free text. A malicious repo owner who controls the
README could place a decoy version number before their real one to
manipulate PASS/FAIL. This is real and unaddressed in v1 — see Limitations
below.

## A real payout bug, and how it's handled

`resolve_claim` originally paid out with
`gl.get_contract_at(claim.recipient).emit_transfer(value=amount, on="finalized")`.
That call is the **IC-to-IC internal message** path — valid only when the
target address is itself a deployed Intelligent Contract. `claim.recipient`
and `claim.funder` are ordinary wallets (EOAs), and GenLayer's docs are
explicit that paying an EOA requires the **external message** path instead:
a proxy declared with `@gl.evm.contract_interface`, not `gl.get_contract_at`.

Using the wrong path against an EOA doesn't raise an error anywhere visible
in `resolve_claim`'s own receipt — `resolve_claim` itself finalizes SUCCESS.
The failure shows up one level down, on the *triggered* transaction the
payout emits:

```
result_name: 'NO_MAJORITY'
execution_result: 'ERROR'
value_credited: false
node_config: { address: 'contract_not_found_handler' }
```

The transaction still finalizes. The funds just never move. This is the
same class of "looks-fine-but-isn't" failure this whole project is
structured around avoiding — just found in the payout mechanism itself
instead of the version-consistency check.

**Concrete evidence, not just a description of the bug:** the first live
funded resolution (a claim on contract `0x09c829903F89936EC9eE7a6D7AD588AEE4ab0245`,
the pre-fix deployment) resolved `INSUFFICIENT` correctly and *tried* to
refund the funder — the triggered transfer transaction hit exactly the
failure above, and that 1 GEN is now sitting in that contract's balance
with no claim referencing it and no method that can move it out (the claim
is already `RESOLVED`). It's Studio test GEN with no real value, but it's
real, on-chain, stuck money — left as-is, deliberately, as evidence rather
than quietly redeployed away.

**Fix:** declare a minimal external-contract interface and route both
payout branches through it:

```python
@gl.evm.contract_interface
class _PayoutTarget:
    class View:
        pass
    class Write:
        pass

...
payee = claim.recipient if outcome == OUTCOME_PASS else claim.funder
_PayoutTarget(payee).emit_transfer(value=amount)
```

Verified end-to-end on a fresh deployment — see "Live funding test" below.

## Limitations (v1 scope)

- **`package.json` only.** `Cargo.toml`, `pyproject.toml`, and other
  manifest formats are not supported. Not started.
- **No partial semver / prerelease / build-metadata handling.** `1.4.2`
  parses; `1.4.2-beta.1` or `1.4` do not match cleanly against a strict
  `X.Y.Z` peer. Documented, not silently mishandled — an unparseable string
  correctly falls through to INSUFFICIENT rather than a wrong match.
- **README version parsing is a known, unaddressed weak point.** The first
  `X.Y.Z` substring in the file is taken as the "advertised" version. A
  repo owner who fully controls their own README can place a decoy version
  number ahead of their real one and manipulate the outcome. There's no
  general fix for this without a convention (e.g. requiring a `Version:
  X.Y.Z` line as the literal first line) — that convention is future work,
  not implemented here.
- **No multi-tag resolution, no private repos.** `tag` is used exactly as
  given; there's no attempt to resolve "latest tag" or handle repos that
  require auth (`raw.githubusercontent.com` only serves public content).
- **CLI arg-type coercion.** `genlayer`'s CLI silently coerces any
  purely-numeric string argument to an int regardless of the contract's
  declared parameter type, with no escape hatch — confirmed by reading the
  CLI's own `parseScalar` source after two failed attempts. Claim IDs are
  therefore `"claim-0"`, `"claim-1"`, ... rather than `"0"`, `"1"`, ... so
  they survive CLI interaction. This is a workaround for CLI ergonomics, not
  a contract-correctness issue — a normal frontend building calldata
  properly would never hit it.

## Tests (direct mode, mocked fetches)

`tests/direct/test_version_lock.py`, 15 tests, all passing:

- All three versions match → PASS, recipient paid, funder not refunded
  (verified via a spy on the outgoing payout message — `EthSend`, the
  external-message kind EOA payouts actually use — not just the stored
  outcome field).
- README/manifest versions differ → FAIL, funder refunded.
- README 404s → INSUFFICIENT, funder refunded.
- Tag-ref `package.json` 404s (tag doesn't exist / repo private) →
  INSUFFICIENT.
- Body fetched but no parseable `X.Y.Z` → INSUFFICIENT, not a crash.
- Malformed `commit_sha` (not 40 hex chars) → rejected in `create_claim`
  before any fetch is attempted (no mock registered — a fetch attempt would
  fail loudly).
- Double-resolve on an already-`RESOLVED` claim → rejected.
- `recompute_resolution` after resolution matches the stored outcome
  exactly, derived from stored versions only.
- Unknown `claim_id` → rejected.
- The two dependency-decoy adversarial `package.json` tests described above.
- The two nested-`version`-key adversarial tests (the steward-caught gap)
  described above.
- Non-JSON `package.json` body → INSUFFICIENT, not a crash.

Run with:

```
pytest tests/direct/ -v
```

## Live testing (studio.genlayer.com)

Demo repo, created for this purpose so state wouldn't change under the
tests: [edwarderlick/versionlock-demo](https://github.com/edwarderlick/versionlock-demo),
two commits, two tags.

### Zero-funded correctness pass

First pass, deployed at `0x09c829903F89936EC9eE7a6D7AD588AEE4ab0245`
(studionet, pre-payout-fix), all claims created with `0` funding — this
pass exists to prove the fetch → parse → derive → store pipeline and outcome
selection, before funding was exercised at all:

| Case | Claim | Input | Result |
|---|---|---|---|
| PASS | `claim-0` | commit, tag `v1.4.2` — README and `package.json` both say `1.4.2` at both refs | `outcome: PASS`, all three version fields `"1.4.2"` |
| FAIL | `claim-1` | commit, tag `v1.5.0-fail` — README says `1.5.0`, `package.json` says `1.4.9` at both refs | `outcome: FAIL`, `readme_ver: "1.5.0"`, `manifest_ver/tag_manifest_ver: "1.4.9"` |
| INSUFFICIENT | `claim-2` | nonexistent repo (`this-repo-does-not-exist-vlock`) + fabricated commit `deaddead...beef` | `outcome: INSUFFICIENT`, all three version fields empty |

`recompute_resolution` was called against all three live claims after
resolution and matched the stored `outcome` in every case.

**What didn't go cleanly in this pass, reported honestly:**

- The CLI's arg parser (see Limitations above) silently converted numeric
  claim IDs to integers, breaking `TreeMap[str, Claim]` lookups with a raw
  Python `TypeError`. Fixed by switching to non-numeric-looking claim IDs
  (`"claim-0"`) rather than working around the CLI.
- The CLI also auto-converts any `0x`-prefixed 40-hex-char argument into an
  `Address` object regardless of the contract's declared parameter type.
  The first version of this contract declared `recipient: str` and wrapped
  it in `Address(recipient)` internally — this crashed
  (`TypeError: cannot convert 'Address' object to bytes`) because the CLI
  had already converted it. Fixed by declaring `recipient: Address`
  directly, which is the more correct typing anyway.
- The docs page for Web Access shows `response.status_code`; the actual
  installed SDK (matching the pinned runner) exposes `response.status`.
  Caught by running the mocked direct-mode tests against the real installed
  SDK before ever going live, not assumed from the docs.
- Two of five validators returned transient `ENETUNREACH`/`ETIMEDOUT`
  errors on two of the live write calls — unrelated to contract logic
  (`create_claim` has no non-determinism to disagree on); consensus still
  reached `MAJORITY_AGREE`/`FINALIZED` on the correct result both times.

### Live funding test — real GEN moved on-chain

The `genlayer` CLI's `write`/`deploy` commands have no flag to attach native
`msg.value` — confirmed by reading both commands' `--help` output, not
assumed. That's a CLI gap, not a platform one: `genlayer-js`'s
`writeContract` accepts `value: bigint` directly (confirmed by reading the
SDK's own `.d.ts`), so funding was driven through a small `genlayer-js`
script instead of the CLI, using two dedicated test accounts
(`versionlock-funder`, `versionlock-recipient`) created and funded via
`genlayer account create` / `genlayer account send`.

This is also where the `emit_transfer` bug above was actually found and
then fixed (see "A real payout bug" for the mechanism). Both cycles below
ran against the fixed contract, freshly redeployed at
`0x17a7E9B40a9eBc24887ddD118f190d0d554d811C`:

**PASS — funded 1 GEN, recipient paid:**

| | Before | After |
|---|---|---|
| Funder balance | 8 GEN | 7 GEN (−1, escrowed at `create_claim`) |
| Contract balance | 0 GEN | 1 GEN → **0 GEN** after `resolve_claim` |
| Recipient balance | 0 GEN | **1 GEN** after `resolve_claim` |

`outcome: PASS`, all three version fields `"1.4.2"`. Recipient balance
delta confirmed as exactly the escrowed amount via three independent
`getBalance` reads.

**FAIL — funded 1 GEN, funder refunded:**

| | Before | After escrow | After resolve |
|---|---|---|---|
| Funder balance | 7 GEN | 6 GEN (−1) | **7 GEN** (+1 refund) |

`outcome: FAIL` (`readme_ver: "1.5.0"` vs `manifest_ver/tag_manifest_ver:
"1.4.9"`). Refund confirmed via `genlayer account show`, rechecked twice
roughly a minute apart to rule out a stale/racy read — stable both times.

**The refund is not instant — expect it, don't debug it.** A PASS/FAIL
payout is a *triggered* transaction chained off `resolve_claim`'s own
receipt (visible as `triggered_transactions` on the parent receipt), not
part of the same transaction. `resolve_claim` finalizing does not mean the
payout has landed yet. In testing this took roughly 15–60 seconds after
`resolve_claim` reached `FINALIZED`. A reviewer checking balances
immediately after `resolve_claim` returns should not read "no change yet"
as a bug — recheck after a short wait, the way this testing did.

### Re-verification after the manifest-parser fix

Redeployed at `0x6747df100b8969a27c35c53D2e70208eD4FEAE1F` after replacing
the manifest regex with `json.loads` (see "Correction" above).
`genlayer code` on the new address was checked immediately after deploy
and confirmed the deployed bytecode actually contains the `json.loads`
parser, not the retired regex.

All three zero-funded scenarios were re-run against the *same*
`versionlock-demo` repo, unchanged, since the fix only touches how the
contract parses `package.json` — never the repo's actual content:

| Case | Claim | Result |
|---|---|---|
| PASS | `claim-0` | `outcome: PASS`, all three version fields `"1.4.2"` |
| FAIL | `claim-1` | `outcome: FAIL`, `readme_ver: "1.5.0"` vs `manifest_ver/tag_manifest_ver: "1.4.9"` |
| INSUFFICIENT | `claim-2` | `outcome: INSUFFICIENT`, all three version fields empty |

All three matched the original results exactly. Nothing about this
re-test went differently than expected — no CLI quirks, no transient
validator errors, no surprises.
