# AGENTS.md

- For v1 review, compare contracts/compatibility.json with the exact release-target fixtures and preview records. Keep external pilots separate. Check Lambda ZIP handoff independently of flowaxis-merge and never infer publication approval from CI.

- Before hosted Lambda reuse, require the original build upload ID and digest, preview provenance and unchanged app/go.mod and app/go.sum. Missing evidence blocks selection. Keep the runtime pin and the public fixture separate from the external EC2 pilot.

- Keep confirm-delivery read-only. Recover the same event from the simulated target before requesting a ZIP. Reject missing recovery evidence or drift. Never rebuild or replay Main to infer success.

- `pipeline.yaml` describes the application, not the orchestration or permissions. Major contracts remain backward compatible after publication.
- Keep Feature, Release and Main as the three public entrypoints. Use static, allowlisted adapter references; never execute arbitrary YAML as shell code. No AWS credentials on Feature.
- Mandatory checks fail closed; only explicitly inapplicable jobs may be skipped. Main and release branches require PRs. No automatic merge, bypass or infrastructure changes without authorization.
- Use ephemeral runners, least privilege, OIDC, immutable artifact digests and exact-plan apply. Treat PR code and build inputs as untrusted. Preserve environment isolation and prevent stale revisions from deploying.
- Public examples use synthetic account IDs only. Never log state, private plan content, secrets or credentials.
- Update roadmap and technical documentation; distinguish local tests, CI, sandbox and real deployments.

Read roadmap.md and docs/progress.md before changes and update both with scope, verification and remaining work.
When updating Feature, read docs/feature.md. Pin the adapter and Core tool revisions and verify both ZIP and OCI PR candidates. Keep promotion read-only.
Keep F5 in a separate contents-read PR job. Use synthetic claims and temporary state. Re-run adapter and integration tests whenever pins change.
Keep Release and Main simulations read-only. Test both HOM modes and fail closed on stale evidence, denied approvals, uncertain readback and tag collisions.
Preserve the flowaxis-merge result check and the read-only review workflow. Pin shared flowaxis-dev workflows and actions to immutable major tags (`@vN`, protected by the immutable-version-tags ruleset); a change ships as a new major. Pin third-party actions by full commit SHA.

Preserve the Python ZIP and reviewed Terraform fixture alongside the two Go scenarios. Verify independent push and PR evidence against bytes and test durable replay rejection. Never authorize a deployment from the comparison.

Keep signing offline, outside Feature and consumer code. Check two independent OCI exports by manifest digest. Test invalid signatures, replay and stale inputs. Do not trust a key from the supplied evidence.

Run the full Go and Python promotion suites for both HOM modes when changing simulated delivery. Keep the engine-neutral mock ledger separate from real plan execution.

Read docs/custody.md before changing origin signing or transport. Keep origin and review signatures in separate namespaces. Never pass persistent keys to a PR. Test substitution, replay, expiry, concurrent claims and no-rebuild delivery.

Keep the hosted custody exercise pinned twice as described in docs/custody.md. Review issuer code and caller separately. Permit only the public fixture. Never grant write or id-token permissions to this rehearsal.

Keep offline retention outside Actions and separate from the pinned runner executor. Never source authority or expected tickets from the archive. Verify retries, SQL replacement, concurrent consumption, tampered snapshots and both time limits.

Require a separately pinned witness on new retention operations. Exercise stale copies, partial commits, competing controllers, retired and revoked keys. Do not restore the witness alongside the archive or enroll historical receipts again.

For the isolated worker, read docs/custody.md. Preserve the private supervisor pipe, independent time key and checkpoint. Test clock replay, drift, expiry, interrupted state and coordinated rollback. Do not mount the archive or private keys in the worker.

Keep delegated checkpoint state and time signing keys off the worker. Require an independently pinned journal tip, a bounded external UTC sample and fail-closed acknowledgements. Test stale writers and restoration of the journal itself.

Use a dedicated test TSA root and three distinct public keys for terminal escrow. Never enroll keys from a recovery bundle, reuse closed identities or treat archived UTC evidence as live time. Keep private material and production endpoints out of tests.

Keep historical inspection isolated from live pipeline verification. Require prior current-time validation, authenticated observation times and an independently pinned review policy. Never enroll expired artifacts or infer a clean revocation history from missing records.

Require a verified issuer CRL for new software timestamp archives. Preserve legacy evidence as unavailable for issuer status. Keep independent review policy pins and signed history outside the evidence store. Never modify a closed snapshot to add later status.

Keep both original OCSP DER messages alongside the mandatory CRL. Preserve unavailable status for legacy archives. Require both owners to sign planned transfers and pin the latest head independently. Never infer recovery authority from the archive.

For delegated OCSP retain the DER signer certificate and verify its authorization and issuer CRL at observation. Keep the emergency guardian pair independently pinned outside the archive. Require both signatures and successor acceptance. Never replace unavailable guardians from supplied evidence.

For archive timestamps use offline.renewal on a verified closed history. Pin the ordered archive roots and latest head separately. Never extend an expired status window, replace old evidence or use archive timestamps to grant live clock or deployment rights.

For archive migration keep all original bytes, rebuild coverage from review and replay, and never downgrade a SHA-384 chain. Authenticate the reference operator and latest receipt independently. Keep operator keys and private reference records outside the archive and CI.

For witnessed references pin enrollment and the latest witness checkpoint outside the archive. Never fall back to the legacy receipt on error. Require an independently signed checkpoint for each version, separate guardian keys and a fresh successor. Never reissue under closed test identities.

For witness and reference guardian changes, allow one fresh successor per archive version. Require all unaffected roles and successor acceptance, plus outgoing approval for planned changes. Stop on multiple unavailable roles or an unconfirmed prior witness tip. Do not change policy guardians implicitly.

For simultaneous custody losses, keep issuance suspended. Use offline.reconciliation only with two independently pinned keepers, the original signed history and the separately retained deposit digest. Never turn an incident report into a new enrollment, checkpoint or deployment approval.

Keep offline.resumption isolated from issuance. Reconcile the full signed incident again at each stage. Use two independently pinned drill approvers, fresh participants and a new simulation identity. Never reset a ledger, reopen a source or treat a synthetic result as live authority.

For new drills retain the Ledger identity and supervisor database separately from the primary file. Never recreate either after a fault or retry under a fresh identity. Recover pending challenges or verify completed receipts against the same incident. Do not enable WAL. Legacy single-file and two-file ledgers permit pinned inspection only. Require a separate custody database outside both backup sets for new drills. Preserve detached custody tips independently. Never replace a stale pin from the restored files.

Use offline.transfer for new independent custody drills. Pin the custodian identity and private channel before local provisioning. Keep the custodian database outside the writer. Reconcile lost confirmations against the exact committed receipt. Never clear an unmatched reservation, adopt restored pins or fall back to local-only mode.

Reconcile only exact pending receipts with the original signed inputs. Preserve enrollment nonces with their reservations. Keep nonce and reserved requests read-only. Never synthesize a lost nonce or accept a confirmed reservation as pending.

For custodian recovery use only a fresh path, a pinned identity and an independently retained latest snapshot digest. Keep snapshots private. Use offline.custody_channel with a dedicated ephemeral test key and fresh pipes. Never send bootstrap, backup, restore or keys over the data channel. No fallback after authentication failure.

Use offline.channel_registry.Registry on both ends of managed custody pipes. Keep its writer outside the custodian. Pin its latest receipt separately from snapshots and the registry. Do not derive the expected receipt from restored files. Fence old workers before key changes and never downgrade a managed connection.

For mirrored registries keep operator, east and west in separate backup sets with fixed roles. For receipt-only loss require all three histories and the independently retained immediate predecessor. Never vote, auto-repair, reuse a restored primary or switch to the unmirrored profile. Always rebuild on a fresh path with both mirrors and the latest trusted receipt or the joint loss evidence below.

For joint primary and receipt loss, require both role-bound mirrors, the independent immediate predecessor and a separately retained precommit intent. Never generate that evidence from the surviving files. Replace only one fenced mirror at a time from the primary and the other mirror with the trusted current receipt. Rebind both channel endpoints and retain the replacement receipt before resuming.

For the escrow profile pin two ordered Ed25519 keeper keys outside the registry before enrollment. Require both signatures on every transition including enrollment and maintenance. Keep private keys and journals outside the operator. Never substitute an unsigned digest. For multiple lost slots fence the entire old set and use Registry.rebuild_set only with both full signed histories and the independently retained current committed receipt. Preserve interrupted targets. Rebind both endpoints only after retaining the new receipt.

Recover an intent keeper only from two verified current exports and the independently held receipt. Fence the old writer. For single key loss require an unused standby pinned to that slot and the other active keeper. Preserve legacy policies. Reconcile only one authenticated local successor with the independent intent saved before the first deposit. Never infer a commit from signatures or finish a custodian exchange locally.

Only escrow-v3 supports renewing consumed slots and recovering both intent keepers together. A new standby must sign its acceptance and both active keepers must deposit the renewal. For dual loss require both complete exports, an external committed receipt, two unused pinned standbys and authorization from the separately enrolled recovery authority. Fence both retired writers. Keep the channel suspended until explicit recovery with a fresh channel key. Never retrofit an authority or reuse any historical key.

For escrow-v3 authority rotation require outgoing approval and incoming acceptance at the pinned receipt. Preauthorize a distinct emergency nominee before loss. Emergency activation requires fresh acceptance from that nominee and suspends the channel. Require both active keepers throughout ordinary authority succession. After each commit preserve the signed export pair off-host and pin its digest separately. Only recover missing exports at the trusted current receipt. Stop on missing evidence. Simultaneous loss requires the explicit prior authorization below.

For joint authority and keeper loss, require escrow-v3, a committed authorize-joint event covering the current nominee and ordered standby pair, both signed histories and the independent current receipt. A role change cancels joint approval. Fence all three writers. Require fresh nominee acceptance and both standby deposits. Keep traffic suspended until fresh channel key recovery. Preserve redundant archives in distinct failure domains. Use only the independently pinned digest and receipt to select a copy. Never vote or overwrite a failed path.

For legacy protected export references use offline.export_trust.ExportTrust with two fixed, ordered live databases outside all registry and replica backups. Pin the enrollment root separately and preserve the last confirmed sequence as a floor in another domain. Attach the original trust handle before every registry write and pass it into rebuild_set. Confirm the actual commit with verified replicas before resuming. Never enroll again after loss, import a root from a backup or bypass a pending or divergent pair.

Use offline.managed_trust.ManagedTrust for new supervised offline runs. Start once in a new supervisor directory. Resume automatically on restart, never enroll again after loss. Let the supervisor own archive names, digests, receipts, replacement paths and minimum generations. Require both controls to agree before use. New enrollments automatically rebuild absent controls from checkpoint-matching live histories. Keep the root separate from backups. Preserve existing files and block on unresolved reservations, divergent histories or missing proof. Legacy static roots cannot authorize control repair. Do not require users to copy pins or update counters.

Use offline.host_recovery.start once for a new retained deployment and offline.host_recovery.resume on every operator restart. Protect anchor and vault independently of the replaceable host. Fence old writers first. Require the original keeper policy and live journals. Never select a backup, infer a missing root or replace an existing host on conflict. Recovery preserves revocation and grants no deployment authority.

For new offline deployments use offline.fenced_host.start once and fenced_host.resume on every takeover. Keep the automatically named sibling custody directory outside all deployment backups. Keep the three gate slots at their enrolled paths. Only an exclusive restart with two agreeing survivors may replace a missing gate. Never select a majority over conflicting evidence. Preserve the authority version markers and never downgrade a converted gate. Both pinned authority records advance together. Always resume using the original logical path, even after a move. Allow only the supervisor to generate a destination, retire old stores or upgrade the verified single-authority layout. Never repoint an old route or reactivate retired files. The supervisor state is replaceable only when absent. Never bootstrap custody from a legacy supervisor or accept a copied database as the authority. Retire old handles even when the receipt is unchanged. Never fall back to host_recovery on a fenced deployment. Preserve conflicting files and require both ordered keeper histories to rebuild a missing vault.

Keep the Lambda Feature result separate from matrix outputs. Derive Go phases and lock fingerprints from prepare(). Exercise integration/mvp.py and both promotion modes before changing delivery. A same-run digest match grants no deployment authority.

For Go ZIP retention, read docs/custody.md and reuse offline.go_zip with a separately pinned witness. Derive candidate expectations from Git and reviewed run metadata. Keep archive controls and signing outside CI. Never renew a consumed observation or accept a rerun as a new receiver.

Only same-repository Core release PRs may upload the public Lambda ZIP. Keep the raw file scoped to its run and attempt, with seven-day Actions retention. Validate against Feature before sealing. Never rebuild on a failed transfer or upload consumer outputs.

Keep receive-lambda.yml independent of check.yml. Require both successful runs for the same internal release candidate. Preserve read-only permissions, first attempts, exact artifact ID and Feature verification. Do not use workflow_run with elevated privileges, dispatches, a latest-run lookup or a rebuild fallback.

For the foundation draft preserve the ZIP from the tested tip of the last input-changing push. For other synchronized release PRs preserve the original artifact of the last first-parent delivery input change. Check both candidate trees, ancestry, input identity and independent run IDs. Never substitute a new build for a missing prior artifact. Release and Main revisions are simulation roles only.

Keep the stacked rehearsal read-only. Require two linear commits or more per downstream draft, limited to docs/rehearsal Markdown. Check the live PR links twice and require the exact upstream receipts. No pushes to protected targets or synthetic approvals outside the simulator.

The foundation receiver resumes the draft simulations on Feature synchronization. Preserve exact first-attempt evidence, the previous origin on stable inputs, read-only jobs and draft history checks. Never execute an older draft tree. Inspect resume-stack separately from the historical downstream PR checks.

Keep protected-lambda.yml read-only and restricted to protected pushes. Never run PR code on a protected push. Check the historical candidate base separately from live tips and bind both tips to the Release receipt. Exercise isolated and simultaneous advances on resume-stack. Validate both protected histories from the historical fork, recheck both tips and simulate each stage at its own tip. Never carry an obsolete Release receipt into Main. Keep the shared queue and gate download, Release and Main on an explicit selection. Select one push from the exact ref activities before download. Recheck ownership at each stage. Never infer permission to replay from absent Actions history. Test both event orders and interruption after Main readback with no completion marker. Keep the stable delivery key separate from the per-run receipt. A PR run cannot certify activation on protected branches.
