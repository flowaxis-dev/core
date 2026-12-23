# F6 · Release and Main simulation

## Go ZIP reuse

The public Lambda example uses Go 1.27.5 and github.com/aws/aws-lambda-go v1.55.1. The pinned runtime-go helper verifies modules, disables workspace and toolchain selection and checks the module files for changes. Its initial download can use the Go proxy. Reuse needs no module download. This review covers the checked-in example only. It does not qualify arbitrary modules, replacement directives or custom scripts.

Before download, offline.hosted_zip requires unique successful build and preview jobs for the original run, attempt and head. The upload action log must identify the exact ZIP name, artifact ID and SHA-256 listed by Actions. Preview evidence binds the digest, candidate revision, workflow, tree, configuration, lock fingerprint and matrix. The receiver compares the checkout locks, including app/go.mod and app/go.sum, against Git blobs at the selected source. The earlier of artifact expiry and the seven-day producer window limits reuse. The promotion code checks the ZIP bytes again.

Missing logs, a changed receipt format or any mismatch stop selection. GitHub logs and metadata share a trust boundary. This is an offline consistency check, not an independently signed attestation. Never substitute the regression build.

These workflow_call entrypoints run Core's synthetic scenarios on the pull request candidate. The jobs have contents read permission. They do not subscribe to branch pushes, create GitHub releases, write tags, request credentials or contact AWS. Run them only as library checks in this repository.

## Consumer responsibility

Delivery validation belongs to the consumer repository owner. Each consumer runs Feature, Release and Main from its own `pipeline.yaml`: build, tests, artifact validation and IaC validation run on that repository's candidate. Core no longer keeps a push rehearsal that reuses its own original Lambda ZIP across protected branches or PR revisions. The Core Lambda ZIP handoff only checks the ZIP built by the same internal release candidate.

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
