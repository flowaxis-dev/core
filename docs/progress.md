# Engineering checkpoint

## Draft release pull request

`flow.yml` has the input `draft-release`, `false` by default. With `true`, the pull request from `release/X.Y.Z` into `main` opens as a draft, so a private consumer can run its checks once, when a person marks it as ready, instead of at every merge into the release. No permission changed, and the flow still never merges, enables auto-merge or marks a pull request as ready. Where GitHub refuses drafts, it opens a normal pull request. Verified by unit tests with a simulated GitHub. Not verified on GitHub yet: the first draft, the checks after the click and the refusal of a private repository on GitHub Free. The required check of the caller must fail in a draft and not be skipped. See [draft release](../README.md#draft-release).

## Choice of the runner

The reusable workflows take `runner`, `ubuntu-24.04` by default or `ubuntu-24.04-arm`. The list is closed, because a free label could send a job with credentials to a self-hosted machine. A run with `self-hosted` failed without starting that job. Library checks now run Feature, except the Lambda fixture that hands over its ZIP, and Review on both. The Release and Main simulations ran on ARM once, from a temporary branch. `custody.yml` stays on x86-64, because its reviewed commit has a lock without ARM. Nothing ran against AWS. See [the runners](runners.md).

## Required check and auto-merge

At the owner's request, the 14 public repositories now require `flowaxis-merge` on `main` and `release/*`, accept only merge commits, allow auto-merge and delete the working branch after the merge. The settings were read back from GitHub in all 14. This change only corrects the documents that still called the check advisory. See [the branch rules](governance.md#branch-rules). Verified later: core pull requests 40 and 41 entered by auto-merge that the owner enabled, and the tag and the Release `v2.5.1` followed.

## Lambda ZIP handoff retired

At the owner's request, `receive-lambda.yml`, `offline/hosted_zip.py` and their tests were removed. The check accepted only the first attempt of a run, so it failed in every pull request that the flow opened and a person released. It was outside `flowaxis-merge` and no delivery used it. The delivery simulation still takes the ZIP that Feature built, and `lambda-publish.yml` of `cloud-aws` still checks the digest of a real one. Older entries below describe the removed check.

## Release branches follow the sandbox

`release_flow.py` reads `aws.sandbox` from `pipeline.yaml` of the pushed branch. Active: it creates the release when there is none and points a pull request into `main` at it. Inactive: the pull request goes into `main`. Without the file, as in the FlowAxis libraries, nothing changed. Verified by unit tests with a simulated GitHub. The redirect has not run on GitHub yet, and consumers get it after `v2.2.0` and a new copy of `release-flow.yml`.

## Feature caches

Feature now caches the validated pipeline.yaml, the Go modules and the compile cache of the test job. Source-tree checks still run on a hit, and the build job restores no compiled objects. See [the cache boundary](feature.md#caches). Baseline before the change, run 51037324220: source 7 to 11 s, Lambda test 33 s, Lambda build 31 s. The first run of the change, 51237902146, had no contract or Go entry and passed: Lambda test 35 s, Lambda build 33 s, source 8 to 12 s. Consumers pinned to @v1.0.0 do not receive this until a new tag.

## v1 compatibility review (item 03)

The governance suite checks profile scope and uniqueness, release-target coverage, adapter repositories, setup versions and the merge job dependencies. EC2 remains an external build pilot. The [review checklist](governance.md) separates the original ZIP handoff from Library checks. No profile, version, pin or publication status changed.

## Go ZIP reuse (item 02)

The receiver now checks the original build log alongside the preview and Actions inventory. A replacement ID is rejected even for identical bytes. The checkout must contain both Go module files with the qualified contents. Regression cases in tests/test_hosted_zip.py cover drift, expiry, missing or duplicate receipts and mismatched jobs. See [the evidence boundary](promotion-simulation.md#go-zip-reuse).

## Same-event recovery (item 01)

The receiver interrupts Main after simulated readback and before its completion log. The confirm-delivery job reconstructs the same push and checks the target snapshot without downloading or rebuilding the ZIP. Tests cover missing, incomplete and mismatched state and a second Main attempt. This drill depends on a surviving job output.

## One eligible push per pair

The protected workflow elects one ref from repository activity instead of inspecting peer Actions completions. The receipt binds both activity records. Each stage takes an exclusive local claim. Tests simulate a separate runner without the peer log and an interruption after Main readback. Missing Feature qualification or unresolved ref activity blocks promotion. The trigger remains unqualified on real protected branches.

## Previous duplicate check

The second event checks the peer's successful run for the same delivery before downloading the ZIP. The PR exercises both orders with temporary Git branches and simulated peer logs, including a stale pair, failed run, incomplete history and conflicting markers. The protected trigger and live history lookup remain unverified on protected refs.

## Concurrent protected pushes

The protected runs share one queue. Each reads both live tips, checks their paths from the historical fork and simulates Release and Main at their respective revisions. The receiver tests both event orders with a fixed Feature, stale receipts, movement during selection and reverted peer changes. Protected activation remains pending integration.

## Recovery after a failed test update

The first CI run found a test coupled to the final position of Resume Main. It now checks that step by name and verifies the new rehearsal separately. The failed head changed no delivery inputs. A subsequent green Feature run can recheck the successful direct parent when both failures are verified. This cannot qualify an artifact from the failed run or bypass input changes.

## Isolated base resumption

The protected push receiver selects the original successful Feature qualification without waiting for a Feature update. It verifies the live heads, checks the original candidate parentage against the fork, then rechecks both stages. The PR runs a disposable Git rehearsal for each target with the transferred ZIP. Real protected refs remain untouched.

## Receipt portability

Read GitHub logs as UTF-8 on every host. The Windows default encoding failed on a real Actions log during an independent receipt check. This change only affects log reading and preserves the qualified ZIP.

## First resumed qualification

[Feature checks](https://github.com/flowaxis-dev/core/actions/runs/50700363060) at c756bf8 qualified ZIP 17396530067. The [resumption](https://github.com/flowaxis-dev/core/actions/runs/50700363031) checked the live Feature branch against the earlier draft fork and verified the same receipt in both stages, including simulated PROD readback. The intermediate run for eda7ff7 was superseded. The [documentation-only cycle](https://github.com/flowaxis-dev/core/actions/runs/50700878992) at bb9bd37 retained 17396530067 with a fresh receipt. Regression artifact 17395699832 remained separate.

## Automatic draft resumption

On Feature synchronization, qualify changed inputs at the tested tip or reuse the exact verified origin on documentation-only advances. Recheck both draft histories against their fork points and require a fresh Release receipt before simulated Main. The Go Lambda sample rejects embedded null bytes. No real deployment or protected ref changes.

## Stacked Lambda drafts

Added two read-only receivers for multi-commit draft PRs. The Release check validates Feature evidence and the original bytes. Main also verifies the Release receipt and runs the delivery model. Git history tests reject intermediate code drift even after a revert. No protected reference is moved.

## 2026-12-20 · Repeated delivery cycles

The receiver now finds the last delivery input change on the first-parent chain and revalidates its original producer for every synchronized cycle. It rejects missing, unrelated or changed origins. No migration exception remains. Each new regression fixture stays separate from promotion.

## 2026-12-20 · Hosted Lambda retention

New public Lambda ZIP uploads request seven days. The receiver enforces both the original run age and actual artifact expiry. Only the exact one-to-seven-day workflow change qualifies for migration. Private claims and earlier uploads retain their original deadlines.

## 2026-12-19 · Candidate pipeline contract and Go ZIP validation

Initial integration targets `release/0.1.0` from `feature/offline-foundation`.
See the [pull request and checks](https://github.com/flowaxis-dev/core/pulls?q=is%3Apr+head%3Afeature%2Foffline-foundation) for the exact head and merge candidate. Local scope only. No release or cloud qualification.

24 unit tests plus Lambda and ECS CLI validation.

Next step — Wire normalized parameters and artifact evidence into Feature. Qualify Docker and promotion gates before Release and Main.

## 2026-12-19 · F3 and F4

[PR #1](https://github.com/flowaxis-dev/core/pull/1) runs a read-only Feature matrix on the candidate merge. See [Feature](feature.md) for boundaries and pin updates. The fixtures cover native Go tests, Linux arm64 packaging, ZIP checks, an independent Buildx job for OCI, backend-free validation and a promotion preview. The previous local-only checkpoint is historical.

Core helpers d89fafe2, runtime-go 226376aa and iac-opentofu 72a85950. Run the full suite when changing these. Next qualify provenance and provider policy before any downstream reuse. No artifact publication, AWS validation or real PR creation by Feature.

[First matrix run](https://github.com/flowaxis-dev/core/actions/runs/50474246033) at 2cf3f273 passed 12 jobs and skipped only Lambda Docker. Both previews selected reuse for release/0.1.0. Check the PR for the current head after documentation and permissions tests.

## 2026-12-19 · F5

[PR #1](https://github.com/flowaxis-dev/core/pull/1) adds [offline delivery](delivery-simulation.md) with cloud-aws ef160e51, iac-opentofu 7e7b4ef3 and runtime-go 226376aa. The Feature pins remain unchanged. Five local integration cases cover two distinct Go ZIPs, isolated HOM, identity mismatch, drift, corrupt receipts, replay and explicit rollback. The original 29 Core tests remain independent. See the PR for current merge-candidate CI.

Next design F6 promotion gates with trusted evidence and explicit decisions. The current model owns code promotion in the Lambda adapter and infrastructure in IaC. No real provider execution, credentials, publication or tag.

## 2026-12-19 · F6

[PR #1](https://github.com/flowaxis-dev/core/pull/1) adds [Release and Main simulations](promotion-simulation.md) and shared adapter setup. Five Release and seven Main scenarios cover optional HOM, candidate invalidation, byte-for-byte artifact promotion, fresh checks, readback, replay and simulated immutable application tags. Use the PR checks for the exact merge candidate. F5 and Feature remain independent regression checks.

Next qualify governance, trusted event origin and evidence across runners before enabling writes. No protected ref, real environment or account is used as a simulation target.

## 2026-12-19 · F7 governance

PR #1 verifies merge parents, route, secrets and applicable checks. Review the latest flowaxis-merge job on the current candidate. No ruleset was changed and no major version was published.

The candidate validates contracts/compatibility.json against the checked-in workflows. Feature now uses the executing job SHA for its own tools. Review the [release gates](governance.md) before any integration. Signed attestations, tag protection, live deployment and cross-run authorization remain open.

## Python and Terraform integration

PR #1 adds a third Feature candidate and offline push/PR ZIP comparison. Run python -m unittest discover -s tests. Inspect the three integration groups and the simulation checks on the latest PR revision. External qualification uses flowaxis-dev/runtime-python#1. See docs/governance.md for the evidence model and limitations.

PR #1 adds repeatable OCI exports and detached offline review of paired records. Recheck both external pilots against this revision. The AWS simulation pin now runs its identity and OCI tests with F5. See docs/governance.md for boundaries.

Python promotion uses the same scenarios as Go plus noncanonical ZIP rejection. Thirteen Python tests passed locally. The external signed Feature comparisons remain tied to Core 2af7fd5fd42ef85bd8a59a4e9867cce66e786b18 and are never deployment approval.

PR #1 now exercises [offline custody](custody.md). The producer freezes and signs original artifacts before transport. Fresh receiver processes recover the Go and Python ZIPs for delivery simulation. Test keys are temporary. OCI layouts are supported in the offline harness. Check the latest delivery-simulation and flowaxis-merge results before review.

The pinned custody workflow separates build, issuer, relay and receiver. Local tests covered key substitution, mixed attempts and address drift. The simulation now pins cloud-aws 04e3164efc2d6c25064c7c9222dc28c818e27a22 for rollback checks. Historical receipts retain their own matrix.

The offline retention library verifies a detached signature before archival and at readback. Tests exercise SQL mutation guards, restart, concurrent receivers, expiry and substituted payloads. Only synthetic test keys are generated by CI. The private rehearsal retains a matching public ZIP outside CI. See [custody](custody.md).

The retention controller now requires a separate witness for new slots. A pre-witness reader cannot release new records. Local tests cover restoration of the archive, competing copies, interrupted reservations, key replacement and revocation. The witness must survive independently of the controller snapshot. See [operator procedure](custody.md).

The isolated worker independently validates signed tickets and session time. A separate checkpoint records witness state and a time floor. The private network-disabled container exercise rejected a coordinated archive and witness restore. The time source and three stores remain under one host administrator.

The delegated worker has no journal mount. A separate owner verifies the journal history and prior receipt. Time grants derive from an out-of-band UTC sample with a bounded monotonic lifetime. Local tests exercise rollback, time source loss, stale writers and denied acknowledgements. See [custody](custody.md).

The optional closed-receipt profile verifies a nonce-bound time response and a separate terminal timestamp. Local tests covered all custodian pairs, key aliases, equivocation, stale responses and wrong trust roots. Private rehearsal recovered a closed receipt without opening the supervisor journal. See [custody](custody.md).

The new read-only history path replays certificate checks at signed observation times. Current-time verification remains strict. A future-date test distinguishes chain expiry from preserved historical evidence. Private recovery used archived copies without the original stores. Revocation history remains unavailable for the original synthetic TSA.

The archive now checks the direct test TSA leaf against a preserved CRL at capture and historical review. Legacy software delivery observations remain readable with unavailable status. The signed review policy profile checks a separate owner, ordered versions, an independent head and cumulative key denials.

## Offline issuer status and policy succession

New snapshots preserve a direct issuer OCSP exchange alongside the CRL. Replay checks the original observation time. Four- and five-field snapshots remain inspection-only. Tested planned two-signature ownership transfers, stale heads, retired keys and cumulative denials with disposable identities. No live OCSP requests or operational key changes.

## Delegated OCSP and emergency recovery

The offline archive accepts a dedicated responder certificate as an eighth field. Seven-field direct replies retain their original verification path. Tested revocation, wrong purpose and removal of the delegate. Policy replay now distinguishes planned transfer from loss or compromise. Two external guardians and the successor sign emergency changes. No enrollment or operational key change is performed by CI.

## Archive timestamps and renewal

The offline rehearsal adds a detached archive timestamp and a second seal under a different test authority. Replay requires the reviewed software evidence, original approvals, policy head, ordered root pins and latest archive digest. Renew while previous status remains valid. No original observations, artifact deadlines or deployment permissions change.

## Archive digest migration and reference custody

Tested SHA-256 to SHA-384 timestamp migration, SHA-384 renewal and rejection of downgrade. Detached operator statements bind each root, version, policy head and archive commitments. Tests cover reordered references, stale receipts and overlapping roles. External administration of the operator and latest receipt remains unqualified.

## Reference operator succession and witness custody

Planned handover and emergency recovery use separate authorization rules. Witnessed references bind the authorized operator, receipt and handover to each archive version. The verifier checks the externally retained witness tip and rejects retired signers on new versions. Existing single-operator history remains readable under its original pin. Process separation on a single test host does not establish independent administration.

## Witness and reference guardian succession

The custody verifier replays planned changes, loss and compromise for the witness and either guardian. New keys are effective on the signed version. Exercises include successor checkpoints, authorization with updated guardians, retired keys and missing votes. The original operator-only and witnessed formats remain readable. This profile does not replace the separate review-policy guardians.

## Concurrent custody losses

Two separate keepers can replay witnessed history and sign identical deposits. Read-only reconciliation checks the current enrollment, expected witness tip and deposit digest and identifies affected role fingerprints. Tests cover all eleven combinations of two or more unavailable roles and conflicting, stale, missing or duplicated proofs. No automated re-enrollment or external service is involved.

## Controlled re-enrollment exercise

A local simulator checks the full reconciled incident, explicit two-person enrollment, six participant acceptances and a separate release challenge. Operator and witness prove control of the new keys for a synthetic check. SQLite serializes competing attempts in the same ledger. Read-only inspection verifies the signed transcript and externally retained receipt. The original scope stays frozen.

## Guarded drill recovery

Enrollment signatures and release challenges bind the supervisor-issued ledger identity. A second database retains logical state digests. Checks cover stale copies, mismatched identities, schema changes, missing files, interruption before commit, lost acknowledgements and concurrent consumption. Recovery reuses the durable challenge or verifies the completed receipt. This two-file profile is now restricted to pinned inspection.

## Coordinated rollback drill

A separate receipt database advances with the supervisor and enrollment ledger. Tests restore the pending pair after consumption, substitute or omit custody, change an earlier supervisor state and restore all three files against a retained tip. Pending and completed recovery still use the original signatures. The offline writer shares a host with the stores. Independent administration and durable external pin transfer remain open.

## Durable receipt handoff

The independent profile reserves a receipt before local commit and confirms it afterwards. Tests exercise lost initial and enrollment confirmations, a lost final response, a failed local commit after reservation, mismatched acknowledgements, stale snapshots, forks, missing sequences and profile downgrade. The three-file profile remains available. The independent profile assumes trusted channel routing and durable custodian state. An unmatched reservation freezes the drill pending independent reconciliation.

## Outstanding reservations

An explicit recovery path reconstructs bootstrap, enrollment or simulated probe state and compares its receipt with the isolated custodian before committing. Tests cover interrupted preparation, changed evidence, missing or substituted nonces, replay of confirmed receipts, concurrent completion and restoration of all three local files. The channel now forwards a sixth field on enrollment preparation. Older confirmed histories remain readable. Recovery of the custodian itself and independent administration remain open.

## Custodian recovery and authenticated pipes

Logical snapshots preserve the exact ordered reservations, confirmations and enrollment nonces under a separately retained SHA-384 checkpoint. A new private pipe profile authenticates both directions with a dedicated shared key and fresh challenges. Tests exercise restoration of a pending operation, live rollback, conflicting snapshots, invalid histories, replay, response tampering and lost acknowledgements. Shared-host rehearsal cannot establish independent administration. Key rotation and protection of the external checkpoint remain open.

## Channel key lifecycle and checkpoint retention

An operator-owned SQLite history retains the active key fingerprint and the authenticated custodian checkpoint. The pipe binds both endpoints to the pinned history receipt. Tests cover rotation with a pending enrollment, revocation, out-of-band replacement, retired keys, stale or missing history, concurrent rotation, unbound greetings and a lost acknowledgement followed by rotation. Independent administration, automatic recovery of a lost operator receipt and host-level isolation remain open.

## Operator receipt reconciliation and coordinated rollback

A mirrored channel registry checks two role-bound copies on each operation. Tests cover one missing receipt after rotation or revocation, rollback of the custodian and operator with an old receipt and either mirror, failure of the last insert, lost primary recovery, profile downgrade and a matching but illegal successor. Existing single-file drills retain their original inspection path. The three files share a trusted local writer. Replacing a lost mirror and independent administration remain open.

## Mirror replacement and joint loss

The operator can replace either fenced mirror from the primary and surviving mirror under a current receipt. Activation appends a role-specific event without changing the channel key, revocation or custodian checkpoint. Tests cover missing and corrupt files, a concurrent writer, stale evidence and sequential replacement during pending enrollment. Joint loss recovery requires two agreeing mirrors, an independent predecessor and the exact intent retained before the last commit. A failed retention callback prevents the registry append. The rehearsal assumes trusted retention and an operator who fences retired files.

Mirror history copy and activation now commit together. Failure during intent retention leaves the new file without usable history. The supervisor must fence the previous slot, preserve the interrupted file and use a fresh path for a verified retry.

## Signed precommit custody and multiple lost registry files

New mirrored enrollments can bind two independently pinned Ed25519 keepers. Both must persist and sign each intent before local commit. A separate recovery path replays both histories to an externally retained commit receipt and activates three fresh files together. Tests exercise stale, missing, swapped and divergent proofs, lost acknowledgements, a local abort after both signatures, downgrade rejection and revocation across reconstruction. The legacy digest profile remains separate. The exercise assumes trusted keeper processes, controlled access to their input and external fencing of retired paths.

## Intent keeper recovery and interrupted deposits

The optional escrow-v2 enrollment commits two ordered standby keys alongside the original pair. A keeper can restore its archived signatures to a fresh journal. Each slot can transition once with the other active keeper and its own standby. The channel remains revoked across maintenance. The operator can restart an interrupted local change from a trusted receipt and a separately retained intent. Reconciliation verifies the full signed prefix and each pending signature before requesting any deposit. Tests cover both activation orders, loss of an activation receipt, stale keys, invalid proofs, missing acknowledgements, replay and external operations. A local drill replaced both keepers sequentially after an interruption during the first activation. Independent host administration and replenishment of spent standbys remain open.

## Standby replenishment and simultaneous intent keeper loss

The optional escrow-v3 enrollment adds a distinct recovery authority to the original pair and their two standbys. Both active keepers confirm each renewal after the incoming standby accepts the spent slot. Joint recovery consumes both current standbys and suspends the channel. Each approval binds the identity, committed predecessor and ordered successors. Historical verification replays the changes from enrollment. Tests cover two recovery cycles, interrupted activation and renewal, stale or foreign approvals, historical key reuse, legacy profiles and full registry reconstruction. A separate authority succession procedure and recovery with incomplete exports remain open.

## Authority succession and lost keeper exports

The escrow-v3 history can now record a planned handover or a separately nominated emergency successor. The current authority and candidate sign nomination and planned rotation. Emergency recovery requires a new signature from the nominee, consumes that nomination and suspends the channel. Both active keepers sign each transition. Replaying the history selects the correct authority for subsequent joint keeper recovery.

A detached archive preserves the exact signed pair without private keys. Recovery checks a separately held digest, both signature chains and the external current receipt. Tests cover partial activation, stale acceptance, retired authority rejection, missing exports, corruption and rollback. Simultaneous loss of signing roles and loss of all copies of a signed entry still require suspension.

## Joint authority and keeper loss with redundant archives

A separate opt-in authorization binds the existing authority, nominee and ordered standby pair. Any change of roles cancels it. Joint recovery consumes the nominee and both reserves in one operator transaction, requires all three incoming signatures and suspends the channel. A single matching archive can recover both original signed journals under external pins. Tests cover interruption, invalidation, stale approvals, stale majorities, corrupt and missing files, readback and total loss. Independent failure domains and external pin recovery remain separate operational requirements.

## Recovering export references and rejecting coordinated rollback

A supervisor can enroll two fixed live reference stores at a trusted commit. They retain the original public policy, identity and successive committed receipts and archive digests. Both reserve the exact next intent before keeper deposits. Recovery waits for confirmation of the registry commit and all configured replicas. Tests cover stale working pins and replicas, a restored reference store, an external generation floor, interrupted deposits, failed reservation writes, mirror replacement and a full registry rebuild. This local SQLite exercise assumes trusted storage and path control. If both live stores are restored together, detection needs a separately protected current generation floor. Recovery after loss of a live store remains open.

## Automatic reference replacement and protected generation

ManagedTrust starts a new supervised run or reconnects an existing one without interactive pins. The supervisor creates both signed export copies after a registry commit and confirms the receipt, digest and sequence in two protected controls and two working stores. Missing working files are reconstructed at new names before use. Restart completes an eligible interrupted deposit or pending publication and verifies the committed state. Existing conflicting files and lost controls block recovery.

Tests cover single and double loss, stale histories, interrupted publication, lost acknowledgement, a partial deposit and preservation of damaged files. A six-process local drill advanced five generations and replaced three working files without a supplied hash or counter. Legacy export runs retain their original inspection contract. All stores in this drill share a host.

## Automatic recovery of protected controls

New managed enrollments bind the complete confirmed and pending histories and active routes to the supervisor root. Restart can restore one or both missing controls with no caller input. Seven regression tests cover loss after revocation, interruption, concurrent restart, partial deposits, stale replicas, root rollback, profile downgrade and insufficient evidence. Static-root enrollments keep their existing inspection path. Independent retention of the root across host loss remains open.

## Independent root retention and automatic operator recovery

The retained profile keeps the root outside the operator host and its archive vault. On restart the supervisor reconstructs a missing registry and both mirrors from verified signed history, reserves a rebuild and resumes interrupted publication. Eleven regression cases exercise loss, concurrent restart, interruption, stale backups, missing proof and policy mismatch. The private offline drill preserved revocation through two consecutive operator losses and a further restart. Physical separation, independent writer fencing and recovery after loss of the retained domains remain outside this simulation.

## Session fencing and trust domain restoration

The fenced profile serializes takeovers against active sessions and rejects old writers even at the same receipt. The independent supervisor records confirmed history, reservations and routes in the same transaction as the vault and anchor. A new session can restore both domains alongside the operator. Nine regression cases include interrupted installation, live takeover, simultaneous loss during revocation, stale backups and missing supervisor state. Legacy fixtures retain their original restart contracts. Independent physical storage and loss of the supervisor itself remain unqualified.

## Automatic supervisor replacement and isolated copy rejection

New fenced enrollments separate the locking authority from the recoverable supervisor. Resume restores a missing supervisor from the independently committed session and checkpoint. Takeovers check the enrolled deployment and database identities. A copied deployment cannot issue a session from its local state. Nine new tests exercise interrupted and concurrent replacement, joint loss during revocation, isolated copies, orphaned journals and stale session replay. The earlier supervisor-loss regression now exercises loss of the independent authority. All checks assume a trusted local filesystem and surviving keeper services.

## Storage migration and authority continuity

The original logical path follows the active storage generation. The supervisor can migrate proactively or on loss of the active directory or either authority record. The common gate commits the new route and retires surviving sources before reconstruction can write a keeper event. Twelve regression cases cover the previous layout, planned and automatic migration, concurrency, reservation checks, interrupted switches and rejection of old authority records. The exercise assumes a surviving common gate and at least one enrolled authority. Physical device failover is outside this local profile.

## Automatic recovery of a missing gate

Three fixed gate slots protect a common storage route. A restart can replace one missing slot before admitting writers. Route changes and retirement of available source authorities commit together. A verified legacy gate upgrades on restart and the authority format marker prevents reusing that upgrade path. Tests cover single-slot loss, migration, concurrent recovery, replay, conflicting survivors, journal ambiguity and interruption. This remains an offline exercise under a common filesystem locking authority.

## 2026-12-20 - Go Lambda and OpenTofu consolidation

Replaced the default Go package in delivery with the declarative Feature phases. A separate Lambda workflow output binds the reproduced ZIP to the same release PR attempt. OpenTofu validation precedes sealing. Delivery covers both received ZIPs through simulated Main and verifies publisher bytes. Profile versions come from the compatibility matrix. Preview and promotion share release syntax. Added regressions for evidence drift, IaC failure, invalid refs and non-boolean merge fields.

Use the current PR checks for acceptance. No cross-run Go transport, production identity, real AWS operation or major alias is enabled. Keep recovery experiments separate from the consumer path.

## 2026-12-20 - Witnessed Go ZIP between PR runs

Added offline.go_zip over the existing ticket, witness and single-consumption ledger. A second successful PR run must match the complete Lambda example and report the same ZIP. Tests cover restart, replay, incomplete storage, drift, stale or premature runs, foreign callers and invalid ZIPs. The private controller retains reproduced bytes separately from CI. The hosted workflow and adapter pins are unchanged. No publication or production rollout.

## 2026-12-20 - Original ZIP handoff between hosted runners

The internal Lambda build uploads only its verified ZIP. A distinct delivery runner downloads it without extraction, validates the ZIP and checks its SHA-256, candidate tree, head, workflow and run evidence. Release delivery builds only the alternate rollback fixture. Main-target standalone regression keeps its own build. Tests cover absent, ambiguous and substituted input plus transfer scope. The public sample is retained for one day. The private cross-run archive and production authorization remain separate.

## 2026-12-20 - Independent GitHub Actions runs

Added Lambda ZIP handoff on internal release PRs. The second workflow waits for the matching Library checks producer, verifies the API and Feature record against Git, downloads the original ZIP by ID and exercises simulated Main without rebuilding. Tests cover wrong PRs, forks, failed or retried producers, timeout, duplicate runs, artifact substitution and expiry. Review both checks and their run IDs. The one-day public sample and private offline retention are separate.

## 2026-12-20 - Promotion across three Git revisions

The independent receiver now selects the previous Feature qualification on PR synchronization. It checks historical merge parents and input continuity, downloads the previous ZIP separately, and exercises Release and Main against real distinct Git revisions with synthetic approvals. The simulated tag and publisher are checked after delivery. Tests cover false ancestry, changed inputs, wrong parentage, reused IDs, attempts and digest drift. Protected branches and tags are unchanged.

## 2026-12-21 - F7 integration of the protected bases

The 14 foundation and preview PRs were merged into release/0.1.0 with merge commits, adapters first and Core last, so every pinned adapter revision stays reachable. Release/0.1.0 is then promoted to main through one PR per repository. The rehearsal drafts #2 and #3 stay open and are not merge requests.

The protected-lambda workflow ran on the integrating push and failed closed with "non-forward push or changed delivery inputs": the push introduced every delivery input, and selection also requires the open foundation draft, which no longer exists. This is the documented behaviour; the rehearsal stays inactive on the protected bases. No tag, GitHub release, Ruleset change, credential or AWS operation. The real AWS pilot (F8) is cancelled; validation stays offline.

## 2026-12-21 - Immutable v1.0.0 library tags

The protected-lambda rehearsal now selects the merged foundation PR after integration (PR #8) and passed on release/0.1.0 and main. Annotated tags v1.0.0 point to the main heads of the qualified matrix: core 7a3095df10470e6e90408df8f31d0cd8a9640366, runtime-go b9b97ca1269b35f3cc96756cbbadf03d3c81fbb4, runtime-python 69a4cac40bad382697b4baece7a8b892e6fcc5bd, iac-opentofu 7fcd007cf70c406508947f672ee2bbefa842d0f9, iac-terraform 96658b6a4875d6710741b93cfcbe69de413bfc94 and cloud-aws 2ace568f793cd137716da8177d1ed0c6058c3c38. The immutable-version-tags Ruleset blocks update, deletion and force pushes of v* without bypass; moving and deleting v1.0.0 were refused. No GitHub release and no moving major v1: that Ruleset would freeze it, and the governance conditions for the major alias (qualification, required checks, scoped publisher, dependency and vulnerability review) remain open. contracts/compatibility.json stays a candidate. The original Lambda ZIP expires on 2026-12-28; later protected pushes fail closed until a new release PR qualifies a new origin.

## 2026-12-23 - Retire the Core ZIP reuse rehearsals

At the owner's request the Protected Lambda rehearsal and the related reuse of the original Lambda ZIP were removed: protected-lambda.yml, rehearse-lambda.yml, the foundation resume-stack and confirm-delivery jobs and the prior-revision promotion steps of receive-lambda.yml, offline/base_resume.py, offline/resume_zip.py, offline/revision_promotion.py, offline/stacked_zip.py and their tests, plus the merged-PR branch of offline/hosted_zip.py. Delivery validation belongs to the consumer repository owner. Each consumer runs Feature, Release and Main from its own `pipeline.yaml`: build, tests, artifact validation and IaC validation run on that repository's candidate. Core no longer keeps a push rehearsal that reuses its own original Lambda ZIP across protected branches or PR revisions. The Lambda ZIP handoff keeps checking the ZIP of the same candidate. The immutable v1.0.0 tag still contains the retired workflow. Draft PRs #2 and #3 lost their function when the foundation PR merged and remain open as history.


## 2026-12-25 - Configured but disabled HOM

The schema accepts `aws.hom.enabled: false` together with a complete target. Partial targets and a target for another service are still refused, and every configuration valid before remains valid. New `tools/resolve_target.py` and `target.yml` expose one Lambda target to callers and refuse a shared PROD and HOM account. Contract and target tests pass locally. The simulations keep requiring `enabled: true`. The helper workflow was not run and nothing touched AWS.

## 2026-12-26 - pipeline.yaml v2

New contract `contracts/pipeline-v2.schema.json`: `sandbox` instead of `hom`, `aws.prefix` instead of `roles`, and an optional `infra.destroy`. The `v1` schema did not change. `target.yml` now takes an action, decides the environment by the branch and requires `v2`. Its input `environment` and its role outputs, published in `v1.1.0`, are gone: callers of that tag keep working, and `v2` is a new major. `examples/delivery` has the file and the caller workflow, and a test compares the caller with the outputs of `target.yml`. Contract, target and workflow tests pass locally. The workflows were not run and nothing touched AWS.

The account test of the custom subject was skipped by decision of the owner. The README now says that it is untested and that no state may move before it.

## 2026-12-26 - Automatic release tags

New `flow.yml`, `tools/release_flow.py` and `tools/release_tag.py`, asked by the owner for FlowAxis and for the consumers. A push to a feature opens its pull request into the open release, a push to the release opens the one into `main`, and the merge into `main` creates the version tag. Core calls it from `release-flow.yml` and `examples/delivery/release-flow.yml` is the copy for consumers. Unit tests run the whole path against a stub of `gh`. The custody issuer now accepts every `release/X.Y.Z`, because Core leaves the fixed `release/0.1.0`. No pull request was opened and no tag was created by a real run yet: the first tag is the merge of `v2.1.0`.

## 2026-12-27 - Same branch names in Feature, review and the release flow

`feature.yml` and `review.yml` refused `feat/**`, `chore/**` and `claude/**`, for which `flow.yml` opens pull requests. They now accept the same names, and a test compares the three with the example caller. Feature also accepts a pull request into `main` while `aws.sandbox` is off in `pipeline.yaml`, and still refuses it with an active sandbox. Unit tests pass locally. The workflows were not run.

## 2026-12-27 - Dependabot and GitHub Releases

`review.yml` and `feature.yml` accept `dependabot/**` when the author is `dependabot[bot]` and the branch is in the same repository. The route did not change: `main` still takes only a release, and Feature takes `main` only with the sandbox off. `flow.yml` points the pull request of Dependabot at the open release. `release_tag.py` publishes the GitHub Release after the tag, and the new input `access-template` marks the versions that need a manual UPDATE of the access stack. `examples/delivery/dependabot.yml` is the copy for consumers. Unit tests pass locally, with a simulated GitHub and with the real shell of both route steps. No pull request of Dependabot and no Release went through it yet, and nothing touched AWS.

## 2026-12-27 - Static sites

`pipeline.yaml` v2 accepts `runtime.language: node`, `deployment.service: static-site` and the block `static-site` in each environment. The change is additive: every valid file stays valid, and `v1` did not change. `target.yml` has the actions `site-deploy` and `site-rollback` and the outputs `service`, `output-directory` and `rollback`. It refuses an action of another service. Feature builds and tests a site with `runtime-node`. The major tags of the other repositories are older than sites, so the example workflow names exact versions. Contract, target, workflow and Feature tests pass locally. The workflows were not run, no Angular application was built and nothing touched AWS.

## 2026-12-27 - Fewer billed runs of the release flow

Asked by the owner after a measurement of three private consumers from 23 to 27 December: the `pull-request` job of `flow.yml` took 11 seconds and was billed as one minute on every push, 134 of 956 billed minutes, and most runs only found the pull request already open. The job now starts a runner for the push that creates a working branch, for every push to `release/X.Y.Z` and for the pull request events as before. A skipped job is not billed. The new input `every-push` restores the old behaviour. Not covered by itself anymore: a branch created without commits and a branch used again after its pull request was merged, which need a pull request opened by hand. Permissions, the tag job and `tools/release_flow.py` did not change. Unit tests pass locally. The workflow was not run, and the saving was not measured on GitHub yet.

Feature still has five billed jobs for a ZIP. Joining `validate` and `preview` would save one minute for each run, but it would put the read token and the evidence record on the runner that validates the infrastructure of the caller. It was left as it is, pending a decision of the owner.

## 2026-12-27 - Build variables of static sites

`aws.<environment>.static-site.build-env` in `pipeline.yaml` v2 lists variables `PUBLIC_*` for `npm run build`. The change is additive and optional. `target.yml` has the new output `build-env`, which the caller passes to `site-publish.yml` of `cloud-aws`, and Feature builds with the values of the next environment. Feature pins the packager of `runtime-node` `v0.3.0`. Contract, target, Feature and workflow tests pass locally. The workflows were not run and nothing touched AWS.

## 2026-12-29 - GitHub App required by the release flow

Asked by the owner. The `pull-request` job of `flow.yml` now creates an installation token of a GitHub App from `app-client-id` and `FLOW_APP_PRIVATE_KEY`, for the repository of the run, with contents read and pull requests write. `FLOW_TOKEN` and the fallback to `GITHUB_TOKEN` are gone, so this ships as the major `v3.0.0`. A missing or refused App stops the job with the names of what is missing. `GITHUB_TOKEN` still creates the release branch, so that a new branch starts no delivery, and still creates the tag and the Release. A pull request of a release into `main` no longer starts the job, which had nothing to do there. Unit tests pass locally, with a simulated GitHub and the real shell of the check. The owner then created one App for three organizations, and run 52424563472 created and revoked its token in Core. A run of a branch that was already deleted, started again, failed with HTTP 404; it now says that the branch does not exist and succeeds. The first pull request of the App and the start of its checks were not confirmed when this was written.

## 2026-12-30 - Target as a step

Asked by the owner after the consumer Luxor reported 380 billed minutes in December for the separate `target` job. The new composite action `.github/actions/target` does the work of `target.yml` inside a job that the caller already has. Both use `tools/resolve_target.py`, and tests keep their inputs and outputs equal. `target.yml` did not change. The action reads `pipeline.yaml` from the commit of the run through the GitHub API, needs no checkout and leaves the Python of the job alone. It has no AWS credentials, and the trust policy of each role is still the only authorization. It saves a billed minute only when it joins a job that runs anyway.
