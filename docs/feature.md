# Feature integration preview

The reusable workflow in .github/workflows/feature.yml runs on a consumer push or pull request via workflow_call. Use a reviewed Core commit and grant only contents and pull-requests read. Leave fixture empty. Core's own release PR matrix selects examples/aws-lambda, examples/aws-ecs, examples/aws-python and examples/aws-static-site. The caller selects the event. Feature admits feature/**, feat/**, dev/**, fix, fix/**, chore/** and claude/**, the branches of the release flow, and dependabot/** when Dependabot opened the pull request in the same repository. A pull request goes into release/X.Y.Z, or into main while aws.sandbox is off in pipeline.yaml. Pull requests run against the candidate merge SHA.

1. Source checks out the caller at github.sha with Git credentials removed. It loads the root pipeline.yaml, validates the selected runtime and engine, checks paths, and emits phase-specific JSON and input digests. The caller cannot choose the adapter checkout refs.
2. Separate runners build the Linux binary and run mandatory native Go tests. The runtime accepts locked public dependencies and uses the public Go proxy. The script sandbox is separate from native test execution. Use disposable runners only. The test report is JSON lines local to that runner.
3. The ZIP path checks the executable bootstrap and computes SHA-256. OCI additionally requires a real Buildx build with app/Dockerfile and context app/. Two uncached builds export OCI layouts on the runner using a pinned BuildKit, fixed SOURCE_DATE_EPOCH and rewritten layer timestamps. Both single-platform manifest digests must match after checking config, architecture and compressed layer hashes and sizes. No image is loaded or pushed. The Go binary check is independent of the Dockerfile.
   For a same-repository Core release PR only, the verified arm64 Go Lambda ZIP is transferred as one raw GitHub Actions artifact with a seven-day retention request. The artifact name includes the run ID and attempt. The repository is public, so only the public fixture belongs here. Consumer workflows, forks, Python and OCI have no upload path. No registry or release is created. Artifact presence alone never qualifies delivery.

4. The result gate accepts a skipped Docker job only for ZIP. It requires successful source, build and tests before backend-free IaC validation. Network access for public tools, modules, images and providers may be needed. Never pass credentials or a state file. The examples use no providers.
5. The preview reads branch names and open PRs. A PR must use its existing base. On push, the target is main while the sandbox is off. Otherwise FLOWAXIS_RELEASE selects a target or a single eligible release is inferred. Each release/X.Y.Z component must be ASCII decimal without leading zeros. Missing or ambiguous targets fail. A matching same-repository head and base yields reuse. Otherwise the result is create. Neither result writes to GitHub.

A successful run records revision, tree, repository, run, attempt, architecture, input hashes, adapter pins and artifact identity in the step summary. Artifacts expire with their runners. This summary cannot authorize publication or deployment. No OIDC request, cloud publisher, real plan, apply, deploy or tag is part of this workflow.

## Caches

Feature restores three GitHub Actions caches. A hit on the first one skips schema validation and trusts the stored result. Anything that can write to the cache scope of that branch or pull request can alter it.

- The validated form of pipeline.yaml, keyed on the file, the validator, the contracts and the Python lock. A hit skips the Python setup and the schema validation. Paths, branch, input digests and tree are still read from the checkout on every run.
- Go modules, keyed on go.mod and go.sum, only when go.sum exists. The build job saves them and the test job restores them. `go mod verify` still runs.
- The Go compile cache of the test job, keyed on the Go module files. The build job never restores compiled objects.

A pull request reads caches from its own ref and its base branch, so the first run of a branch is normally cold. GitHub bills private repositories per job in whole minutes, so a saving inside a job shorter than one minute does not reduce billed minutes.

## Maintaining the pins

Update the helper commit and adapter SHAs in feature.yml together with the compatibility matrix. The Core checkout uses the immutable SHA of the executing reusable workflow. A caller may pin a commit or a tag. For an annotated tag that SHA is the tag object, which must resolve to the checked-out commit, and the evidence record keeps it unchanged. The v1.0.1 tag predates this check and fails in preview. External adapters must match contracts/compatibility.json. Qualify the new pins on all four PR fixtures before release. Re-run the full workflow after a pin or input change. A runner-local build and the read-only preview do not establish trusted provenance for Release.

## Static sites

With `runtime.language: node` the build and test jobs use the packager of `runtime-node` with Node.js 24.24.0. Each job installs from the lockfile without install scripts and has no credentials. The build job turns `build.output` into the ZIP, and its SHA-256 is the evidence. The test job runs the script `test`. There is no npm cache. Only `pipeline.yaml` v2 has sites. The Git tree and both package files are bound by digest.

## Python and Terraform candidate

Use examples/aws-python verbatim for the supported layout. Python 3.12 is a minor release line. Only handler.handle, flat unittest files, no dependencies and no custom phases are supported. The test job must execute at least one non-skipped test. A separate build job packages the handler alone with fixed ZIP metadata. The input digest map binds handler.py and main.tf. The Git tree binds the tests. The Terraform 1.13.5 action compares the entire infra directory with its reviewed provider-free module before backend-disabled validation. Other Terraform inputs are intentionally unsupported. The Go route remains on OpenTofu. Release and Main independently exercise Python and Go fixtures with synthetic state.
