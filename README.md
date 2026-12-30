# FlowAxis Core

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
CI uses a hashed CPython 3.12 wheel lock for Linux x86-64 and ARM64.
Check an offline Go package with `python tools/validate_zip.py sample.zip --arch arm64` on Python 3.11+.

## Feature preview

See [Feature integration](docs/feature.md) for the three tested fixtures, pinned tool revisions, result gates and read-only promotion preview. Start with the Lambda example. Internal references use the immutable major tag `v1` (the v1.0.0 commit). No authenticated deployment is available.

## Delivery simulation

The [F5 integration test](docs/delivery-simulation.md) exercises synthetic OIDC, publication, saved-plan approval, apply, Lambda promotion and rollback in a read-only PR job that consumes Go Feature evidence. It grants no cloud access.

## Release and Main

[Promotion simulation](docs/promotion-simulation.md) covers both HOM modes, reuse of the verified Lambda ZIP, simulated production readback and immutable in-memory tags. The two workflow entrypoints are Core PR checks only.

## Governance

See [v1 compatibility, merge review and provenance](docs/governance.md) and [pilot prerequisites](docs/pilot-readiness.md). The immutable major reference is `v1`; later changes ship as a new major.

Delivery validation belongs to the consumer repository owner. Each consumer runs Feature, Release and Main from its own `pipeline.yaml`: build, tests, artifact validation and IaC validation run on that repository's candidate. Core no longer keeps a push rehearsal that reuses its own original Lambda ZIP across protected branches or PR revisions.

## Target helper

> **Not tested in AWS.** The separation by `repository_id:<ID>` is documented by AWS and was only modelled offline here. Do not migrate any state to the new key before confirming, in a real account, that a repository reaches its own key and is refused on the key of another.

`.github/workflows/target.yml` reads the caller's `pipeline.yaml` with `schema: v2` and one action, `lambda-deploy`, `terraform-plan` or `terraform`. The branch decides the environment: `main` is `prod` and `release/**` is `sandbox`. It returns the account, region, prefix, function and operation for the `cloud-aws` and `iac-opentofu` workflows. It has no credentials. Lambda with OpenTofu only. When `sandbox` is disabled it returns `enabled=false` and no target, so the dependent jobs are skipped. See [delivery with `pipeline.yaml` v2](docs/pipeline-v2.md) for the setup, the example and the migration.

The action `.github/actions/target` does the same as a step of a job that the caller already has, which saves one billed job on a private repository. See [target as a step](docs/pipeline-v2.md#target-as-a-step).

## Runner

The reusable workflows run on `ubuntu-24.04` and take `runner: ubuntu-24.04-arm`. See [what works on ARM and what to check first](docs/runners.md).

## Release flow

`feature/**` to `release/X.Y.Z` to `main` to the tag `vX.Y.Z`. People only merge. `.github/workflows/flow.yml` does the rest. Copy [`examples/delivery/release-flow.yml`](examples/delivery/release-flow.yml) to `.github/workflows/`.

| What happens | What the flow does |
| --- | --- |
| The push that creates `feature/**`, `feat/**`, `dev/**`, `fix/**`, `fix`, `chore/**` or `claude/**` | Opens the pull request into the open release, and creates that release when there is none |
| The same with `aws.sandbox` off in `pipeline.yaml` | Opens the pull request into `main`, with no release and no tag |
| Pull request from one of these branches into `main`, with an active sandbox | Changes its base to the open release |
| Push to `release/X.Y.Z`, which includes the merge of a feature | Opens the pull request into `main`, titled `release: vX.Y.Z` |
| Pull request of Dependabot into `main` | Changes its base to the open release, unless `aws.sandbox` is off |
| Merge of `release/X.Y.Z` into `main` | Creates the tag `vX.Y.Z` on the merge commit and publishes its GitHub Release |

- Later pushes to a working branch start no runner, so a private repository does not pay a minute for each of them. A branch that was created without commits, or that is used again after its pull request was merged, gets no pull request by itself: open it by hand, into `main` or into the release, or pass `every-push: true` to `flow.yml` to run on every push as before.
- The open release is the lowest `release/X.Y.Z` that is newer than the latest tag. Without one, the flow creates it from `main`: the next minor version, or the next patch for a fix. After `v1.1.0` that is `release/1.2.0` or `release/1.1.1`. For another version, such as a new major, create the branch yourself first.
- The flow reads `pipeline.yaml` from the pushed branch. A repository without the file always uses a release and keeps its pull requests as they are. With an invalid file the run fails and creates nothing.
- A branch that already has an open pull request keeps it. If the flow opened one into the release and a person then opens another into `main`, the flow closes its own and points the other at the release.
- An urgent fix joins the open release. To deliver it first, create by hand a release lower than the open one and newer than the latest tag.
- A merged pull request titled `release: vA.B.C` or `release: vN` uses that version for the tag instead of the name of the branch.
- The tag run fails, and changes nothing, when the version exists on another commit or is not newer than the latest tag.

### Draft release

Every merge into `release/X.Y.Z` updates the open pull request into `main`, and the checks of your repository run again. In a private repository those minutes are billed. With `draft-release: true`, since `v3.1.0`, the flow opens that pull request as a draft, and your checks can wait until it is ready. The default is `false`, which changes nothing.

First change the workflow that checks your pull requests, then pass the input in `release-flow.yml`:

```yaml
on:
  pull_request:
    branches: [main, 'release/**']
    # ready_for_review is not in the default list. Without it the checks never start for the finished release.
    types: [opened, synchronize, reopened, ready_for_review]
jobs:
  quality:
    if: ${{ !github.event.pull_request.draft }}
    # ...
  # The check that the ruleset requires, such as flowaxis-merge. It runs in a draft too, and fails there.
  merge-gate:
    needs: [quality]
    if: always()
    permissions: {}
    runs-on: ubuntu-24.04
    timeout-minutes: 2
    steps:
      - env:
          RESULT: ${{ needs.quality.result }}
        run: test "$RESULT" = success
```

```yaml
    with:
      app-client-id: ${{ vars.FLOW_APP_CLIENT_ID }}
      draft-release: true
```

When the release is complete, a person clicks Ready for review. The checks run on the last commit, and then the pull request is merged as before, by hand or by auto-merge that a person enables after that click. The tag and the Release do not change.

- Do not put the draft condition on the required check itself. GitHub counts a skipped job as a success, so right after the click it could let the merge pass before the checks start. The gate above costs one short job for each merge into the release. A repository that requires no check can leave it out.
- The flow never marks the pull request as ready and never turns it back into a draft. After the click, each new merge into the release runs the checks again. To pause them, choose Convert to draft.
- A person must make the click. The same change made with `GITHUB_TOKEN` starts no workflow.
- A pull request that is already open stays as it is, and the ones into the release never open as a draft.
- GitHub Free has no drafts in private repositories. There the flow opens a normal pull request, says so in the run, and the checks run as before.

### GitHub Release

The Release has the notes that GitHub generates since the version before. An existing Release is never changed. If the tag was created and the Release was not, the run fails: run the job again.

A repository with an access stack passes the path of its template to `flow.yml`. When that file differs from the version before, the Release says so in the title and in a box at the top. Nothing touches AWS.

```yaml
    with:
      access-template: cfn/access/bootstrap-access.yaml
```

### Dependabot

Copy [`examples/delivery/dependabot.yml`](examples/delivery/dependabot.yml) to `.github/dependabot.yml`. Its pull requests show the notes of each Release, including the box about the manual UPDATE.

- `review.yml` and `feature.yml` accept `dependabot/**` only when Dependabot itself opened the pull request in the same repository. Every other rule stays, so it still goes through a release.
- Dependabot always opens into `main`, where these checks fail while the sandbox is active. The flow then changes the base. GitHub does not start checks for that change: close the pull request and open it again to run them against the release.
- Runs that Dependabot starts do not read the secrets of Actions. Save `FLOW_APP_PRIVATE_KEY` as a Dependabot secret too, or the flow fails on its pull requests.

### GitHub App

Required since `v3.0.0`. The App opens and redirects the pull requests, so their checks start without a click on Approve workflows to run. It replaces the secret `FLOW_TOKEN`, and there is no fallback: without the App the `pull-request` job fails, says what is missing and opens nothing. The tag and the Release do not use the App.

1. In the organization or in your account, open Settings, Developer settings, GitHub Apps, New GitHub App. Turn the webhook off. Under repository permissions choose Contents: Read-only and Pull requests: Read and write. Keep it installable only on this account, unless one App serves several organizations: then choose Any account.
2. Copy the Client ID and generate a private key, which downloads a `.pem` file.
3. Install the App on the repositories that use the flow, in each organization.
4. Save the Client ID as the Actions variable `FLOW_APP_CLIENT_ID` and the whole content of the `.pem` as the Actions secret `FLOW_APP_PRIVATE_KEY`. For Dependabot, save the key as a Dependabot secret with the same name.

Organization variables and secrets do not reach private repositories on GitHub Free. There, save both in each repository. One App for several organizations is less work, but its key opens pull requests in all of them. With one App for each organization, a leaked key reaches only that one.

Each run creates a token for its own repository only. It expires in one hour and is revoked when the job ends. The release branch is still created by `GITHUB_TOKEN`, because a branch created by the App would start the workflows that listen to `release/**`.

To migrate, configure the App first. Then copy `release-flow.yml` again: it has other permissions, the input `app-client-id` and the new secret. A caller that still passes `FLOW_TOKEN` is refused by GitHub, because the secret no longer exists.

The workflow does not merge, does not enable auto-merge, does not move or delete tags and does not check out code of the caller. To make tags permanent, add a ruleset for `v*` that blocks updates and deletions.

If a ruleset requires status checks on `release/*`, select "Do not require status checks on creation", or the flow may not be able to create the branch. You can enable auto-merge on a pull request yourself. Do not let a workflow enable it with `GITHUB_TOKEN`: that merge starts no workflow, so the version gets no tag.
