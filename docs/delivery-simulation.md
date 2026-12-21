# F5 · Offline Lambda delivery

See [offline custody](custody.md) for the original ZIP handoff. Run the delivery-simulation job on a Core PR. It checks out the adapters at immutable revisions, uses the original Linux arm64 package and a second build with alternate flags for rollback. The job has contents read access only. Public dependency installation may require network access. The simulation itself runs without AWS endpoints, tokens, providers or a cloud SDK.

## Go MVP acceptance

On a Core PR into release/X.Y.Z, the dedicated Lambda Feature call returns its evidence directly to delivery. The other matrix entries cannot overwrite it. After Feature succeeds, the delivery runner downloads only the raw public example for this run and attempt, checks the executable ZIP without extracting it and runs OpenTofu fmt, backend-disabled init and validate on the provider-free fixture. It compares the ZIP digest, configuration, lock map, compatibility matrix, profile, architecture, candidate revision, workflow revision, repository, event, run and attempt before sealing. A missing, unexpected, corrupt or stale transfer fails before sealing. The receiver never substitutes a rebuild. Rerun the complete workflow after a failure to keep attempts aligned.

The second unstripped build serves only as a different version for rollback. Separate processes seal and receive the declared ZIP. Tests compare the recovered bytes with the simulated PROD object and verify the tag. The signature is ephemeral. Feature supplies an unsigned same-run consistency check. On a PR into main, Feature is skipped by design and delivery runs as a standalone regression without that comparison. Release and Main jobs still run their own isolated scenarios.

See [Go ZIP custody across runs](custody.md#go-lambda-zip-across-core-runs) for the private controller that compares two successful PR runs and releases the retained ZIP once.

## Model

1. Core checks the configuration digest and validates pipeline.yaml. A separate fixture supplies the expected caller, repository, workflow, run, revision, destination and four distinct roles. Disabled HOM is ineligible. The mock compares synthetic issuer, audience, role, caller and time and accepts each session nonce once.
2. Publish checks the ZIP and expected SHA-256. The in-memory store returns a versioned receipt. Later stages read back the object and reject any discrepancy.
3. Plan binds the artifact digest, run, revision, stack, account, region, state key and serial, configuration, dependency lock and executor. Only create, update and no-op actions are allowed. The saved bytes are synthetic JSON.
4. An explicit fixture decision registers a ticket and expiration. Apply requires the exact reviewed bytes, a fresh apply session and the expected live state. A SQLite transaction checks the serial, consumes the approval and advances the serial together. Another worker or reopened connection cannot reuse the approval.
5. Deploy verifies the applied digest and state serial again. A separate promotion decision binds the function, alias, generation, receipt and expiry. Only the deploy role can advance the alias. Verify the version and object after the change.
6. To recover the application, approve the previous version with a new rollback ticket. Use a fresh deploy session, verify the alias and confirm the applied infrastructure digest is unchanged. If readback fails, reconcile before issuing a new decision. Infrastructure recovery requires a new reviewed plan.

## Reproduce with local clones

Use the Python dependencies in requirements-validation.txt and the adapter revisions pinned by .github/actions/simulation/action.yml. From Core, with the other clones alongside it and Go 1.27.5 available, run the following in a disposable shell.

```sh
set -eu
out=$(mktemp -d)
export PYTHON_ZIP="$out/python.zip"
python -B ../runtime-python/tools/package_python.py examples/aws-python/app "$PYTHON_ZIP"
export PACKAGE_1="$out/default.zip" PACKAGE_2="$out/stripped.zip"
app=examples/aws-lambda/app
runtime=../runtime-go/tools/package_go.py
python "$runtime" "$app" "$PACKAGE_1" --arch arm64
PHASE_JSON='{"parameters":["-trimpath","-ldflags=-w -s"],"env":{"GOARCH":"arm64"}}' \
  python "$runtime" "$app" "$PACKAGE_2" --stage build
PYTHONPATH=../cloud-aws:../iac-opentofu python -m unittest discover -s integration -p test_delivery.py -v
```

## Limits

The synthetic run context and approvals are test inputs. No JWT signatures, STS policy evaluation, operator authenticity, actual remote locks or provider drift are verified. SQLite survives reopening the same temporary file. OIDC and Lambda histories last only for the simulated service instance. The model assumes a single writer for application promotion. It does not coordinate a distributed transaction across cloud and state. The two builds demonstrate version selection with distinct checksums, not a production rollback exercise.

The F4 workflow remains independent and read-only. Do not turn a test result or summary into deployment authority.

The [independent Actions receiver](custody.md#independent-actions-receiver) also downloads the original Lambda ZIP after Library checks succeeds and exercises simulated Main against those same bytes. It does not use the private archive.
