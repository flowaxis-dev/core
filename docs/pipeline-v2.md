# Delivery with `pipeline.yaml` v2

A repository has two GitHub environments, `sandbox` and `prod`, and one workflow. To run it, pick the branch and the action. Nothing else is asked.

| Branch | Environment |
|---|---|
| `release/**` | `sandbox` |
| `main` | `prod` |

| Action | What it does |
|---|---|
| `lambda-deploy` | Tests, builds and publishes the ZIP, then applies the whole infrastructure root with it. |
| `site-deploy` | The same for a [static site](#static-site). |
| `site-rollback` | Returns a static site to the version before the live one, without a build. |
| `terraform-plan` | Shows the plan. Changes nothing. |
| `terraform` | `infra.destroy: false` plans and applies. `infra.destroy: true` plans and destroys. |

There is no approval step. The merge into the branch is the decision, so `infra.destroy: true` reaches `prod` only after a merge into `main`. While it is true, `lambda-deploy`, `site-deploy` and `site-rollback` stop before anything is published and `terraform-plan` says at the top that the next `terraform` destroys.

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

The first deploy of a function must be `lambda-deploy`, and of a site `site-deploy`, because before it there is no ZIP in the state.

## Static site

A site that is only files, such as an Angular application with prerendered pages, is delivered like a function. Copy [`examples/delivery/site-pipeline.yaml`](../examples/delivery/site-pipeline.yaml) and [`examples/delivery/site-workflow.yml`](../examples/delivery/site-workflow.yml) instead of the two files above. The workflow names exact versions, because the tags `v2`, `v3` and `v7` stay at their first version, which has no sites.

| Key | Value |
|---|---|
| `runtime` | `node` and `24.24.0` |
| `build.working-directory` | Directory with `package.json` and `package-lock.json` |
| `build.output` | Directory that `npm run build` creates, such as `dist/mfe-luxor/browser` |
| `test` | `coverage: false`. The script `test` of `package.json` is required and always runs. |
| `artifact.type` | `zip` |
| `deployment.service` | `static-site` |
| `aws.<environment>.static-site.name` | The `app` of [`modules/static-site`](https://github.com/flowaxis-dev/iac-opentofu#deliver-a-static-site). Up to 30 lowercase letters, digits and hyphens. |
| `aws.<environment>.static-site.build-env` | Optional. Variables for `npm run build` in this environment, such as `PUBLIC_SITE_URL` for the sitemap and canonical addresses. |

Neither the bucket nor the distribution is in the file: the root creates both and tells the workflow in its output `site`. The build runs `npm ci` without install scripts, from the lockfile and the public registry only. [`runtime-node`](https://github.com/flowaxis-dev/runtime-node) has the rules. Needs `bootstrap` `v8.4`, `cloud-aws` `v7.1` and `iac-opentofu` `v3.4`.

`build-env` takes only names `PUBLIC_*`, at most 20, with text of up to 1,024 printable characters. `npm ci` and `npm run test` do not get them. The values end up in files that anyone can read, so never put a secret there. Each environment builds its own ZIP, so other values give another SHA-256. Feature builds with the values of `sandbox`, or of `prod` while the sandbox is off. Needs `core` `v2.5` and `cloud-aws` `v7.2`, and the caller passes the output `build-env` of `target.yml` to `site-publish.yml`, as in the example.

## A root without a function or a site

The actions `terraform-plan` and `terraform` read only `aws` and `infra`, so they also deliver a root that is only infrastructure. Keep `deployment.service: lambda`, write the name of the application in `lambda.function-name`, and do not declare the variable `artifact` in the root. The name is then only a label. See [A root without a function](https://github.com/flowaxis-dev/iac-opentofu#a-root-without-a-function).

## State and registry

`<Prefix>-tofu-state-<account>-<region>` holds two files per repository:

| Key | Content |
|---|---|
| `repository_id:<ID>.json` | The encrypted state. Only the repository itself reaches it. |
| `repository_id:<ID>.resources.json` | Address, type, ID, ARN and name of what the repository created. Others can read it and only the repository writes it. |

Before each change, a step of the FlowAxis workflow compares the plan with the registries of the others and refuses what is not its own. The caller cannot skip it. `iac-opentofu` describes the step, and `bootstrap` describes the IAM locks and what they do not cover.

## Status

Not run in a real account. AWS documents the subject as a policy variable, and that is the first thing to confirm, with an empty bucket. Do not migrate any state before that.
