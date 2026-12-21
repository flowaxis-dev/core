# F6 · Release and Main simulation

## Go ZIP reuse

The public Lambda example uses Go 1.27.5 and github.com/aws/aws-lambda-go v1.55.1. The pinned runtime-go helper verifies modules, disables workspace and toolchain selection and checks the module files for changes. Its initial download can use the Go proxy. Reuse needs no module download. This review covers the checked-in example only. It does not qualify arbitrary modules, replacement directives or custom scripts.

Before download, offline.hosted_zip requires unique successful build and preview jobs for the original run, attempt and head. The upload action log must identify the exact ZIP name, artifact ID and SHA-256 listed by Actions. Preview evidence binds the digest, candidate revision, workflow, tree, configuration, lock fingerprint and matrix. The receiver compares the checkout locks, including app/go.mod and app/go.sum, against Git blobs at the selected source. The earlier of artifact expiry and the seven-day producer window limits reuse. The promotion code checks the ZIP bytes again.

Missing logs, a changed receipt format or any mismatch stop selection. GitHub logs and metadata share a trust boundary. This is an offline consistency check, not an independently signed attestation. Never substitute the regression build.

## Same-event recovery

For item 01, resume-stack reserves the event before simulated Main, records the observed Lambda state separately from the runner claim and interrupts the completion log. A fresh confirm-delivery runner receives only the mock snapshot and origin identifiers. It reconstructs the push and compares repository/ref/before/after identity, delivery, function, active version, version count, ZIP digest, Main revision and tag before any download. A match ends selection without a promotion output. In recovery mode missing or inconsistent evidence stops execution.

The job catches the injected failure so it can export state. Actual runner loss before export, independent workflow runs and production durability are outside this drill. The protected push workflow remains inactive on the protected bases.

These workflow_call entrypoints run Core's synthetic scenarios on the pull request candidate. The jobs have contents read permission. They do not subscribe to branch pushes, create GitHub releases, write tags, request credentials or contact AWS. Run them only as library checks in this repository.

## Protected base advances

The protected-lambda workflow listens for a push to main or the open foundation PR's release/X.Y.Z branch. It runs from the pushed protected revision with read-only contents, Actions and PR permissions. The workflow must already exist on that branch. A draft PR cannot activate the protected push trigger.

An existing branch must advance from the reported before SHA to the live event SHA. Creation, deletion, force pushes, retries, unrelated release lines and changes to delivery inputs anywhere in the push fail closed or are skipped. The protected checkout must match the original Feature delivery inputs, including the Go example, OpenTofu, locks, contracts, tooling and build workflows. A different application version needs its own qualification and compatible checkout.

Selection reads the successful handoff for the unchanged Feature head and checks the original candidate against its historical base. The reported release base may lag only between that fork and the live target. The receiver binds both protected tips, all three drafts, the original producer, artifact, digest, triggering range and run to a receipt. After downloading the exact raw ZIP, Release and Main independently recheck the selection. Main requires the fresh Release receipt and compares the Lambda fixture tree before simulated PROD readback. A concurrent advance invalidates stale evidence. No PR code is checked out by this workflow. No build, upload, tag, credential exchange or cloud call occurs during promotion.

The two push triggers share a concurrency group with cancellation disabled. A queued event starts selection again with the current pair. For this draft profile both tips must descend from the verified candidate base without delivery input changes since that fork, even if later reverted. Each selection reads both tips again after qualification. Release uses the release tip and Main uses the main tip regardless of event order. A stale receipt stops that run. A subsequent push starts from Release and cannot borrow the old receipt. The selection step computes a stable delivery key from the repository, named protected tips, qualified origin, producer, artifact, digest and executor. The per-run receipt remains specific to the triggering push. Both pushes independently elect the same ref from [repository activity](https://docs.github.com/en/rest/repos/repos#list-repository-activities). Only an advanced ref is eligible. For each advanced tip the latest activity must match the exact ref and SHA. The triggering range must also match. The later UTC timestamp wins, with the larger activity ID breaking a tie. This rule is independent of runner order. Delayed records get four bounded reads. Missing or inconsistent activity blocks promotion.

Selection, Release and Main recheck ownership and bind the records into the receipt. The other push cannot download or promote even if the selected run disappears or fails before logging completion. An exclusive per-stage file under RUNNER_TEMP prevents replay in that workspace. The PR injects a log failure immediately after simulated PROD readback and exercises the other event with an empty runner directory.

The guarantee covers the two distinct protected push events for a stable pair with one first attempt per event. It assumes consistent repository activity and requires the original Feature evidence. Suppression does not prove success. Failure before the effect can leave zero promotions. Local claims do not span machines. A live target would need durable idempotency and readback for redeliveries of the same event.

The Feature receiver exercises isolated and simultaneous advances in either order in an isolated temporary Git repository with the verified ZIP. Its push metadata and upstream API responses are simulated. It runs the delivery model and verifies actual ZIP bytes. This covers the rehearsal without moving a protected branch.

After the foundation PR merges, no draft remains and selection switches to the merged foundation. Exactly one merged PR from that branch into a release/X.Y.Z line is accepted. Its merge commit must have the historical base and the reviewed head as parents and must sit on the first-parent history of the release tip. Both protected tips must descend from that merge without any delivery input change, even if later reverted. The receiver and Feature runs lose their GitHub PR association on merge, so they are bound to the head branch and must predate the merge. The integrating push itself still fails closed because it changes the delivery inputs. The original ZIP keeps its hosted window from producer creation, so post-merge promotion stops when that artifact expires and a new release PR must qualify a new origin.

## Automatic resumption after Feature advances

On synchronization of the internal offline-foundation draft, the handoff checks the full first-parent range. Any delivery input change, even in the middle of the push, qualifies the tested tip using the exact successful producer and its downloaded ZIP. If inputs stayed unchanged, a unique successful receipt from the previous head must identify the original producer revision. If both first-attempt workflows failed at a single non-input commit, the next green Feature update can verify its sole parent directly. The parent must have a successful handoff and the entire interval from the original producer must have unchanged inputs. No recursive search is allowed. Missing, expired or inconsistent evidence stops the run. No regression rebuild can replace a lost ZIP.

The resume-stack job runs on a separate runner and downloads that original artifact by ID. It checks all four branch tips directly, tolerates a reported draft base only between the fork point and the live parent, checks all three PR links and inspects every downstream commit since the respective fork point. Only rehearsal Markdown may diverge. It executes the current Feature candidate and never runs code from the old drafts. Release and Main are sequential simulations on this runner. The Release receipt binds all three PR numbers, heads, bases, producer, artifact, digest, executor, run and candidate. Main repeats validation and requires the same receipt before simulated PROD readback. Older checks on the two documentation PRs remain historical.

This event handles a linear advance of Feature, which is the base of the Release draft. It neither updates Git refs nor integrates a protected branch. A protected advance has its own push workflow above. The hosted retention clock still starts with the original producer.

## Stacked drafts

This section describes the original draft checks at creation. Subsequent advances of the foundation branch use the automatic resumption path above.

The Core rehearsal uses three open internal drafts. Feature targets release/X.Y.Z from feature/offline-foundation. Release targets that Feature branch from feature/rehearse-release. Main targets the Release draft branch from feature/rehearse-main. These roles are simulated. The two downstream PRs carry rehearsal notes only. Neither is a request to merge.

Each receiver checks the current head, base, candidate parents and tree. It requires at least two linear commits per downstream PR and checks every commit for changes outside docs/rehearsal Markdown. The model compares the Lambda fixture tree including OpenTofu because the rehearsal notes differ. The existing single-PR simulation still compares entire trees.

Both receivers resolve the Feature origin from Git, require its original qualification and a matching successful Feature handoff, and download one raw ZIP by run and artifact ID. Main requires an exact Release receipt for both upstream PR numbers and heads, the producer, artifact and digest. Selection is repeated after download. Release validates the simulated candidate and Main reconstructs it in memory for simulated PROD readback. No receiver compiles or uploads. An expired ZIP, missing producer or receipt, changed base or stale candidate blocks promotion. This exercise grants no deployment authorization.

## Promotion across revisions

For other internal release PRs, on a synchronize event, the independent Lambda ZIP handoff workflow also exercises three Git revisions. The last first-parent commit that changed a delivery input is Feature, the updated head stands in for Release and the GitHub candidate for Main. This is a simulation. The actual protected branches stay unchanged. The origin must have its own successful Library checks run on this PR. An unqualified commit cannot supply a ZIP.

The receiver finds the origin in Git history and checks the historical candidate's two parents and tree. The origin must equal or precede the event's before SHA. A later documentation or test cycle keeps the same producer and artifact IDs, even if a newer build has the same digest. Changing an input, including reverting it, starts a new qualification. Promotion requires a later update with stable inputs. The previous head must be an ancestor of the new head. The Lambda example including infra, tools, contracts, integration, dependency lock and build workflow inputs must match. Main must have the expected parents and exactly the Release tree. Any divergence requires new qualification.

The hosted window ends at the earlier of artifact expiry and seven days from producer creation. Reuse never resets the clock. A missing producer at the input commit (for example, a multi-commit push tested only at its tip) blocks promotion. The receiver never searches newer builds for a replacement. This scope covers successive updates of one internal PR with an unchanged base.

The prior ZIP is downloaded by its original run and artifact IDs to a separate directory. The current checks still build their own regression fixture. Its digest must agree, but its artifact cannot substitute for the prior ZIP. Only the prior file reaches this promotion. With HOM enabled the model promotes the verified HOM bytes. Otherwise Main uses that file directly. Readback checks the simulated publisher and the tag points only to the candidate in memory. A missing prior artifact, ambiguous or expired evidence, and retries all block this path. No rebuild fallback exists.

## Release

The model accepts an integrated same-repository change from feature/**, dev/**, fix or fix/** into release/X.Y.Z. It rejects a seed, a failed or missing check result, and an invalid revision. An updated candidate invalidates previous evidence even when the latest run fails.

With HOM disabled, only validation and the create/reuse decision for a simulated PR to main take place. With HOM enabled, the selected fixture runs its native tests and produces a Go Linux arm64 ZIP or a canonical Python handler ZIP. The F5 adapter checks its digest, publishes in memory, plans, requires an explicit saved-plan decision, applies, requires a deployment decision and reads back the Lambda alias. A failure prevents promotion.

## Main

The PR check waits for the Release, delivery and library checks. GitHub jobs have independent runners. Each end-to-end Main scenario starts a fresh Release model in the same process as Main. This keeps the exact artifact and receipt local to one scenario. No ZIP or session is transferred between GitHub jobs.

Main validates the release head, integrated tree, configuration, locks and executor against the candidate. A different merge commit is eligible only with matching content and a fresh successful check. Evidence lasts 60 synthetic clock units. Changed inputs require a new qualification. With HOM enabled, Main reads the approved version back and promotes those bytes with no second build. Otherwise it builds and qualifies the package in PROD simulation.

The model reserves vX.Y.Z as the application tag name, separate from the reusable library major. An existing tag blocks deployment. Only after PROD readback and verification of applied state does the in-memory tag map record the delivered Main SHA. A denial or uncertain result cannot be retried automatically in that simulation.

## Local verification

Use the dependencies and sibling clones from [F5](delivery-simulation.md). On Linux with Go 1.27.5 and Python 3.12, run from Core:

```sh
PYTHONPATH=../cloud-aws:../iac-opentofu:../runtime-go/tools:../runtime-python/tools python -m unittest integration.test_promotion -v
```

The test fixtures supply merge facts, independent target bindings, approvals, role claims and a clock. Tests use the checked-out Git tree and revision, the public handler and dependency lock. The enabled-HOM configuration is synthesized from the example. A single writer owns the in-memory PR and tag maps. No real event provenance, cross-run evidence store or production authorization is established. Keep real promotion disabled until those controls are qualified.

The Python fixture uses the same identity, approval, state serial and readback model as Go. The shared plan ledger is synthetic. No Terraform plan or apply is executed. Only the reviewed provider-free fixture is exercised. The Python validator accepts a single stored handler.py in a fixed-metadata ZIP up to 1 MiB. It rejects altered metadata and trailing bytes. The detached review of Feature runs is independent of these simulations.
