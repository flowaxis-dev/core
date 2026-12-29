# Architecture — candidate v1

## Boundaries

`core` owns the contract, routing, source control, Docker validation, PR/tag creation and common checks. `runtime-*` owns language setup, build, test and package. `iac-*` owns validate/plan/apply. `cloud-*` owns cloud identity, publish and deployment. `bootstrap` provides generic administrative IaC. Actual account-specific administration is separate and private. Internal `flowaxis-dev` references use immutable major tags such as `@v1`. The `immutable-version-tags` ruleset blocks update, deletion and force pushes of `v*`, so a major never moves: a fix ships as a new major. Third-party actions stay pinned to full 40-character commit SHAs. Retain release records for audit and rollback.

## Promotion

| Trigger | Sequence |
| --- | --- |
| Push `feature/**`, `fix/**`, `dev/**` | source-control → parallel build/test/container build when required → offline IaC validate → create PR to release |
| Integrated change on `release/**` with HOM enabled | publish → plan → approved exact-plan apply → deploy → create PR to main |
| Integrated change on `release/**` with HOM disabled | governance and config validation → create PR to main; no cloud operations |
| Integrated change on `main` | publish → plan → approved exact-plan apply → deploy → tag |

Use PR checks on the actual candidate merge revision; verify integrated revision before deployment. Source/target rules must prohibit direct feature-to-main promotion. Initial creation of release branches from main must not trigger deployment or empty promotion PRs. If multiple releases are eligible, fail closed until an explicit destination is selected. Workflows never merge and never enable auto-merge; a person may enable it on one pull request. Main and release are protected: `flowaxis-merge` is required, only merge commits are allowed, zero required third-party approvals for solo development, no bypass. See [governance](governance.md#branch-rules). Add other required CI checks only after their check names and behavior are verified.

## Contract

The candidate schema covers Go on AWS (Lambda ZIP and ECS/EC2 OCI) and a Python Lambda ZIP with Terraform. Feature limits Go to OpenTofu and Python to the reviewed Terraform module. The schema supports configuration syntax only; deployment adapters remain planned. HOM must be explicitly enabled or disabled; PROD must be configured. A disabled HOM may already carry its complete account, region, roles and service target. It stays off until a reviewed change sets `enabled: true`; the `target.yml` helper returns only `enabled=false` for it. Account IDs are strings. The account and region in YAML are not an authorization source: protected configuration and IAM trust must bind repository, environment, account and role. Validate identity with STS before operations.

ECS and EC2 require `app/Dockerfile`, context `app/`, no overrides. Feature validates actual image build on a disposable runner without publication or AWS credentials. Lambda ZIP does not require Docker. See `docs/adr/0001-container-build.md`.

## Contract v2

`schema: v2` serves the real delivery through `target.yml`, with the environments `sandbox` and `prod`, no roles in the file and `infra.destroy`. The branch decides the environment and there is no approval between plan and apply, by decision of the owner. The table above and the simulations describe `v1`, which stays valid. See [pipeline v2](pipeline-v2.md).

## Pending design gates

- Define exact release selection and safe branch creation event handling.
- Bind all stages to reviewed commits, artifacts, and destination; resolve promotion versus rebuild across merge commits.
- Define the cloud adapter ownership boundary between IaC-managed configuration and application deployment to avoid drift and double writes.
- Qualify read-only plan, private evidence storage, exact-plan approval, and stale-plan rejection; no automatic destroy.
- Configure a scoped automation identity for major tag publishing. Pull requests of the release flow already require a [GitHub App](../README.md#github-app). No credentials in public repositories.
- Do not interpret the candidate schema or local tests as authorization for real AWS writes.
