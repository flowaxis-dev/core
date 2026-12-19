# FlowAxis Core

Central orchestration and declarative configuration for reusable multi-language, multi-cloud CI/CD. Development preview: no stable `v1` workflow is published yet.

The initial slice contains the candidate v1 schema and offline validator. See `docs/architecture.md`, `roadmap.md` and `examples/`. Feature checks Go with OpenTofu and a dependency-free Python ZIP with a provider-free Terraform example. See [Feature](docs/feature.md) and [offline evidence](docs/governance.md) for qualification limits.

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

See [Feature integration](docs/feature.md) for the two tested consumer layouts, pinned tool revisions, result gates and read-only promotion preview. Start with the Lambda example. No major tag or authenticated deployment is available.

## Delivery simulation

The [F5 integration test](docs/delivery-simulation.md) exercises synthetic OIDC, publication, saved-plan approval, apply, Lambda promotion and rollback in an independent PR job. It grants no cloud access.

## Release and Main

[Promotion simulation](docs/promotion-simulation.md) covers both HOM modes, reuse of the verified Lambda ZIP, simulated production readback and immutable in-memory tags. The two workflow entrypoints are Core PR checks only.

## Governance

See [v1 compatibility, merge review and provenance](docs/governance.md) and [pilot prerequisites](docs/pilot-readiness.md). The candidate has no stable major reference.
