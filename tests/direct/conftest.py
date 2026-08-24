import json


def capture_transfers(direct_vm):
    """
    Install a spy on outgoing value transfers so tests can assert who
    actually got paid. Payouts to EOAs (wallets) go out as an "EthSend"
    external message (gl.evm.contract_interface's emit_transfer), not the
    IC-to-IC "PostMessage" — the two are different message kinds. Returns
    the list the spy appends to; each entry is {"address": <20 bytes>, "value": int}.
    """
    captured = []

    def hook(vm, request):
        msg = request.get("PostMessage") or request.get("EthSend")
        if msg is not None:
            addr = msg["address"]
            addr_bytes = addr.as_bytes if hasattr(addr, "as_bytes") else bytes(addr)
            captured.append({"address": addr_bytes, "value": int(msg["value"])})
        return None  # let the default mock handling continue

    direct_vm._gl_call_hook = hook
    return captured


def mock_raw_file(direct_vm, owner: str, repo: str, ref: str, path: str, status: int, body: str = ""):
    """Mock a single raw.githubusercontent.com file fetch."""
    escaped_path = path.replace(".", r"\.")
    pattern = rf"raw\.githubusercontent\.com/{owner}/{repo}/{ref}/{escaped_path}"
    direct_vm.mock_web(pattern, {"status": status, "body": body})


def mock_claim_files(
    direct_vm,
    owner: str,
    repo: str,
    commit_sha: str,
    tag: str,
    readme_status: int = 200,
    readme_ver: str = "",
    manifest_status: int = 200,
    manifest_ver: str = "",
    tag_manifest_status: int = 200,
    tag_manifest_ver: str = "",
):
    """Mock all three raw-file fetches resolve_claim performs for a claim."""
    readme_body = f"# demo\n\nversion {readme_ver}\n" if readme_ver else "# demo\n"
    manifest_body = json.dumps({"name": "demo", "version": manifest_ver}) if manifest_ver else "{}"
    tag_manifest_body = (
        json.dumps({"name": "demo", "version": tag_manifest_ver}) if tag_manifest_ver else "{}"
    )

    mock_raw_file(direct_vm, owner, repo, commit_sha, "README.md", readme_status, readme_body)
    mock_raw_file(direct_vm, owner, repo, commit_sha, "package.json", manifest_status, manifest_body)
    mock_raw_file(direct_vm, owner, repo, tag, "package.json", tag_manifest_status, tag_manifest_body)
