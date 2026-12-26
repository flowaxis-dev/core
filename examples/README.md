# Feature consumers

delivery contains the `pipeline.yaml` v2 and the workflow of a repository that delivers a Lambda. It has no application code. See [pipeline v2](../docs/pipeline-v2.md).

aws-lambda contains a Go Lambda handler, its tests, a module checksum file and provider-free OpenTofu. aws-ecs exercises the fixed Docker build with a small Go HTTP server. Both have synthetic configuration and no cloud resources.

Run go test -mod=readonly ./... under the chosen app directory with Go 1.27.5. From Core run python -m unittest discover -s tests after installing requirements-validation.txt. See [Feature](../docs/feature.md) for the merge-candidate matrix.
