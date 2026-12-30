# Roadmap

Item 03 · [Candidate review](docs/governance.md) covers three offline profiles. Human review, integration and stable publication remain separate decisions.

Item 02 · Reuse the original Go ZIP only when the upload receipt, Feature evidence, current dependency files and unexpired artifact agree.

Item 01 · Same-event recovery implemented in the offline receiver. Acceptance requires one Main effect and confirmation on a separate runner without artifact access.

| Priority | Item | Status | Acceptance |
| --- | --- | --- | --- |
| P0 | Organization bootstrap | 14 repositories verified; `flowaxis-merge` required since 2026-12-27 | Verify access and rulesets independently |
| P0 | Candidate contract + validator | PR #1 | Positive/negative schema tests; CI on exact SHA |
| P0 | Community defaults and profile | In review | PR and rendered profile review |
| P0 | Feature routing + Go | PR #1 integration | Build/test, offline IaC, correct PR gating |
| P0 | Docker validation | PR #1 Buildx | Real Docker build, failure and skip tests |
| P0 | OpenTofu and AWS adapters | F5 integrated in PR #1 | Keep synthetic authorization and state separate from operational gates |
| P0 | Release/Main | F6 simulation with seven-day original Feature ZIP across cycles and distinct revisions in PR #1 | Qualify event provenance and durable evidence before real promotion |
| P0 | Governance and versioning | F7 integrated on 2026-12-21; immutable v1.0.0 tags on the six matrix repositories, moving v1 not published | PR origin checks, identity, protected tags and checks |
| P0 | Integrated MVP | Offline in PR #1 | Transfer the original Go ZIP across runners and independent PR workflows, validate OpenTofu, recover and promote exact bytes, exercise rollback |
| Later | Optional IAM bootstrap | Offline preview | Independent authorization and testing |
| P1 | Python, Terraform | Feature candidate | Qualify independent ZIP evidence and reviewed provider-free validation |
| P2 | Other runtimes/clouds | Independent previews | Independent contract and integration tests |

No major tag will be released until the corresponding compatibility and integration gates pass.
F7 integrated on 2026-12-21. The protected-lambda rehearsal was retired on 2026-12-23: consumers validate delivery from their own pipeline.yaml. F8 cloud pilot cancelled in favour of offline tests.

- Offline qualification in PR #1 covers OCI manifest reproducibility and signed comparison across runs. Protected signing, storage, registry readback and live approval remain separate gates.

- Python Release and Main in simulation. Keep runtime dependencies and actual Terraform execution outside this profile.

- Origin signing and custody in offline review. Verify no-rebuild delivery and tamper rejection. Managed custody, protected issuer identity, retention, recovery and real deployment authorization remain open.

- Four-runner public fixture check in review. Qualify durable immutable storage and a separately administered issuer before any live use.

- Independent offline countersignature and local append-only archive in review. Track whole-database rollback protection, independent clock and external retention enforcement separately.

- Separate offline witness, rotation and irrevocable key denial in review. Qualify independent administration and protection against coordinated rollback before live use.

- Container-isolated worker, checkpoint outside coordinated snapshots and signed time sessions in offline review. Qualify a separately administered checkpoint, external time authority and recovery from an interrupted checkpoint before live use.

- Delegated append-only checkpoint and external UTC input under offline review. Qualify independently administered receipt escrow, authenticated UTC provenance and interrupted commit reconciliation.

- Two-of-three terminal receipt recovery and offline RFC 3161 verification in review. Qualify independent operators, traceable UTC, root lifecycle, revocation and long-term evidence preservation before live use.

- Historical verification and separately pinned archive policy in offline review. Detached archive timestamps and same-algorithm renewal exercised with disposable authorities.

- Direct test TSA CRL capture and signed append-only review policy updates in offline review. Direct issuer OCSP and planned owner transfer are now covered offline. Offline tests also cover delegated OCSP and owner loss or compromise. SHA-256 to SHA-384 archive migration and signed operator receipts are covered offline. Reference operator transfer, emergency recovery and a separately signed custody chain are covered offline. Witness recovery and ordered guardian replacement are covered offline. Dual deposits and read-only reconciliation after concurrent loss of custody roles are covered offline. A separate local re-enrollment drill checks two decisions, six fresh acceptances and one simulated resumption. A separate SQLite supervisor checks one-sided rollback and interrupted writes. A third receipt chain detects coordinated restoration of the ledger and supervisor. A detached current pin also detects restoration of all three stores. A separate offline custodian reserves receipts before local commit and reconciles missing confirmations. An explicit recovery path can complete an exact outstanding reservation after local rollback. The custodian can restore a pinned logical snapshot and authenticate private pipe exchanges. An operator registry retains authenticated checkpoints across planned rotation, revocation and recovery. Two independent local mirrors support one lost operator receipt and fresh-file registry restoration. Single-mirror replacement and joint primary and receipt recovery are exercised offline. Activation rollback is tested. Two signed keeper journals and a separately pinned commit receipt support full set reconstruction offline. Verified keeper restoration, one preauthorized standby per slot and partial local deposit recovery are covered offline. New escrow-v3 enrollments support replenishment of spent slots and joint keeper recovery under an independent approval. Authority rotation, preauthorized succession and recovery from a detached export archive are exercised offline. Preauthorized joint succession and pinned replica recovery with fresh-path replenishment are covered offline. Recovery of working pins and detection of coordinated replica rollback are covered offline with paired reference stores and an optional external sequence floor. Managed offline runs advance the protected generation automatically and replace one or both missing working stores. New supervised enrollments also recover one or both missing controls automatically, including interrupted replacements. The retained offline profile now separates the checkpoint from backups and automatically rebuilds a lost operator host. New supervised sessions fence previous writers and restore missing anchor and vault domains automatically from independent state and signed keeper histories. The external custody profile also restores the supervisor and rejects isolated filesystem copies under a common locking authority. Offline migration rebuilds a fresh storage generation on directory or authority loss, with transactional route switching and replicated authority. An exclusive local restart restores one missing gate from two agreeing peers, preserving the active storage route and rejecting retired origins. Physical relocation, loss of gate quorum, production chains and operational authorization still require qualification.

- Go Lambda offline custody in PR #1. Compare two distinct successful Core PR runs against one witnessed ZIP. Same-run hosted transfer is limited to the public Go example. Production retention remains unqualified.

- Exercise the original Go ZIP across separate Feature, Release and Main drafts with multi-commit histories. Protected integration and production remain unqualified.

- Automatic resumption on Feature advances with multi-commit qualification and no rebuild during promotion. A read-only protected push workflow serializes isolated and simultaneous advances on compatible histories. Both protected tips are checked again before each stage. Elect one push before download from repository activity. Test loss of peer logs and failure before completion. Keep the original Feature evidence mandatory. Activation and a real protected push remain unverified until integration.

- Feature caches the validated pipeline.yaml, Go modules and the test compile cache. Billed minutes on private consumers depend on job count, which did not change.

- Configured but disabled HOM and the `target.yml` helper in review. Published in `v1.1.0`. The next item replaces it in `v2`.

- `pipeline.yaml` v2 in review: `sandbox` and `prod` by branch, three actions, `infra.destroy` and no roles. Next: tag as `v2` together with `bootstrap` `v8`, `cloud-aws` `v7` and `iac-opentofu` `v3`, then confirm the subject by repository ID in a real account.

- Automatic pull requests (feature to release, release to main) and release tags in review. Next: confirm the first run with `v2.1.0`, then call `flow.yml` from `bootstrap`, `cloud-aws` and `iac-opentofu`.

- Release branches that follow the sandbox in review: an active sandbox creates the release and redirects pull requests from `main`, an inactive one skips it. Next: tag `v2.2.0`, then update the copy of `release-flow.yml` in the consumers and confirm the first redirect on GitHub.

- Pull requests of Dependabot and GitHub Releases with the notice of a manual UPDATE in review. Next: tag `v2.3.0`, which publishes the first Release, then pass `access-template` in `bootstrap` and confirm the first pull request of Dependabot in a consumer.

- Fewer billed runs of the release flow in review: only the push that creates a working branch starts a runner. Next: tag it, update the copy of `release-flow.yml` in the consumers and compare the billed minutes of one week.

- Static sites in review: `site-deploy`, `site-rollback` and the Feature route for Node.js. Next: tag `v2.4.0` after `runtime-node` `v0.2.0`, `bootstrap` `v8.4.0`, `cloud-aws` `v7.1.0` and `iac-opentofu` `v3.4.0`, then deliver the first Angular site to a sandbox.

- Build variables of static sites in review. Next: merge `runtime-node` `v0.3.0`, `iac-opentofu` `v3.5.0` and `cloud-aws` `v7.2.0`, tag `v2.5.0`, then set `PUBLIC_SITE_URL` in `mfe-luxor`.

- GitHub App required by the release flow in review. The App of the owner exists. Next: tag `v3.0.0`, update `release-flow.yml` in the other FlowAxis repositories and in the consumers, and confirm that the checks of the first pull request of the App start alone.

- Draft pull request of a release, by the input `draft-release`, in review. Next: tag `v3.1.0`, change the checks and `release-flow.yml` of one private consumer, confirm the draft and the checks after Ready for review, then compare the billed minutes.

- `target.yml` also as the composite action `.github/actions/target` in review. Next: tag `v3.1.0`, join it to an existing job in the consumers and compare the billed minutes.
