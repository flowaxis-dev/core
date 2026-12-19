# Offline origin signing and artifact custody

The producer finalizes a completed build before transport. A separate process verifies the original bytes. This is an offline exercise with a disposable Ed25519 key. Feature has no signer, credentials or upload step. The offline reviewer in [governance](governance.md) signs a different statement after comparing runs.

## Boundary

- Supply a trusted checkout, a completed build digest, an independent run identity, a signing key outside consumer code and a trusted clock. The fixture uses synthetic repository 42, producer 101, consumer 102 and version v1.0.0. Git provides the revision and tree. The checkout must be clean. These identifiers do not assert a hosted CI identity.
- The producer reads one bounded snapshot, verifies its build digest and checks the ZIP or OCI layout. It signs the binding, issuance, expiry, size, file hash and subject before making the envelope visible. The origin namespace is flowaxis-offline-origin-v1. The original ZIP is the ZIP subject. The OCI subject is the exact manifest. The separate transport digest also covers the complete input tar.
- Use a new slot for each repository, run, attempt and profile. Publish locally by exclusive creation on a single filesystem. A repeated write cannot replace the slot through this API. A filesystem administrator could still replace or remove files. The store is not a managed immutable archive.
- Only the bundle needs transport. Supply the receipt and trusted signer through independent policy. In this rehearsal the producer prints a pin for the policy file. The test controller passes that pin to the receiver separately. Never trust an accompanying public key or compute the expected pin from the received policy.
- The receiver checks the pin, receipt, signature, checkout, matrix, inputs, destination and 24-hour window. It validates the artifact again before claiming it. The receiver never runs artifact code. An exclusive SQLite insert limits consumption to one per repository, producer run and profile across attempts. Use one persistent ledger outside the transport store. Never clear it to recover a failed delivery. An uncertain result after claim needs reconciliation.
- The cap is 128 MiB per envelope payload with tighter ZIP-specific limits. The receiver accepts only the three named stored entries. It does not extract archive paths.

## Reproduce the Python handoff

Use a clean Core checkout, the pinned sibling runtime-python adapter, the validation dependencies and OpenSSH. Run the following from Core on a disposable runner. Keep the workspace private.

```sh
set -eu
work=$(mktemp -d)
zip="$work/build.zip"
digest=$(python -B ../runtime-python/tools/package_python.py examples/aws-python/app "$zip")
pin=$(python -B -m integration.custody_run seal aws-python "$work" --artifact "$zip" --build-digest "$digest")
python -B -m integration.custody_run consume aws-python "$work" --pin "$pin"
cmp "$zip" "$work/received/aws-python.zip"
python -B -m integration.custody_run inspect aws-python "$work" --pin "$pin"
```

Use aws-lambda for the Go ZIP and aws-ecs for an OCI tar. Supply the file SHA-256 for both. The library delivery check exercises Go and Python on one runner in separate processes. The private rehearsal also moves bundles between local directories. No GitHub artifact storage, AWS service, registry write or cross-run promotion permission is involved. A protected production issuer, independently authenticated control channel, durable retention and recovery policy remain unqualified.
