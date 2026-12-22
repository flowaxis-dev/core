# Offline origin signing and artifact custody

The producer finalizes a completed build before transport. A separate process verifies the original bytes. This is an offline exercise with a disposable Ed25519 key. Feature has no signer or cloud credentials. Only the internal public Go Lambda fixture uses a seven-day Actions artifact. The offline reviewer in [governance](governance.md) signs a different statement after comparing runs.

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

Use aws-lambda for the Go ZIP and aws-ecs for an OCI tar. Supply the file SHA-256 for both. The Go ZIP crosses from the Feature build runner to the delivery runner before the local signing exercise. Python packaging remains local to delivery. The private rehearsal also moves bundles between local directories. GitHub Actions stores the public Go sample temporarily. No AWS service, registry write or cross-run promotion permission is involved. A protected production issuer, independently authenticated control channel, durable retention and recovery policy remain unqualified.

## Separate hosted runners

The Library checks caller pins custody.yml to the immutable major tag v1. Inside that workflow the checkout for build, issuer and receiver is b9b72e6d86b9d1e7acfaf684223102d1a444657e. The reviewed Python adapter packages only the public handler. The signed source and executor are that fixed Core revision, never the candidate. Compare the two pins against the reviewed files before accepting a caller change. Rotate the code pin first, then the workflow pin.

The issuer accepts only the reviewed ZIP digest, the Core repository ID on both PR sides, the expected caller path, PR merge ref, target branch and hosted runner context. It executes no fixture tests or PR checkout. It generates a disposable key in a private temporary directory and exports only public material. The relay has no checkout or repository permissions. The receiver takes the full envelope digest, receipt and verification key directly from the issuer job, independently of the relayed bytes. It creates the content-addressed file exclusively, verifies the signature and current run and attempt, and checks the original package digest without rebuilding.

This is a read-only inspection using bounded job outputs (16 KiB encoded per field). Anyone able to change the caller can replace its pins. Review the exact workflow and run before trusting a result. No durable object lock, independent identity provider, production key, cross-run claim or delivery permission is exercised here. Re-run all jobs together after failure. Mixed attempts fail closed. Keep private or large payloads out of job outputs.

## Retention between observations

The separate offline/retention.py controller library accepts a detached Ed25519 signature in the flowaxis-offline-retention-v1 namespace. No production signing command, private key, archive or trusted public key belongs in this repository. The offline authority checks its own fixed digest and producer observation independently of PR code. The controller pins both the public key and canonical ticket out of band. This countersigns a digest observation, without asserting that a download came from a hosted runner.

Initialize an absent local path once with initialize(path). Use retain(path, ticket, payload, signature, authority=public_key, now=epoch, witness=anchor) to verify the signed repository, run, attempt, head, workflow, executor, profile, digest and times before insertion. Supply immutable bytes. A second attempt cannot replace that run and profile. SQL triggers also reject ordinary UPDATE, DELETE and replacement operations.

Call recover(path, expected, authority=public_key, now=epoch, witness=anchor) with the original independently pinned Ticket for read-only verification and claim status. An offline controller must validate the later run separately before supplying receiver=run_id. A transaction records one claim before releasing any bytes. An ambiguous result requires inspection. Never recreate a missing ledger, replace an old snapshot, or reissue a ticket to retry a failed delivery.

The rehearsal allows claims for 24 hours and inspection for seven days from countersigning. Neither deadline extends origin authorization. Expiry denies access through the API and does not erase data. These are exercise defaults. Database ownership, clock integrity, backups and authorization of the receiving run remain outside this library. A filesystem owner can roll back the whole database or modify its schema. The separate offline witness below must stay outside the archive rollback domain. No CI workflow uses this archive to deploy.

## Witness and key lifecycle

Provision a fresh, separate SQLite file once with Witness.provision(path, public_key, activation_epoch) from offline.witness. Pin its returned identity and location outside archive backups. Reopen with Witness(path, pinned_identity). The trusted operator alone controls provisioning, rotation and revocation. Supply the witness to both retain and recover. Do not accept a witness path, identity or clock from the archive. This is an offline trust model with a second state store, without host or privilege isolation.

The witness records a digest of each canonical ticket and its signing key fingerprint. It compares the local claim with its own receiver and time before permitting readback. It commits its reservation before the archive transaction commits. A missing witness, stale copy, mixed claim or interrupted second commit blocks release. Preserve all stores and reconcile the slot manually. Never clear a reservation. Concurrent archive copies share the same reservation. A simultaneous rollback of both stores remains outside the model.

Use anchor.rotate(current_public, replacement_public, activation_epoch) at the actual cutover with a strictly increasing trusted epoch. Registration switches immediately. Tickets signed by the successor before activation are refused. A retired key can verify and release only tickets already witnessed, subject to their original deadlines. Use anchor.revoke(public_key) for compromise. Revocation immediately blocks subsequent verification and claims, including previously registered tickets. No fallback or key reuse is allowed. A replacement after revocation still names the latest public key as a concurrency check. Neither operation requires access to an old private key.

New archives use the observations table so pre-witness controllers cannot read them. Closed, externally pinned legacy archives support metadata-only inspect_legacy. Do not enroll old receipts again. An independent security boundary, durable remote witness and protected administrator identity remain unqualified.

## Isolated offline worker

The direct Witness API above is the single-host reference. For the isolated exercise the supervisor provisions a fresh witness, calls offline.guard.bootstrap once with a new checkpoint path and keeps that checkpoint outside both backup sets. No automatic enrollment is allowed. The supervisor pins the worker code, witness ID and clock public key independently. Start python -B -m offline.guard with the witness path, expected ID, checkpoint path and clock public key file. Keep both databases out of the client. Mount only the worker code and public key read-only plus the two separate writable state directories. Do not mount the archive, private keys or Docker socket. Use a non-root worker with no network or capabilities.

The worker emits a one-time challenge on its private pipe. The supervisor obtains a detached Ed25519 signature over the ASCII challenge, a slash and the decimal UTC epoch using flowaxis-offline-clock-v1. Send one JSON line with integer epoch and base64 signature. Wait for ready before handing the authenticated pipe to offline.channel.Channel(reader, writer). Use this channel as the witness for retain and recover. Only one client request may be outstanding. Treat a timeout, unexpected reply or disconnect as an uncertain operation and reconcile before retry. Never fall back to direct file access.

Clock policy for the exercise allows 30 seconds for the handshake, a five-minute session and five seconds of wall-clock drift. The worker advances the signed epoch with monotonic elapsed time and checks the local wall clock independently. It persists a time floor across sessions, including expired claim attempts. Caller time cannot extend ticket validity. A fresh grant requires a new challenge. The test supervisor simulates the time authority on the same host. It does not establish independently traceable UTC.

The checkpoint stores the canonical witness state digest and latest accepted epoch. Every request verifies the checkpoint before proceeding. Its advancement commits before the witness, which commits before local release. Restoring the archive and witness together leaves a mismatch. Preserve all three stores on interruption. Never reinitialize the checkpoint to resolve a mismatch. Use Guard for supervised rotation and revocation when this profile is active. The client pipe exposes no administrative commands.

The model assumes supervisor integrity and independent checkpoint persistence. Rolling back all three stores, replacing the supervisor, or controlling the host and time signer remains out of scope. No managed storage or clock service is configured.

## Separately held checkpoint and external UTC input

Use the delegated worker profile with a dash in place of the checkpoint path. Mount only the witness state and read-only worker code with the pinned public time key. The archive, journal and private keys stay outside that container. The supervisor authenticates the pipes and mediates checkpoint requests. Never forward worker control frames to the archive client or accept client-supplied acknowledgements.

At fresh enrollment a trusted operator supplies the initial witness fingerprint to Journal.provision. Preserve the resulting receipt outside all three stores. Reopen Journal with the independently retained receipt. Never select the expected receipt from the journal under review. A single owner verifies the full ordered history against its pin and compares the expected previous state before appending a transition. Returning to an earlier digest, stale time, broken history and stale writers are refused. SQL mutation guards also deny ordinary update, delete and replacement. This linear scan is for bounded offline exercises.

For each checkpoint frame forward the identity, previous digest, next digest and epoch to Journal.advance. Persist the returned tip independently before returning committed on the dedicated pipe. If any step fails, stop release and preserve the evidence. An ambiguous commit requires reconciliation of the supervisor receipt, journal and witness. Do not derive a new pin from the restored files. The prototype assumes trusted worker code and supervisor routing. A compromised worker could propose a fabricated new state.

The separate signer uses Sample with a trusted out-of-band UTC epoch at intake. It advances only by monotonic elapsed time. No archive or witness request can set the epoch. Bind each grant to the pinned identity and fresh challenge. The journal checks the session against its own sample and stops after five minutes even if a worker grant is newer. The local wall clock remains a drift check. No fallback to local time or the direct checkpoint is allowed.

The rehearsal uses an external session clock input and disposable signer. The sample is trusted at intake without a third-party signed timestamp. Independent administration, persistent receipt escrow, authenticated time distribution and operator recovery remain deployment gates.

## Terminal escrow and RFC 3161 evidence

This optional offline profile closes one witness identity permanently. Supply a dedicated operator-pinned test TSA root and three separate Ed25519 custodian public keys from a trusted policy. Never establish trust from the copies themselves. Use a new identity and policy for each closure. Keep the signing material, timestamp service, receipts and policy outside the public repository. The local tests require OpenSSL 3 with ts support and OpenSSH.

TimeRequest creates a fresh SHA-256 query over the time domain and witness identity. Transport the query to the approved timestamp authority separately. Its accept method verifies the imprint, nonce, certificate chain, fixture policy and UTC generation time. Supply a separate, fresh Sample as reference. The five-second response and drift limits apply, and certification cannot extend the original reference lifetime. Use the returned sample for challenge grants. Never convert a historical response into a fresh sample. The disposable fixture CA and policy 1.3.6.1.4.1.32473.1 certify only a test issuer. Its clock comes from the host. Real UTC traceability, protected roots and revocation evidence remain unqualified.

Each custodian checks the independently expected final chain length, receipt, state, identity and time floor before deposit. Timestamp Final.message() once and share that same response. Each independent store reserves the identity exclusively before signing the record and response hash. A partial write requires reconciliation. Never sign a replacement closure for that identity. Preserve the latest policy independently of all copies.

Use read_copy and recover_final with at least two distinct enrolled custodians. All supplied copies must agree and verify. Fail closed on conflicts. Verify the final timestamp against the dedicated root and reject timestamps before the final checkpoint. Recovery returns only closed metadata. It never authorizes a release, reopens the journal or changes old deadlines. OpenSSL verifies certificate validity at inspection time. Expired test chains must fail closed. Use the separate historical profile below for evidence preserved during validity.

## Historical verification of CI/CD evidence

Keep verify_stamp and recover_final on current certificate time. They continue to reject expired chains. Historical inspection never issues clock grants, authorizes a deployment or releases payloads. No system clock changes are necessary.

While the TSA chain is current, capture the original trust policy bytes, time query, time response and agreeing signed terminal copies with offline.archive.pack. Pin the original policy independently. Three separate archival reviewers use attest to check the current chain and record a verification instant under a distinct SSH signature namespace. Each signs the identity, exact evidence digest, policy digest and observation time. Expired evidence without prior verification cannot be enrolled through this process.

Store the exact bundle and signed observations in separate locations. Pin the review policy digest and identity outside the archives. The policy binds three reviewer public keys, the original policy digest, the evidence digest and denied key fingerprints. load_trust checks the independent digest before parsing keys. Protect the current digest separately when updating the denylist. A restored policy plus a restored external pin is outside this model.

For a closed record only, inspect_history checks at least two distinct reviewer signatures and enforces role separation from the original custodians. It rechecks the original signed receipt, the timestamp imprint, challenge, policy and certificate chain at every authenticated observation instant using OpenSSL verification time. The caller cannot supply an arbitrary verification date. Keep every discrepancy for review. Missing or inconsistent evidence stops inspection.

The returned History describes past verification only. This rehearsal has no archived issuer CRL or OCSP proof. The local key denylist does not establish past X.509 revocation status. Reviewer clocks and key enrollment remain trusted inputs. Preserve original bytes, signatures and external pins. Independent timestamping of the archive, revocation collection and renewal before algorithm retirement remain separate work.

## Preserving software timestamp revocation evidence

New archives require one issuer-signed DER certificate revocation list (CRL) for the dedicated test TSA. The archive captures the exact bytes with the original policy and software delivery evidence. Pass crl= and ocsp=(query, response) to pack. OpenSSL parses the DER input, checks its round trip and converts only the list to PEM. The check uses the pinned root and -crl_check for the timestamp signer on both timestamp responses, at collection and each authenticated historical observation. A missing, foreign, invalid, stale or revoking list blocks new archival verification.

History.revocation_evidence reports the SHA-256 of the checked list. Its scope is the test TSA leaf at the signed observation time. It cannot establish current status. Preserve later lists separately. Never replace a signed snapshot. Existing four-field archives are inspection-only and continue to report unavailable. No retrospective CRL is inferred for them. The fixture does not cover indirect lists, delta lists or multi-level issuing chains.

## Independent review policy owner

The detached policy profile in offline.trust binds the original externally pinned policy to a separate Ed25519 operator key and a versioned chain. Keep the owner key, approved initial hash and latest head outside evidence storage. Authenticate the owner separately from the signed files. The owner reviews exact bytes before endorsing each version. The owner key cannot serve as a custodian or reviewer. Supply the ordered versions to verify_policy and pass its result to inspect_history.

Updates may only add revoked key fingerprints. They cannot rebind evidence, change the identity, replace keys or remove previous denials. Keep earlier signed versions for replay. Reject missing or outdated versions and any mismatch against the independent head. If the owner or head is unavailable, stop and reconcile with the operator. Do not select an older chain or enroll a replacement key from archived data. A separate host administrator and durable key service are outside this exercise.

## Offline OCSP profile

Capture the original SHA-256 OCSP request and issuer-signed response in DER. Both timestamps must embed the same single test TSA certificate. OpenSSL verifies the response against the pinned issuer. The request and reply must agree on the nonce and identify that certificate. Require one good status with thisUpdate <= producedAt <= observation < nextUpdate and a validity window of at most 24 hours. There is no network fallback. History.ocsp_sha256 identifies the response or reports unavailable for older records. Neither archived status source certifies present validity.

## Planned owner transfer

After an initial signed policy, prepare transfer_statement with the identity, next version, previous head and both public keys. Each operator signs the identical bytes under TRANSFER. Insert Transfer(successor, release, acceptance) into the history and independently record the statement SHA-256 as the new head. Replay from the original owner and initial pin. Only the successor can authorize the next update. All prior denials remain in effect and former owners cannot return. Use a fresh key outside the custody and review roles. For missing or compromised owner keys, freeze changes and use the separate emergency procedure below.

## Delegated OCSP

For a response signed by a dedicated delegate, supply responder= with the DER leaf certificate to pack. This eighth field is covered by the evidence pin and review signatures. The verifier selects only this certificate and ignores embedded signer candidates. OpenSSL checks the signature and OCSP signing authority under the pinned direct issuer. The same issuer CRL must also validate the delegate at each observation. A missing field selects the original issuer-only path. No network or intermediate CA discovery is enabled. See [RFC 6960 section 4.2.2.2](https://www.rfc-editor.org/rfc/rfc6960#section-4.2.2.2).

## Emergency owner recovery

Before an incident, independently pin an ordered pair of distinct Ed25519 guardians, separate from owners, reviewers and custodians. Supply that pair as guardians to verify_policy during replay. Without both trusted keys recovery is disabled. Freeze updates and reconcile the last approved head independently. Preserve conflicting histories for investigation. Never trust a head or guardian roster supplied by the affected operator alone.

Each guardian and the fresh successor separately signs recovery_statement under RECOVERY. It binds the reason (lost or compromised), identity, next version, previous head, departing owner, successor and ordered guardian fingerprints. Append Recovery(successor, reason, approvals, acceptance) with approvals in roster order. Independently pin the new statement digest after verification. Replay from the original policy. Earlier denials survive and only the successor can sign the next policy. The retired owner cannot authorize emergency recovery.

If either guardian is unavailable or revoked, stop. This exercise does not protect external pins, resolve prior disputed approvals or establish administrative separation on a single host.

## Detached software archive timestamps

Use offline.renewal.review with the original archive, accepted signed observations and the verified trust returned by verify_policy. Supply the same external policy_head used to verify that policy. The commitment binds the evidence bytes, identity, policy and accepted review signatures. Earlier records without complete issuer status remain inspection-only.

1. Choose an independently authenticated archive root. The archive issuer and signer must use different keys from the original software timestamp issuer and signer. Keep the root pins and latest head outside archive storage.
2. Call request(root). Collect a direct issuer CRL and OCSP exchange covering issuance and the RFC 3161 response to the exact query. Supply Seal with the signed epoch, query, token, CRL, OCSP request and reply. Call append within the local clock tolerance. Save all bytes alongside the original archive and independently record the resulting head.
3. Before the previous certificate, CRL or OCSP status expires, repeat with a fresh request. Each successor binds the previous head, sequence and selected root. The previous status must still verify at the successor timestamp. Preserve old records and root pins in order. Stop on a gap.
4. For historical inspection start from review again and call replay with every seal, the ordered trusted roots and the independently pinned expected_head. A historical read does not refresh validity. Never use the final digest from the unverified bundle as the expected head.

The original format defaults to SHA-256. New archive timestamps can migrate as described below. The local test does not certify production clocks.

## Migrating an archive to SHA-384

Start with review and replay every earlier seal using the previously authenticated roots and head. Preserve original bytes. During replay the verifier also computes SHA-384 over the software evidence, review signatures and each prior root, timestamp exchange, CRL and OCSP exchange. A legacy head alone is insufficient.

Before the current status expires, call request(root, "sha384") and use Seal with algorithm="sha384". The timestamp imprint covers the prior head, recomputed SHA-384 commitment, algorithm, next version and root digest. The new head uses SHA-384. Set the same algorithm explicitly for all later renewals. Older six-field seals retain their implicit SHA-256 profile and exact historical heads. Software identifiers, policy pins, original signatures and OCSP identifiers retain their existing formats.

## Separate reference operator

Use offline.references.statement for each verified archive version. The first previous receipt is empty. Thereafter use receipt(previous_statement). Have an independent operator compare the identity, approved policy head, prior receipt, version, algorithm, root digest and archive commitments with its own records before signing the exact message under offline.references.DOMAIN. Store the statement and signature outside the archive. Preserve the Ed25519 operator key and latest receipt digest through separately trusted channels. Never take either from the bundle being checked.

Call inspect_references with the verified review policy, ordered roots and seals, ordered (message, signature) records, trusted operator public key and expected_receipt. The verifier authenticates the root digest before using that root and reconstructs every statement. Missing, reordered or stale records block inspection. Stop if the operator or latest receipt cannot be authenticated. A coordinated restore of all independent pins and data is outside this model. The offline rehearsal separates processes and directories under one host administrator.

## Witnessed reference custody

Enroll an initial reference operator, two ordered emergency guardians and an independent witness. Pin all four public keys and the review policy separately from the archive. Keep these roles distinct from review, policy and software custody keys. Use a fresh enrollment for a new rehearsal. Existing single-operator records retain their original verification path.

The first version uses the enrolled operator. For a change effective at a later version, construct handover with the identity, policy head, incoming version, previous witness tip, outgoing and incoming keys, reason and ordered guardians. Sign the exact message under HANDOVER.

- For planned rotation, require release by the active operator and acceptance by the successor. Supply Transfer.
- For lost or compromised keys, freeze updates and reconcile the last independently approved checkpoint. Require both guardians in order and successor acceptance. Supply Recovery. Stop if either guardian is unavailable or revoked.
- Without a change, pass None. Never re-enroll a former operator. The successor signs the reference starting at the change version.

The independent witness checks the previous tip and sequence, then signs checkpoint under CUSTODY for every version. The checkpoint includes the active operator, guardian roster, reference digest and any mandate digest. Preserve the change and witness signature as an ordered pair per version. Supply Custody(witness, guardians, checkpoints) to inspect_references and use receipt(latest_checkpoint) for expected_receipt. Authenticate this tip outside the archive. Do not retry with a legacy statement digest after failure.

The witness protects continuity only while its key and latest tip remain independently controlled. Historical signatures do not resolve disputed actions before compromise. The offline fixture uses disposable keys and no external service.

## Recovering the witness or changing a reference guardian

Freeze issuance and reconcile the prior witness tip with the independently retained copy. Preserve every conflicting record. A missing signing key can be replaced only when the signed history is intact. This procedure cannot reconstruct missing checkpoints. The initial version must use the enrolled roster.

For the next reference call succession with the prior roster, previous witness tip, new version, exact operator statement, role, fresh successor public key and reason. Roles are witness, guardian-1 and guardian-2. Each participant separately signs those bytes under SUCCESSION. Collect approvals in the following order.

| Change | Required approvals before acceptance |
|---|---|
| Planned | Operator, current witness, guardian 1, guardian 2 |
| Witness lost or compromised | Operator, guardian 1, guardian 2 |
| Guardian 1 lost or compromised | Operator, witness, guardian 2 |
| Guardian 2 lost or compromised | Operator, witness, guardian 1 |

Append the successor acceptance separately to Succession. Use the resulting roster and mandate to generate the checkpoint. The incoming witness signs its first checkpoint on that same version. Preserve the externally authenticated new tip after replay. Subsequent operator recovery requires the updated guardian pair. The original enrollment remains the starting point for all replays.

Change one role per version. Stop on simultaneous loss of two roles, a missing required signature or a disputed prior tip. Do not reuse retired keys or substitute the separate review-policy guardians. This local profile does not establish administrative independence or adjudicate past approvals after compromise.

## Reconciling simultaneous losses

Before an incident, enroll two ordered Ed25519 deposit keepers through separate trusted channels. Neither may hold a software custody, review, operator, witness or guardian role, including retired keys in the replayed chain. Each keeper independently runs offline.reconciliation.deposit against the same authenticated inputs used by inspect_references. Retain the exact returned bytes and a detached signature under offline.reconciliation.DOMAIN in each keeper's own store. Record the agreed SHA-384 digest separately. Renew the deposits after each accepted checkpoint. Never derive the expected digest or keeper identities from a supplied copy.

If at least two of operator, witness, guardian-1 and guardian-2 are unavailable, freeze issuance. Preserve the original archive, signatures, root certificates, records, checkpoints and both deposits. Call reconcile with the unavailable role names, trusted keeper keys, ordered (body, signature) copies, expected_deposit and the original replay inputs. The verifier reconstructs the active roster and compares both deposits with the verified history and independent digest. A successful FrozenHistory identifies the confirmed version and affected public key fingerprints. The list of losses is an incident declaration by the caller.

If any input is missing or disputed, retain the conflicting copies and stop. Do not select the largest version or fall back to a single deposit. Even matching deposits do not authorize changes. An independent decision on re-enrollment is required outside this profile. The deposits protect references only and cannot restore missing artifacts, signing keys or checkpoints. The offline simulation uses separate processes on one host and cannot detect coordinated replacement of all external trust inputs.

## Re-enrollment and resumption drill

Use offline.resumption only in an isolated simulation. The source stays frozen. Nothing from this module is accepted by a production workflow. The incident input is the complete set of arguments to reconcile, including both signed keeper deposits and independently supplied pins. A FrozenHistory report alone is insufficient.

1. Provision a new supervisor ledger once with two distinct, externally approved decision keys and separate supervisor and custody paths. Keep its location and identity outside the evidence archive. Use a fresh target identity and six distinct keys in ROSTER order. Exclude all earlier participants, revoked keys, decision keys and keys from the original review and custody history.
2. Reconcile the incident and review the exact proposal. Both decision makers sign it under ENROLL. The six new participants sign under ACCEPT. Store signatures separately for readback. Call enroll to persist the identity pair and a random challenge. An enrollment alone cannot resume the drill.
3. Review the returned challenge separately. Both decision makers sign under RESUME and the incoming operator and witness sign under PROBE. Call simulate with the original reconciliation inputs. The result is a synthetic check only. Record its SHA-384 digest outside the ledger.
4. Call inspect with the full signed transcript and expected result digest to verify the completed drill in read-only mode. Stop on changed inputs, missing evidence, a lost ledger or a disputed decision.

Legacy single-file and two-file ledgers are restricted to read-only inspection with their original receipt digest. New drills use the supervisor below. The test uses disposable signing processes on one host. It neither grants permissions nor qualifies an operational recovery, separate administration or a production deployment.

## Supervisor checkpoints and fault recovery

Call provision(path, approvers, anchor=supervisor_path, custody=keeper_path) once. Retain the returned Ledger identity and all trusted locations outside the primary backup. Pass that handle to proposal via ledger= and as the first argument to enroll, simulate, recover and inspect. Pin the identity independently. Signed proposals and challenges include it. Never provision a replacement to bypass a mismatch.

The supervisor compares the ledger schema, scope, decision pins, enrollment rows and probe receipts with the latest SHA-384 state digest before each transition. The ledger, supervisor and custody journal update in a single [SQLite transaction across attached databases](https://sqlite.org/lang_attach.html). Use local on-disk files with rollback journals in DELETE mode and full synchronization. The implementation rejects WAL. Keep all three files and any SQLite journals available to the supervisor during recovery.

- Before a confirmed enrollment, retry enrollment only after reconciling the absence of a committed entry against the supervisor. Preserve the signed proposal and acceptances before submitting.
- After a lost response, call recover with the complete incident, entry approvals and acceptances. If pending, it returns the original RESUME challenge. Collect or reuse the separate approvals and proofs only for those exact bytes. Retain them before simulation.
- After a possible completion, include the release signatures and proofs. A committed PROBE result is verified and returned without another consumption. If the challenge remains pending, the previous transition did not commit. Recover permits SQLite journal cleanup. Inspect opens all databases read-only and requires the external result digest.
- Freeze on a missing file, unexpected identity, mismatched state or invalid signatures. Preserve all stores and investigate. Never select the newer file by timestamp.

## Separate custody for coordinated restoration

Keep the custody file in a different directory and backup set from both other databases. The keeper stores only sequence numbers and SHA-384 receipts. Each link binds the drill identity, sequence number, preceding receipt and corresponding supervisor state. Every operation compares the full ordered chain before returning evidence or writing a transition. An old matching ledger and supervisor therefore conflict with the current custody file.

After a confirmed commit, a separate reader can export custody_tip(keeper_path) and retain it outside all three stores. For exact-state verification set Ledger.expected_tip to that independently retained value before reopening. The check runs inside the same transaction as the operation. A successful write advances the tip. A stale pin also blocks a legitimate update after a lost acknowledgement. Freeze and reconcile such a mismatch independently. Never refresh the expected value from files under review.

The writer can access all three files. Directory separation alone cannot enforce administrative isolation. Without an independent current pin, restoring all three files together falls outside the model. Restoring the pin too or compromising the host remains out of scope. The drill does not change the frozen incident or authorize deployment.

## Durable handoff to an offline custodian

For a new independent drill, run offline.transfer.provision once in a separate custodian process. Retain its returned identity separately before creating local files. Route a trusted private channel to that custodian alone. Construct Transfer(identity, exchange) with the channel callback and pass transfer= to resumption.provision. Keep this binding when reopening Ledger. The local schema binds the profile. Existing drills retain their original profile.

Only the custodian opens its database. Forward requests to offline.transfer.exchange(path, action, identity, seq, previous, tip, nonce=None). Echo the supplied fields as a tuple after commit except for the nonce lookup described below. The first previous value is None. The custodian needs no incident data, artifacts, secrets, ledger or supervisor mounts. It serializes writers, retains ordered preparation and confirmation events and permits a read-only check of the latest confirmed receipt.

1. Check the current confirmed receipt before writing. Reserve the exact successor while the local transaction is open. No other successor can advance from that position.
2. Commit locally, then confirm the reservation. Return the challenge or result only on a matching acknowledgement. Inspection checks the confirmed tip without updating it.
3. After a lost initial acknowledgement, reconstruct Ledger with the same paths, identity and transfer. Call recover_provision with the original approvers. For later acknowledgements use recover with the original incident and signed evidence. Recovery confirms only a matching reservation or replays its acknowledgement. It cannot create a reservation. An explicit expected_tip remains an exact-state constraint.
4. If the custodian reserved a receipt but local commit failed, preserve all files. Use the explicit reconciliation procedure below. Never clear the reservation or switch profiles.

This is a synchronous offline protocol. The caller must authenticate and bound the channel. The echoed tuple detects a wrong response but does not authenticate a peer. The model assumes a separately retained custodian database, a trusted supervisor and one active owner. Coordinated rollback of the custodian and local stores, host compromise and hardware power loss remain unqualified.

## Reconcile an outstanding reservation

Keep the original trusted Transfer binding, files and signed evidence. Determine whether the local operation committed using the recovery procedure above. If its acknowledgement was lost after commit, use recover or recover_provision. A timeout alone never authorizes a new reservation.

For a missing local commit, use only the corresponding operation below. Each runs inside the original local transaction and compares the reconstructed receipt with the single pending custodian entry using the read-only reserved request. Identity, sequence, predecessor and successor must match. The local commit precedes confirm. A failed comparison rolls back locally. Once confirmed, even an exact copy of the local predecessor cannot reuse this path.

| Missing commit | Operation | Required evidence |
| --- | --- | --- |
| Initial schema | reconcile_provision(ledger, approvers) | Original three empty files, preassigned identity and original decision keys in order |
| Enrollment | enroll(..., reserved=True) | Signed incident, proposal approvals and roster acceptances, plus the original nonce held by the custodian |
| Simulated probe | simulate(..., reserved=True) | Same incident and roster, original persisted challenge, release signatures and probe proofs |

Enrollment prepare adds one field, the random challenge nonce. Persist it in the same transaction as the reservation. Upgrade the private channel to forward that sixth field before enrolling. For recovery, the nonce request uses the next sequence, current local tip as predecessor and None as successor. Only a pending entry can return the nonce string. The nonce alone never authorizes a commit. Route nonce, reserved and check to read-only mounts. Keep the original nonce private. No signing keys or incident payloads cross this channel.

Missing evidence, including older reservations without a retained nonce, stays blocked. A read-only reservation match cannot create, replace or clear a receipt. Treat an interrupted reconciliation like the original interruption. Preserve the custodian journal independently of the local backup.

## Custodian recovery

A trusted operator captures transfer.snapshot(path, identity) inside the custodian boundary. Protect the bytes like the private database. Retain the SHA-384 hex digest independently of both the backup and the active database. The canonical versioned record includes identity, every ordered event and all retained enrollment nonces. Pending and confirmed versions of the same receipt have different digests. The first checkpoint must come from trusted provisioning.

Quiesce the single writer and fence the previous owner before switching. Use transfer.restore(fresh_path, identity, data, expected=latest_pin) with the original pinned identity. The restore validates the digest, format, event pairs, ordering and nonce positions, builds the schema from local code and checks the readback. It never executes backup SQL or overwrites a path. Preserve failed targets for investigation. If the exact version is unavailable, stop. Do not substitute the newest available file or derive the expected digest from it.

After recovery, a pending reservation stays pending. Use the existing confirmation or outstanding-reservation procedure according to local commit status. A restored confirmation cannot become a new reservation. Keep the old database offline.

## Authenticated private pipe profile

Provision a dedicated random 32-byte shared secret for one supervisor and one custodian identity outside the data channel. Use separate protected copies. The custodian runs custody_channel.serve(reader, writer, key, path, identity) once per private connection. Bind Transfer.exchange to a supervisor callback that opens a fresh connection and invokes custody_channel.call(reader, writer, key, expected, *request). Use bounded text pipes with transport deadlines. The call returns the verified reply and next checkpoint. Retain that checkpoint durably before handing the reply to the drill. Preserve the exact outstanding request privately until acknowledgement, including the enrollment nonce if present.

The custodian authenticates its greeting before the client sends the operation. HMAC-SHA-384 covers distinct message roles, the identity and both fresh challenges. The request covers the expected checkpoint and operation. The response binds the request tag, reply and resulting checkpoint. The server checks the expected state in the same transaction as the operation. Bootstrap and recovery remain outside the channel. A private transport is required because the messages are readable. Both endpoints hold the shared secret and must be trusted. Never reuse signing keys, print frames or silently fall back to the direct exchange API.

After a lost response, open a new pipe and resend only the original operation with its retained checkpoint. If the last append already happened, the custodian verifies the exact predecessor digest and re-acknowledges the same operation without another append. A different request, a larger gap or a rolled-back custodian blocks progress. Keep the checkpoint outside the rollback domain. This profile does not cover a compromised host, simultaneous restoration of the checkpoint and stores, or independent administration.

## Managed channel rotation and independent retention

For new managed drills, a trusted operator calls offline.channel_registry.Registry.provision(path, identity, key, checkpoint) once. Supply the original custodian identity, a dedicated random 32-byte key and the trusted initial snapshot digest. Keep the registry in a separate directory and backup set. The journal contains key fingerprints and checkpoints. Never store channel keys there. Pin registry.receipt outside both the journal and custodian backups. Reopen Registry(path, identity, retained_receipt) only with that independently held value.

Give the supervisor exclusive write access and expose the operator history read-only to the custodian. Both processes must see the same current history and honor SQLite locking. Use rollback journals on local storage. Bind Transfer.exchange to registry.call(reader, writer, key, *request) using a fresh private pipe and a transport deadline. The custodian uses registry.serve(reader, writer, key, database_path). Both ends bind the authenticated conversation to the same identity and registry receipt. Never expose the older direct pipe as a fallback.

The supervisor serializes calls and key changes. A changed authenticated checkpoint is appended before the call returns. Read-only operations leave the receipt unchanged. Retain the new registry.receipt durably before releasing the result. Preserve the exact outstanding request across faults. After losing a channel reply, retry that request with the active key. If the registry committed but external receipt retention is uncertain, freeze and use the mirrored procedure below only if that profile was enrolled. Never adopt a receipt from the file under review. Use registry.checkpoint() as the expected digest for custodian restoration.

| Operator action | Required state | Effect |
| --- | --- | --- |
| rotate(current, successor) | Active key and fresh successor | Retire the old key and retain the pending or confirmed checkpoint |
| revoke() | Active registry with independently pinned receipt | Suspend calls and checkpoint release even if the key was lost |
| recover(successor) | Revoked state and a previously unused key | Resume with the same custodian identity and checkpoint |

Fence all previous workers and distribute fresh keys to both endpoints outside the pipe. These are trusted local operator methods. Filesystem access to the registry writer is privileged. A shared key alone does not grant access to the writer. Revocation cannot undo actions taken before compromise was detected. The journal checks the complete bounded history against its retained receipt. Rolling back every copy including that receipt or controlling the host remains outside the model.

## Recover a lost operator receipt

For new mirrored drills pass mirrors=(east_path, west_path) to Registry.provision. Use three different directories and separate backup sets on storage supporting SQLite rollback journals and locking. Pin the identity, ordered paths and initial receipt independently. Supply the same ordered pair to Registry on both ends. Only the operator writes. The custodian receives the three files read-only. Earlier single-file enrollments cannot be retrofitted by copying their contents.

Each file records its identity and fixed role. The operator verifies full agreement before each operation. Changes append to all three histories in the same attached-database transaction with full synchronization. An unavailable or divergent copy freezes the channel. Never choose a majority, a newer timestamp or a different profile.

Fence other workers and preserve the files and journals. Choose the recovery operation according to the evidence still available.

| Surviving evidence | Procedure |
| --- | --- |
| Last receipt missing after one committed event | Use Registry.recover_receipt(path, identity, previous, mirrors=pair) with the independently retained immediate predecessor. Require all three complete histories to agree, verify the prefix and validate the single successor. Save the returned receipt independently before resuming. This read-only operation preserves revocation. |
| Primary lost or corrupt, current receipt retained | Use Registry.restore(fresh_path, identity, receipt, mirrors=pair). Both mirrors must agree and match the latest trusted receipt. The operator rebuilds only the primary, verifies it against both mirrors and leaves the previous file fenced. |
| One fenced mirror, current receipt retained | Replace the named role using the primary and other mirror as described below. |
| Primary and last receipt lost together | Use the joint recovery procedure below only with two agreeing mirrors, the previous receipt and a separately retained intent. |
| Missing initial receipt, multiple uncertain events or insufficient evidence | Preserve evidence and stop for independent review. No automatic repair or re-enrollment. |

The mirrored profile detects a coordinated restore of the custodian, operator, receipt and one mirror while the other mirror remains current. A current external receipt also rejects a matching older set. Complete rollback of all files and all independent references cannot be distinguished from a historical state by these files alone. The offline model assumes a trusted writer and operator-controlled paths. It does not provide administrative independence or protection against a hostile host.

## Replace one fenced mirror

1. Stop the old workers, preserve the old files and journals, and identify the lost or corrupt role from trusted inventory. Do not infer a failed role from disagreement. Retain the current operator receipt outside the backup set.
2. Call registry.replace_mirror(slot, fresh_path) with east or west. The old path for that role is excluded from the source set. The primary and surviving mirror must agree in full and match the current receipt. Keep the target in a separate directory from both survivors.
3. The operator creates an empty schema, then rechecks both survivors under the activation write lock. Copying history and appending the activation event share one transaction. A concurrent change blocks activation. Successful activation appends replace-east or replace-west to all three histories. The new receipt fences the old file set. The custodian checkpoint, active key and suspended state are unchanged.
4. Persist the returned registry receipt and ordered paths independently before switching both channel endpoints. A failed attempt can leave a staged file. Preserve it and investigate before attempting a fresh target. Never activate a staged file merely because it exists.

## Simultaneous loss of primary and latest operator receipt

Before the protected transition set registry.retain_intent to a trusted callback. It receives a SHA-384 digest binding the identity, prior receipt and exact proposed row. Save it durably outside the registry and mirror backups before returning. Raise on retention failure to abort the registry transaction. Keep the original channel request for any custodian acknowledgement already in flight. The callback runs with the registry locked and must not re-enter it. Bind it again after reopening or restoring a registry.

If the primary and its latest receipt are unavailable, fence the previous owner and call Registry.restore_after_loss(fresh_path, identity, previous, mirrors=pair, intent=retained_digest). Both role-bound mirrors must match, contain exactly one valid successor to the trusted predecessor and agree with the independent intent. The intent alone never authorizes a write. A retained intent without a committed successor, a missing mirror, a gap or an unknown intent blocks restoration. The Core rebuilds the primary from the verified history and checks it against both mirrors. Retain the recovered receipt separately before resuming.

The intent is an unsigned digest. Its provenance depends on independent retention. If the intent and all surviving references can be replaced together, this procedure cannot establish freshness.

## Signed intent custody for new mirrored registries

Pin two distinct ordered Ed25519 public keys and the operator identity independently of all backups. Use offline.intent_custody.Escrow(keys, submit). Each keeper provisions its own empty journal with provision(path, identity, escrow.enrollment). Route submit(index, data) over a trusted private interface to the corresponding keeper. Only that keeper calls deposit(path, private_key, data). Give the operator the signature and read-only evidence exports. Keep key material out of the registry and the custodian. The interface assumes an authorized writer. It does not authenticate a remote caller.

Pass escrow=escrow to Registry.provision with both mirrors and bind it again on reopen and recovery. The first event commits the ordered key identifiers. Every append requires two verified deposits covering the identity, predecessor, exact transition, intent digest and proposed receipt. A keeper accepts an exact retry of its latest deposit. A competing successor fails. Retain the actual receipt separately after each successful commit, before enabling traffic. Legacy unsigned enrollments cannot be upgraded by attaching a callback.

For a lost acknowledgement supply the ordered pair of (data, signature) records as proofs to recover_receipt. For joint primary and receipt loss supply it as intent to restore_after_loss. Both procedures still require the immediate predecessor and the surviving committed histories described above.

### Losing multiple registry files

1. Fence the entire old set and its workers, including any surviving slot. Preserve files for inspection. Obtain the latest trusted committed receipt outside the journals and registry.
2. Obtain two complete, ordered exports via read(path) from the keepers. Call Registry.rebuild_set(fresh, identity, receipt, mirrors=(fresh_east, fresh_west), escrow=escrow, journals=(first, second)). Each file needs its own directory. The verifier checks every transition and both signatures against the pinned keys. Missing, divergent or extra records block recovery.
3. The operator deposits a rebuild-set intent and copies history plus activation in one SQLite transaction. Retain the new receipt, rebind both endpoints and keep retired paths fenced. Revocation, used keys and the last custodian checkpoint survive. Recovery of the custodian itself is separate.

An intent can survive a failed local commit. Never promote a proposed receipt from a journal to a trusted commit. If the original operation can be retried safely, retry exactly that operation and preserve failed targets. Stop on ambiguous commit status, lost trust pins, missing evidence or an unavailable keeper. Coordinated rollback of all trust inputs, process isolation and physical fencing require independent operational controls.

## Keeper loss and standby activation

For escrow-v2 use Escrow(keys, submit, reserves=(first, second)). Pin all four distinct public keys in order outside registry and journal backups. Keep the standby signers offline until needed. The enrollment binds one standby per slot. Never retrofit reserves onto an existing enrollment.

For a lost journal, fence its writer and obtain both complete signed exports at the independently retained current receipt. The missing side needs a previously protected export. Call escrow.restore_keeper(fresh_path, slot, identity, receipt, journals) in the keeper domain. It imports the exact signatures into a new file. Compare the export after import. With the original protected key still available, resume the same slot. Stop if the evidence is missing, ahead or stale.

For a lost key, restore the journal as above and route submit for that slot to its pinned standby. Keep the original policy inputs for historical verification. Call owner.activate_keeper(slot, journals) with slot 0 or 1. The survivor and incoming standby must sign the activation itself. The retired key can verify earlier events only. Preserve both exports and the new receipt before rebinding endpoints. Activate one slot at a time. Stop on simultaneous loss or a spent standby. This procedure assumes authorized routing and fencing of the outgoing worker.

## Resume an interrupted local deposit

Before starting a recoverable change set owner.retain_intent to a trusted durable callback outside both keeper stores. It receives the exact intent digest before either submission. Preserve the original private channel key material separately. A digest cannot reconstruct a lost key.

After a restart, reopen the operator and both mirrors under the independently retained committed receipt. If all three still match that prefix, fetch both current exports and call owner.reconcile_deposits(journals, retained_digest). At least one export must include exactly one extra signed event. Every extra event must match the saved intent. The operator retries that same transition with both keepers and commits only after both signatures verify. Use an idempotent callback or leave it unset for this retry. Retain the new receipt before resuming.

This covers rotation, revocation, key recovery and standby activation. If the operator already committed, use receipt recovery. For prepare or confirm repeat the authenticated custodian exchange with the original request. For file replacement or reconstruction follow the original fenced recovery procedure. Stop on missing intent, gaps, divergent deposits or unknown commit status.

## Renewing standbys and recovering both keepers (escrow-v3)

Enroll with Escrow(keys, submit, reserves=(first, second), authority=public). Pin all five distinct Ed25519 public keys and the operator identity in independent custody. Keep the original configuration for verification across restarts. Reconstruct current roles from the two signed journals and the independently retained latest committed receipt. Keep current exports available outside the keeper failure domains. Older profiles have no emergency authority.

All approvals use offline.intent_custody.authorization and AUTH_DOMAIN. The signer must check the scope, latest receipt, intended role and keys independently before signing. Retain the exact approval bytes for retries. No private key is required by the registry.

### Replenish a consumed slot

1. Select slot 0 or 1 after activation. Generate a fresh Ed25519 key outside the operator. The registry rejects an occupied slot, the authority key and every previously enrolled or renewed keeper key.
2. The prospective standby signs authorization(identity, receipt, "renew-0", (public,)) for slot 0 or the equivalent "renew-1" for slot 1.
3. Call owner.renew_reserve(slot, public, acceptance, journals). Both currently active keepers deposit the renewal. The standby stays offline until activation. Export both updated histories and retain the new receipt independently before the next change. Repeat separately for the other spent slot with the updated receipt.

### Recover after simultaneous loss

1. Suspend traffic and fence both previous workers. Obtain complete signed exports for both slots at the independently held current receipt. Stop on a missing export, an uncertain commit, a missing authority or a spent standby. Do not nominate new keys during the incident.
2. Restore each archived journal to a fresh location with escrow.restore_keeper. Route submissions to the two previously committed standbys in slot order. Independently verify the incident and have the enrolled authority sign authorization(identity, receipt, "recover-both", (standby0, standby1)).
3. Call owner.recover_keepers(approval, journals). Both standbys must sign the same activation. The approval and both signatures remain verifiable in the exports. Activation consumes both reserves and revokes the channel even if it was active. Preserve the committed receipt and exports. Replenish both slots before another incident.
4. Keep old endpoints fenced. Use explicit owner.recover with a fresh channel key and retain the resulting receipt before rebinding. An interrupted renewal or joint activation may use reconcile_deposits only under the same independent intent and prefix conditions as other local changes. A lost acknowledgement after commit requires receipt recovery.

The authority authorizes a specific transition. It cannot recreate lost histories. External controls must protect receipt freshness, independent signing policy and the retirement of old workers.

## Emergency authority succession (escrow-v3)

Keep the original enrollment on every reopen. The current authority comes from the verified history. Fence retired signers and require both active keepers for every change. Sign authorization(identity, receipt, action, (current_public, candidate_public)) under AUTH_DOMAIN after independently checking the action, identity, committed receipt and ordered key fingerprints.

- Planned rotation uses action rotate-authority. Call owner.rotate_authority(public, approval, acceptance, journals) with the outgoing and incoming signatures. This clears any existing emergency nomination and preserves the current channel status.
- While the authority is available, use action nominate-authority with both signatures and owner.nominate_authority(public, approval, acceptance, journals). Only the latest nomination applies. A nominee has no joint recovery authority yet. Use distinct fresh keys for every nomination and planned rotation.
- After loss, isolate the old signer. The previously nominated successor signs action recover-authority at the current receipt. Call owner.recover_authority(acceptance, journals). The nomination is consumed. Retain the new receipt and exports. The channel remains suspended until explicit recovery with a fresh channel key. Establish a new nomination with a different key.

A nomination signature cannot authorize recovery. Ordinary authority recovery stops if the nominee or either active keeper is unavailable. The separately authorized joint procedure below covers loss of all three active signers. Never rewrite enrollment to grant a replacement key authority. A pending change requires the original independent intent for reconciliation.

## Recover lost exports

After each successful commit, preserve the committed receipt independently. Call escrow.archive_exports(fresh_path, identity, receipt, journals) in separate custody. The method verifies both complete histories and writes their original bytes to an exclusive new file. Retain the returned SHA-384 digest separately from the archive. Confirm durable storage and readback before enabling traffic. Protect the archives as private operational evidence. File creation alone does not provide immutable retention.

If one or both exports become unavailable, call escrow.recover_exports(path, identity, receipt, digest) with the externally pinned current receipt and matching digest. Both histories must verify. Use this pair with restore_keeper on fresh paths. If signing keys were also lost, follow the corresponding keeper recovery procedure. Never splice records, manufacture missing signatures or substitute an older archive. A missing current archive and incomplete source histories block restoration.

## Preauthorize simultaneous loss of the authority and both keepers

This optional escrow-v3 procedure must be prepared before the incident. Ordinary nomination alone is insufficient. Enroll a nominee and ensure both slots have unused standbys. Keep the original enrollment for replay. Use AUTH_DOMAIN with authorization(identity, receipt, action, (authority, nominee, standby0, standby1)). Each signer independently checks the committed receipt, identities and slot order.

1. Use action authorize-joint. Both the current authority and nominee sign the same statement. Call owner.authorize_joint(approval, acceptance, journals) while both current keepers are available. Retain the committed receipt and redundant signed exports. A subsequent nomination, authority change, standby renewal or keeper activation cancels this authorization.
2. After simultaneous loss, suspend traffic and fence the three old signers. Obtain the trusted current receipt and both signed histories. Recover each keeper journal to a fresh path and route submissions to the previously approved standby pair. Do not introduce new participants during recovery.
3. The nominee signs action recover-joint at the current committed receipt with the same ordered roles. Call owner.recover_joint(acceptance, journals). Both standbys deposit the exact transition. The registry changes all three roles together and consumes both standbys and the nomination. A partial deposit uses the original separately retained intent and reconcile_deposits. An already committed change with lost acknowledgement uses receipt recovery.
4. Retain the new receipt and exports. The channel is revoked. Establish a new nomination and standby pair, authorize any future joint recovery independently and recover the channel with a fresh key before enabling traffic. Without prior authorization or all three incoming signers keep the operation suspended.

## Redundant export copies

Keep at least two archive paths in distinct backup domains. After archive_exports, call escrow.replicate_exports(source, fresh_target, identity, receipt, digest) for each additional copy. The source must match the independent SHA-384 pin and committed receipt. The new file is created exclusively, flushed and checked by readback. Preserve the pins outside the archive domains.

Call pair, failed = escrow.recover_replicas(paths, identity, receipt, digest). The result includes zero-based indexes of missing, unreadable, corrupt or duplicate files. One exact match suffices because the independent digest selects the bytes and both signed histories must verify to the pinned receipt. No majority can select a stale revision. Preserve damaged evidence and use replicate_exports from a verified survivor to a fresh path. Recheck the replacement set. Stop if no current copy verifies or the external pins are unavailable. Directory separation is a local check. Operators must independently establish storage and administrative isolation.

## Protecting the working references

Use offline.export_trust.ExportTrust only under a trusted local supervisor. Keep the operator and mirrors, keeper journals, export replicas and both live reference files in separate backup sets. The two live files use an attached SQLite transaction with rollback journals. Directory checks cannot enforce independent administration or protect the host.

1. At a known committed state, call ExportTrust.enroll((first, second), owner, replicas, digest) once. It verifies the mirrored registry, pinned public policy and signed archives. Preserve the returned root and ordered paths independently. Enrollment attaches the handle to the owner. It does not change previous receipts, signatures or export bytes.
2. Reopen with ExportTrust((first, second), root). Pass export_trust=trust to Registry and Registry.rebuild_set. After receipt recovery or primary restoration set owner.export_trust before any write. Mirror replacement carries the binding forward. Never use an unbound writer for this profile.
3. A transition reserves its intent in both reference files before keeper deposits. After commit, create and verify the new replicas and call trust.confirm(owner, replicas, digest). It accepts only the reserved immediate successor or an exact repeat of the confirmed state. Preserve the new sequence independently before releasing the result. Failed or incomplete confirmation blocks recovery and further changes.
4. If working references are lost, use refs, journals, failed = trust.recover(replicas, minimum=trusted_sequence). If working files are present, also pass expected=(receipt, digest) to detect disagreement. Recovery reads both live histories directly, checks their enrollment against the fixed root and verifies the signed exports. It returns the operator identity, original public verification policy, sequence, committed receipt, archive digest, both journals and failed copy indexes. The recovered policy has no signing callback. Bind only independently authenticated keeper routes for subsequent operations.
5. For an interrupted deposit use trust.pending_intent(owner) only at its exact predecessor and follow the original retry procedure. If the commit already succeeded, verify or recover its receipt and retry confirmation. Do not treat a reservation as proof of commit. Preserve both stores on any mismatch.

The root authenticates enrollment, not the latest generation. Without an independent minimum the reader assumes at least one live history remains current. Supply a protected current floor to detect rollback of both live histories together. If the root, all fresh histories or the independent floor required for that incident are lost, suspend recovery. Do not infer the floor from a restored archive or silently enroll a new pair.

## Automatic supervisor for new offline runs

The application supplies a dedicated storage directory, the existing mirrored Registry and a trusted callable returning the two ordered keeper exports. Use ManagedTrust.start(base, owner, journals) once during provisioning and ManagedTrust.resume(base, owner, journals) during restart. ManagedTrust.open(base).recover() locates the latest verified evidence without asking for a receipt, digest, file selection or sequence. Start refuses an existing directory. The supervisor must never treat a missing or inconsistent enrollment as a fresh installation.

The supervisor persists the enrollment root and maintains two protected SQLite controls. It reserves the same intent in the controls and both working histories before keeper deposits. After commit it writes two exclusive, receipt-addressed archives, checks their signatures and advances the sequence, receipt and digest in all four stores in one attached database transaction. No operator input is involved. The registry and archive files have separate commit boundaries. An interrupted confirmation blocks channel access. Resume automatically reconciles a signed local successor or checks the already committed successor and retries publication. A completed acknowledgement can be read again without a new transition. Never synthesize an external custodian reply or grant a new operation after an ambiguous failure.

Both controls must agree on the enrollment, histories and active paths. The last confirmed sequence in that matching history is the minimum generation. Missing working files are reconstructed under fresh random names with their original roles and full reservation history. The supervisor records both routes together and never selects an older file by name. Surviving stale or damaged files, missing storage directories and foreign roots stop the operation. Preserve evidence on any such failure.

The offline implementation assumes trusted paths, rollback journals, full synchronization and storage supporting SQLite attached transactions. Separate the control domains from working backups. The local demonstration does not protect against restoring the root, controls, working histories and archives together or loss of the entire host. Existing closed runs retain their original roots and inspection procedures.

### Recovery of protected controls

New enrollments use a SQLite root with an append-only checkpoint and route history. Each change commits the SHA-384 digest of the enrollment root, complete pin and reservation histories and routes in the same transaction as the four stores. Keep this root outside their backup domain. The enrollment salt identifies the profile so replacing the checkpoint with a static root fails validation.

On resume or recovery the supervisor locks the root before repairing absent controls. It checks every surviving control and active working file against the recorded slot, enrollment and checkpoint. At least one matching live history must remain. The supervisor builds each replacement in a temporary directory beside the destination, closes it and installs it with an exclusive hard link. The filesystem must support hard links. A retry verifies the first completed installation before finishing the second. A pending intent still requires normal reconciliation before traffic resumes.

Missing roots, orphaned control journals and conflicting evidence block recovery. Archived exports alone cannot reconstruct the last pending intent. Legacy static roots cannot authorize this repair. The supervisor never prompts for hashes, sequences or a choice of backup.

### Retained supervisor and operator host loss

For new offline deployments, host_recovery.start(base, identity, key, checkpoint, escrow, journals) provisions once. Each operator startup uses host_recovery.resume(base, escrow, journals). The supervisor supplies the trusted deployment location and original keeper bindings. No user chooses a receipt, digest, sequence, export or recovery mode.

- anchor holds the authoritative SQLite root and the restart lock. Exclude it from both host and vault backups.
- vault holds the two controls, two working histories and signed exports. The checkpoint stays in the same attached transaction as the histories.
- host contains the replaceable operator registry and its two mirrors. The keeper services and their signing keys must survive independently.

The supervisor serializes restarts. A missing host directory triggers recovery. It verifies the latest retained generation, signed exports and policy, stages three fresh databases and reserves the exact rebuild-set event before installing the directory. After a crash the reservation distinguishes a prefix awaiting deposits from a successor awaiting confirmation. A previously signed local change is reconciled first. Ambiguous external operations stay blocked. An existing stale or incomplete host is preserved and rejected. A normal restart adds no events.

Fence former writers before recovery. The offline fixture models a trusted supervisor with separate directories on one machine and requires local SQLite transaction support and atomic directory rename. It does not implement cross-machine locking, independent administration or detection of coordinated rollback of every retained domain. Missing trust evidence blocks recovery. Channel private keys are never reconstructed and a revoked channel remains inactive.

### Fenced sessions and recovery of the anchor and vault

For new offline deployments use offline.fenced_host.start with the same provisioning arguments as host_recovery.start. At each startup the trusted supervisor calls fenced_host.resume(base, escrow, journals) and uses only the returned registry. Neither operation requires a user-supplied digest, generation or backup selection. Existing enrollments retain their own startup path.

Each operation holds a shared SQLite lock through registry commit and publication. An exclusive takeover waits for that lock, then persists a fresh session token before attempting recovery. Even a failed takeover invalidates the previous session once the token commits. Only the most recent successful caller can continue. The supervisor stores a logical copy of the policy, routes, confirmed pins, pending intents and root checkpoint history in the same attached transaction as each transition.

When the anchor directory or root file is missing, the supervisor installs a complete root from its retained history. For an absent vault directory it stages both controls and both active working stores. It reconstructs each confirmed export from the ordered signed keeper prefixes and checks the original digest before installing the directory. Host recovery then uses the existing exact-intent protocol. Conflicts, wrong policy, incomplete signatures and missing supervisor state block progress. A new startup can retry an interrupted installation. A revoked channel remains suspended.

The original fenced layout kept supervisor/gate and supervisor/state outside all three backup domains. All writers must use this supervisor and the same filesystem locking authority. This exercise assumes trusted local paths, SQLite rollback journals, hard links and atomic directory rename. It cannot fence an isolated copy of the supervisor or a process with unrestricted direct database access. Loss or coordinated rollback of the supervisor itself remains outside the recovery guarantee.

### Recoverable supervisor for new fenced enrollments

The start and resume calls are unchanged. For a deployment called example the supervisor creates a sibling directory named .example.custody once. Keep it outside the backups of the deployment. It holds the common gate and the authority database. This layout supersedes the in-directory gate for new enrollments. A legacy deployment without external custody cannot bootstrap it during resume.

The gate binds the canonical deployment path, deployment directory identity and identities of both external files. The authority binds the local supervisor file identity, current session and logical snapshot. SQLite commits each snapshot alongside the supervisor, root and vault. Before any operation the shared gate verifies that both records agree. An exclusive takeover rotates both session records in one transaction for an existing supervisor.

For a missing supervisor, recovery stages a fresh file containing the retained snapshot and a new token. It commits the new identity and token externally before installing the file by exclusive hard link. If interrupted before publication, the next resume can retry without consulting a backup. Only missing state is replaceable. A mismatched survivor, orphaned journal, copied authority or missing external custody blocks use. A supervisor, host, anchor and vault can all be reconstructed together with the original deployment directory, custody and signed keeper histories intact.

This offline profile expects protected paths, stable device and file identifiers, one locking authority and local SQLite attached transactions. A filesystem copy normally receives new file identities. The check cannot distinguish a full machine clone preserving every identifier, an in-place rollback of all trusted storage or direct administrative modification. It provides no hardware attestation or cross-machine consensus.

### Storage migration under a stable gate

New fenced deployments retain a primary authority and an independently named sibling standby. They advance together with the supervisor in the same SQLite transaction. The gate at the original logical location binds the active directory and both file identities. The deployment directory can disappear while its sibling gate survives. Each process continues to use the original logical path with fenced_host.resume. No caller supplies a new path, generation or digest.

An absent active directory or loss of either authority automatically triggers migration during resume. A trusted storage controller can also request one planned move with migrate=True. Subsequent normal restarts follow the committed route. The immediately preceding single-authority layout upgrades automatically only when its original binding, authority and supervisor still verify. Older unbound layouts remain blocked.

Under the exclusive gate, the supervisor checks surviving authority records and their session, creates a fresh storage generation, restores the retained checkpoint and verifies the signed histories and outstanding intent. No keeper signs during staging. Route activation and retirement of all surviving source authorities commit together. Before commit a failed planned move leaves the source usable. After commit only the destination can complete the registry rebuild. An ordinary restart finishes an interrupted handoff. Returning an old file does not change the active route. Preserve interrupted targets and retired directories for investigation.

The original gate, at least one matching enrolled authority and both keeper histories must survive. Conflicting records, unreserved deposits, ambiguous journals and missing proof block recovery. This is local migration between directories under one trusted filesystem and lock manager. It does not demonstrate separate physical devices, distributed consensus or recovery after losing the gate itself.

### Automatic gate recovery

New fenced enrollments use three gate files. The original gate remains in the custody directory. Two sibling files with suffixes .gate-east and .gate-west hold the same route. Each slot binds its own path and filesystem identity. All three use a common lock order. Every writer requires three agreeing records and a current session. Normal startup still calls fenced_host.resume with the original logical location.

On loss of one gate, exclusive restart locks both survivors, checks their bindings and publishes the missing slot from their identical route. It then reopens the complete set in order and rotates the route identifier. Existing conflicting records, duplicate files, ambiguous journals and loss of two current slots block recovery. An interrupted publication can be retried. Returning an earlier gate cannot select a retired storage generation. Migration updates all three routes and retires available source authorities in one attached transaction.

Only an unconverted predecessor gate with its original binding and matching unconverted authority records can initialize peers. Conversion records the format in the authorities to prevent a restored legacy gate from repeating that exception. A current single gate cannot authorize its own recovery. Do not recreate missing evidence from an arbitrary backup.

This local model requires trusted paths, stable file identities, rollback journals and SQLite locking across the participating files. The peer directories share a machine. The exercise does not establish distributed consensus, independent physical storage or protection against restoring every trusted record together.

## Go Lambda ZIP across Core runs

The private controller uses offline.go_zip with the existing retention archive and witness. The private archive is independent of the same-run Actions artifact and requires no extra CI permissions or secret. Each candidate comes from the reviewed PR snapshot and Git objects. Use the Git blob hashes for pipeline.yaml and lock files to avoid checkout line ending changes. The fixture tree covers the entire example, including app and infra.

1. For a successful first-attempt Core PR, compare the Feature record with its API run, workflow revision, candidate tree, matrix and locally reproduced Linux arm64 ZIP. Candidate.ticket checks the ZIP layout and digest. Sign the resulting ticket under the retention namespace outside CI and call retain once. Keep the original candidate, public key, ticket and witness identity outside the archive.
2. After the producer exits, independently review a later successful PR run. Call receive with the retained ticket, both candidates, new Feature record and observed API data. Require the same example tree, configuration, locks and exact ZIP digest. An unrelated documentation change may change the repository tree. An attempt retry cannot replace either run. Both observations must be fresh at verification and the receiver must start after retention.
3. Only a confirmed claim releases bytes. Read back the digest and use recover without a receiver for inspection. A missing witness, replay or partial commit blocks reuse. A failure after claim requires reconciliation. Never rebuild to satisfy a claim.

The rehearsal attests a locally reproduced copy matching CI. It does not download a hosted artifact or grant deployment permission. Separate local files share a physical failure domain. Retention and claim windows remain seven days and 24 hours respectively.

## Independent Actions receiver

For internal Core release PRs, Library checks and Lambda ZIP handoff start as separate pull_request workflows for the same candidate. The latter waits up to 48 polls at 15-second intervals for a unique successful check.yml run at the PR head. No manual run ID, credential or digest is required. The receiver can read Actions and repository contents. The resume-stack job also reads pull request metadata and checks branch tips before each stage.

The receiver compares the PR number, head and base, both repository IDs, first attempt, merge candidate, Git tree, workflow, matrix, configuration and locks against the Feature preview. It requires one unexpired ZIP in the producer run. The artifact ID and SHA-256 must agree with the API and the Feature evidence. The download uses the selected run and artifact IDs. The runner verifies the raw file without extracting or executing it and passes the same path to the simulated Main test. There is no build fallback or second upload.

A fork gets no transfer. Missing, ambiguous, stale or failed producers and retries block this rehearsal. Use a new candidate for a new qualification. The receiver is a separate check outside flowaxis-merge to avoid waiting on itself. Review both workflows. This is same-candidate consistency within the seven-day Actions retention period. The PR controls the test code and cannot confer trusted production identity or global exactly-once consumption.

The foundation branch uses [automatic resumption](promotion-simulation.md#automatic-resumption-after-feature-advances) on a separate runner. A newly qualified ZIP can be both the current and original artifact. A later regression build stays separate. For other synchronized internal release PRs, see [promotion across revisions](promotion-simulation.md#promotion-across-revisions). The current candidate and the original Feature ZIP are downloaded by distinct IDs into separate directories. The earlier run must still be within the seven-day window. No private retention claim is reopened.
