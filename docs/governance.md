# Library governance and the v1 candidate

[Compatibility data](../contracts/compatibility.json) is the machine-readable list of qualified profiles and dependency revisions. Unit tests compare all three reusable entrypoints, actual adapter checkouts, setup versions and fixtures. The Core helper checkout resolves to the executing reusable workflow SHA using the GitHub job context. Update the matrix, fixtures, evidence and pins in one PR. A schema change needs explicit compatibility review and regression cases for every previously supported consumer.

## Qualified candidate profiles

| Core example | Runtime and IaC | Linux artifact | Offline scope |
|---|---|---|---|
| aws-lambda | Go 1.27.5 and OpenTofu 1.11.8 | arm64 ZIP | Simulated delivery, recovery and original ZIP reuse |
| aws-ecs | Go 1.27.5 and OpenTofu 1.11.8 | arm64 OCI manifest | Build and reproducibility only |
| aws-python | Python 3.12 and Terraform 1.13.5 | amd64 ZIP | Simulated delivery with the reviewed provider-free fixture |

Feature runs with read-only repository permissions. Release and Main are simulations. Qualification is specific to each row. The external EC2 image pilot, IAM bootstrap, Node.js, Java, .NET, Rust, Azure and Google Cloud previews are outside this matrix. No row qualifies registry publication or AWS operations.

## Reviewing a library change

1. Confirm the intended base and head, diff, two-parent GitHub merge candidate, exact dependency revisions and compatibility. Only development to release/X.Y.Z and same-repository release/X.Y.Z to main qualify. Preparing a branch is never a delivery event.
2. Inspect the protected base, review threads, risk and recovery notes. Re-run checks if either parent changes. Resolve all conversations. A draft, conflict, missing result, unexpected skip, failure, cancellation or stale run blocks merge. Review workflow changes separately because PR code can modify the checks.
3. Require flowaxis-merge from the expected GitHub Actions workflow. It aggregates the module tests, candidate route, secret scan and applicable integrations. The Core fixture matrix is release-target only. Main promotion also requires review of the successful release evidence. The branch rules below block the merge without it. Never require a post-merge deploy as an earlier check.
4. After review and explicit operator authorization, integrate adapters before Core. Preserve reachability of pinned commits. Only merge commits are allowed, because squash and rebase would replace the commits that other repositories pin. Promote release to main through a separate reviewed PR. Enabling auto-merge on a pull request is the authorization to merge it, so do it only after the review.

### Branch rules

Since 2026-12-27 the 14 public repositories share these settings. The private `flowaxis-pipeline-proof` has none, because GitHub offers rulesets there only on a paid plan.

- `flowaxis-protected-branches` covers `main` and `release/*`: pull request required, conversations resolved, merge commit only, no deletion, no force push and no bypass. It requires `flowaxis-merge` from GitHub Actions.
- That check is not required when a branch is created, so that the flow can create `release/X.Y.Z` from `main`. The branch does not have to be up to date with its base, because `main` always has a merge commit that the release does not have.
- Require only `flowaxis-merge`. Some of the jobs that it aggregates are skipped, depending on the base.
- Auto-merge is available and a person enables it on each pull request. Do not enable it with `GITHUB_TOKEN`: GitHub starts no workflow for a merge by that token, so the version would get no tag.
- GitHub deletes the working branch after the merge. Release branches stay.

### Evidence for the release-target PR

- Compare each Feature preview record with the integrated candidate, source tree, tool versions, adapter pins, configuration and lock hashes. Match the matrix fingerprint and artifact subject. The three examples must each run once. Only the Docker jobs for the two ZIP profiles may skip.
- Review all eight dependencies of flowaxis-merge in Library checks, including the read-only safeguards and isolated custody jobs.
- Record the head, base, candidate, run links, expected skips and unresolved review decisions on the PR. Recheck both parents before integration. A passing candidate still requires human review and authorization.

## Publication is a separate decision

The library major v1 is an immutable tag on the reviewed v1.0.0 commit (core 7a3095df10470e6e90408df8f31d0cd8a9640366, iac-terraform 96658b6a4875d6710741b93cfcbe69de413bfc94). Schema v1, application versions and workflow versions are independent. An immutable library tag v1.X.Y must resolve to the reviewed commit. Majors never move: the immutable-version-tags ruleset blocks update, deletion and force pushes of v*, so any change after v1 ships as v2. Internal `uses: flowaxis-dev/...` references use `@vN`; third-party actions and adapter checkouts stay pinned to full commit SHAs. The offline check in tools/versioning.py rejects prereleases, unknown targets, mismatched SHAs and downgrades. It never writes a ref. A breaking contract needs a new major. For a regression, pin the last approved SHA and qualify a new patch. Never rewrite immutable tags.

Before any publication, verify private reporting, protected release tags, a narrowly scoped major-tag publisher, required checks, lock and dependency review, vulnerability scans, independent consumer tests and attributable evidence. Record release decisions separately. Future administration requires explicit approval.

## Evidence and trust

Feature emits an unsigned JSON record as a workflow output and in the preview log. It includes repository, run and attempt, event, source head, integrated SHA and tree, caller and reusable revisions, configuration and lock digests, matrix hash, architecture and local artifact identity. The OCI subject is the SHA-256 of the exact single-platform manifest bytes. A registry manifest needs its own readback. The record contains metadata only. A separate transfer retains the public Core Go Lambda ZIP for up to seven days.

Use tools.provenance.verify_run with independently collected expected inputs and the completed GitHub run. Read the run ID, attempt, workflow path, repository ID and referenced workflow revisions from the API. Match the merge candidate and reviewed inputs separately. A mismatched or missing field requires requalification. Untrusted job output alone cannot establish a trusted origin. This preview does not sign evidence or authorize downstream deployment. A future protected publisher must verify trusted builder identity, fresh checks, expiry, immutable artifact ID and bytes before reuse. Keep OIDC and attestation write permission out of Feature.

See GitHub's [workflow context](https://docs.github.com/en/actions/reference/workflows-and-actions/contexts), [reuse limits](https://docs.github.com/en/actions/reference/workflows-and-actions/reusing-workflow-configurations) and [artifact attestations](https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/use-artifact-attestations). Keep workflow nesting shallow and permissions non-increasing. Current paths use two workflow levels.

## Offline comparison across runs

Use tools.provenance.verify_pair with two independently collected triples (reported record, completed GitHub API run, expected manifest). Supply the push from pilot.yml and the PR from check.yml, a trusted UTC clock, ZIP or verified OCI manifest bytes and a persistent local SQLite connection in default transaction mode. Build expectations from reviewed refs, the merge tree, configuration, adapter matrix and independent ZIP bytes. Never copy the reported digest into expectations. Check the merge parents separately. The caller must validate the ZIP format for the selected runtime.

Both runs must originate in the expected repository, share the head, tree, profile, input digests and reusable revision, and be at most 24 hours old. The receipt binds both records. Consumption is atomic per repository, run and profile across attempts. Keep the ledger outside the checkout. This exercise detects drift and local replay. It cannot authenticate logs, sign a build, prove retention of original bytes or authorize deployment. OCI configuration IDs remain outside this check.

## Signed offline comparison

An independent reviewer verifies both runs and signs the pair after completion. This signature binds the records, timestamps, workflow paths and origin IDs. Feature never signs and receives no keys. Select an Ed25519 key outside the checkout. Pin its public key separately before reviewing the evidence. Never take the trusted key from a supplied bundle.

1. On a trusted machine, reconstruct the ZIP or call tools.oci.manifest_bytes on an independent OCI archive for the reviewed architecture. Inspect the merge parents and run IDs. Validate the exact builder and source inputs. A config ID or a tar hash cannot substitute for the manifest.
2. Call tools.signed_evidence.sign with both observations, verified bytes, UTC time and a dedicated key path. Transfer the detached OpenSSH signature and observations independently of the trust policy. The domain is flowaxis-offline-evidence-v1.
3. In a separate process call tools.signed_evidence.consume with the trusted public key, signature, same inputs, current time and persistent ledger. This path requires a valid signature before consumption. Unsigned verify_pair is a diagnostic only. Historical signature inspection must never refresh acceptance.
4. Run python -m unittest discover -s tests with OpenSSH installed. The tests create temporary keys. A simulated review key does not authenticate a hosted builder or establish permission to publish or deploy.

The local reviewer attests a comparison. Retention depends on the individual workflow and artifact. Production requires protected key management, immutable storage, trusted builder attestations and separate approval.

See [offline origin signing](custody.md) for the separate producer signature, trusted policy and one-use consumer ledger. Review signatures cannot replace origin signatures.
