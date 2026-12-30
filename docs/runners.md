# Choose the runner

Every reusable workflow of `core`, `cloud-aws` and `iac-opentofu` takes the optional input `runner`. It applies to every job of that workflow. The one exception is `custody.yml`, below.

The actions `core/.github/actions/target` and `iac-opentofu/.github/actions/infra` have no such input: a step uses the runner of its job. Both take either architecture.

```yaml
    with:
      runner: ubuntu-24.04-arm
```

| Value | Runner |
| --- | --- |
| `ubuntu-24.04` | x86-64. The default, the same as before the input existed |
| `ubuntu-24.04-arm` | ARM64, the architecture of the Lambda functions that FlowAxis builds |

Any other value, also an empty one, fails the run before a job starts. The list is closed on purpose: some of these jobs get AWS credentials, and a free label would let a caller send them to a self-hosted machine. Roles, permissions, environments and the trust of AWS are the same on both runners.

A run can mix them, because each workflow has its own input. The runner does not choose the architecture of the artifact: `GOARCH` of `pipeline.yaml` does in Feature, and `lambda-publish.yml` always builds for ARM64.

## What works on ARM

"Run" means that it passed on `ubuntu-24.04-arm` in GitHub Actions. "Parts" means that the steps that depend on the architecture passed there, and the rest needs AWS or an event that a check cannot create.

| Workflow | ARM | Notes |
| --- | --- | --- |
| `core` `feature.yml` | Run in every pull request of `core` | Go with an OCI image, Python with Terraform, static site with OpenTofu |
| `core` `review.yml` | Run in every pull request of `core` | Gitleaks has one binary and SHA-256 for each architecture |
| `core` `release.yml`, `main.yml` | Run once | Simulations of `core` only |
| `core` `target.yml` | Parts | Ran until the branch was refused, as it should be outside `main` and `release/**` |
| `core` `flow.yml` | Parts | Same Python and lock as `target.yml`. The action for the App token is JavaScript |
| `core` `custody.yml` | No | Internal exercise at a reviewed commit, whose Python lock has only x86-64. It has no input |
| `cloud-aws` `lambda-publish.yml`, `site-publish.yml` | Parts | Tests and build ran. The ZIPs of the examples were identical, byte for byte, to those of x86-64 |
| `cloud-aws` `bootstrap-propose.yml`, `roles-propose.yml` | Parts | cfn-lint and cfn-guard ran. cfn-guard has one binary and SHA-256 for each architecture |
| `cloud-aws` `bootstrap-execute.yml`, `roles-execute.yml`, `layer-publish.yml` | Parts | Only Python and the AWS CLI, which the image has |
| `iac-opentofu` `infra.yml` | Run in every pull request of `iac-opentofu` | Needs the hashes below |
| `iac-opentofu` `plan.yml`, `deploy.yml` | Parts | State, lock and saved plan ran against a local S3 emulator. Needs the hashes below |

## Before you change to ARM

- **OpenTofu and Terraform providers.** `.terraform.lock.hcl` needs the hashes of ARM too, or `validate` fails with "does not match any of the checksums recorded in the dependency lock file". Run this once and commit the file:

  ```sh
  tofu providers lock -platform=linux_amd64 -platform=linux_arm64
  ```

- **No Google Chrome.** The ARM image does not have it. The tests of a site that open Chrome, such as Karma with `ChromeHeadless`, need the x86-64 runner. Tests in Node.js work.
- **npm packages with binaries**, such as `esbuild`, need the entry for `linux-arm64` in `package-lock.json`. npm normally writes the entries of every platform.
- **Dockerfile.** An image for another architecture than the runner only builds when its `RUN` steps do not execute binaries of that architecture, as in `examples/aws-ecs/app/Dockerfile`. There is no emulation on either runner. An ARM image with ordinary `RUN` steps builds on the ARM runner.
- **Cache.** The compile cache of Go and the OpenTofu providers have one cache for each architecture. The first run after the change is cold.
- **Cost.** In a private repository GitHub charges 0.005 USD for a minute of the 2-core ARM runner and 0.006 USD for x86-64, [as read on 2026-12-30](https://docs.github.com/en/billing/reference/actions-runner-pricing). Public repositories do not pay for either.
