# FlowAxis Core

The [offline promotion drill](docs/promotion-simulation.md#same-event-recovery) confirms an interrupted delivery on a fresh runner using simulated Lambda state.

Central orchestration and declarative configuration for reusable multi-language, multi-cloud CI/CD. Development preview: no stable `v1` workflow is published yet.

Start with [the Go Lambda pipeline](examples/aws-lambda/pipeline.yaml). On a Core release PR, Feature tests Go and validates OpenTofu. A separate delivery runner receives the original ZIP from the build job, checks the Feature evidence and promotes the recovered bytes in a simulation. See `docs/architecture.md`, `roadmap.md` and `examples/`. Feature checks Go with OpenTofu and a dependency-free Python ZIP with a provider-free Terraform example. See [Feature](docs/feature.md) and [offline evidence](docs/governance.md) for qualification limits.

## Local validation

From this directory, in an isolated Python environment:

```sh
python -m pip install -r requirements-validation.txt
python -m unittest discover -s tests -v
python tools/validate_pipeline.py examples/aws-lambda/pipeline.yaml
```

No cloud access or deployment is performed. The validator emits a status only. Do not publish actual account identifiers in public examples.

See [adapter decisions](docs/adr/0002-adapters.md) and [progress](docs/progress.md).
CI uses a hashed CPython 3.12 Linux x86-64 wheel lock.
Check an offline Go package with `python tools/validate_zip.py sample.zip --arch arm64` on Python 3.11+.

## Feature preview

See [Feature integration](docs/feature.md) for the three tested fixtures, pinned tool revisions, result gates and read-only promotion preview. Start with the Lambda example. Internal references use the immutable major tag `v1` (the v1.0.0 commit). No authenticated deployment is available.

## Delivery simulation

The [F5 integration test](docs/delivery-simulation.md) exercises synthetic OIDC, publication, saved-plan approval, apply, Lambda promotion and rollback in a read-only PR job that consumes Go Feature evidence. It grants no cloud access.

## Release and Main

[Promotion simulation](docs/promotion-simulation.md) covers both HOM modes, reuse of the verified Lambda ZIP, simulated production readback and immutable in-memory tags. The two workflow entrypoints are Core PR checks only.

## Governance

See [v1 compatibility, merge review and provenance](docs/governance.md) and [pilot prerequisites](docs/pilot-readiness.md). The immutable major reference is `v1`; later changes ship as a new major.

The [independent Lambda ZIP receiver](docs/custody.md#independent-actions-receiver) runs on the same internal release PR in a separate workflow. Review both Library checks and Lambda ZIP handoff for the same candidate.

On a Feature advance, [automatic resumption](docs/promotion-simulation.md#automatic-resumption-after-feature-advances) qualifies the tested tip when delivery inputs change. Other advances preserve the original ZIP for up to seven days. Check both receive-lambda and resume-stack before accepting the simulation.

[Stacked draft PRs](docs/promotion-simulation.md#stacked-drafts) exercise independent Release and Main receivers. Both download the same original Lambda ZIP without building it.

[Protected base resumption](docs/promotion-simulation.md#protected-base-advances) verifies the retained ZIP when main, the active release branch or both advance. Repository activity selects one push before download, even when the other run has no completion log. The PR exercises both orders and a failure after simulated readback.
