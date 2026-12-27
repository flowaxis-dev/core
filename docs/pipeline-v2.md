# Delivery with `pipeline.yaml` v2

A repository has two GitHub environments, `sandbox` and `prod`, and one workflow. To run it, pick the branch and the action. Nothing else is asked.

| Branch | Environment |
|---|---|
| `release/**` | `sandbox` |
| `main` | `prod` |

| Action | What it does |
|---|---|
| `lambda-deploy` | Tests, builds and publishes the ZIP, then applies the whole infrastructure root with it. |
| `terraform-plan` | Shows the plan. Changes nothing. |
| `terraform` | `infra.destroy: false` plans and applies. `infra.destroy: true` plans and destroys. |

There is no approval step. The merge into the branch is the decision, so `infra.destroy: true` reaches `prod` only after a merge into `main`. While it is true, `lambda-deploy` stops before publishing and `terraform-plan` says at the top that the next `terraform` destroys.

Copy [`examples/delivery/pipeline.yaml`](../examples/delivery/pipeline.yaml), [`examples/delivery/workflow.yml`](../examples/delivery/workflow.yml) and [`examples/delivery/release-flow.yml`](../examples/delivery/release-flow.yml).

The last one opens the pull requests from `feature/**` to `release/X.Y.Z` and from there to `main`, and creates the tag `vX.Y.Z` with its GitHub Release after the merge into `main`. People only merge. With `aws.sandbox` off, the pull request goes straight to `main` and there is no release or tag. The tag marks the merged version and does not deploy it: `prod` still changes only when someone runs an action from `main`. See [release flow](../README.md#release-flow).

To hear about new versions of these workflows, copy [`examples/delivery/dependabot.yml`](../examples/delivery/dependabot.yml) to `.github/dependabot.yml`. See [Dependabot](../README.md#dependabot).

## What changes from v1

- `schema: v2`. A `v1` file stays valid for `feature.yml`, and only `target.yml` requires `v2`.
- `aws.hom` is called `aws.sandbox`.
- `roles` is gone. The roles, state and buckets of the account come from `aws.prefix`, the prefix of the `<Prefix>-access` stack of `flowaxis-dev/bootstrap`.
- `infra.destroy` is new, optional and false by default.
- `sandbox` and `prod` must use different accounts.

Use `core` at `v2` for `feature.yml` too, because `v1` does not know this schema.

## Setup of a repository

1. **Create the environments** `sandbox`, limited to `release/**`, and `prod`, limited to `main`. Put the secret `TOFU_ENCRYPTION_PASSPHRASE` in each, with at least 32 characters, and `TOFU_INPUTS` if the root has private variables. Keep a copy of the passphrase outside GitHub.
2. **Ask GitHub for the subject by repository ID.** AWS keeps only the subject of the token in the session, so this is what separates the state and the resources of one repository from another:

   ```sh
   gh api -X PUT repos/<org>/<repo>/actions/oidc/customization/sub \
     -F use_default=false -f 'include_claim_keys[]=repository_id'
   gh api repos/<org>/<repo> --jq .id
   ```

   Every OIDC trust that expects `repo:<org>/<repo>:...` from this repository stops working from that moment. Do it only in application repositories: the one that manages `<Prefix>-access` keeps the default.
3. **Remove `roles`** and set `aws.prefix`, `schema: v2` and `sandbox`.
4. **If the repository already delivers**, follow [Migrate to v8](https://github.com/flowaxis-dev/bootstrap/blob/main/cfn/README.md#migrate-to-v8) for the state before the first run. Wait for the confirmation described in [Status](#status) before you copy any state.

The first deploy of a function must be `lambda-deploy`, because before it there is no ZIP in the state.

## State and registry

`<Prefix>-tofu-state-<account>-<region>` holds two files per repository:

| Key | Content |
|---|---|
| `repository_id:<ID>.json` | The encrypted state. Only the repository itself reaches it. |
| `repository_id:<ID>.resources.json` | Address, type, ID, ARN and name of what the repository created. Others can read it and only the repository writes it. |

Before each change, a step of the FlowAxis workflow compares the plan with the registries of the others and refuses what is not its own. The caller cannot skip it. `iac-opentofu` describes the step, and `bootstrap` describes the IAM locks and what they do not cover.

## Status

Not run in a real account. AWS documents the subject as a policy variable, and that is the first thing to confirm, with an empty bucket. Do not migrate any state before that.
