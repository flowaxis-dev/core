# ADR 0001 — Container build for ECS and EC2

Status: accepted design; Feature job in review. Date: 2026-12-17.

ECS and EC2 use OCI images built from `app/Dockerfile` with build context `app/`. No custom path, recursive lookup or fallback. The core owns the Docker job inside the reusable Feature preview, mandatory on Feature when the destination is ECS or EC2. It must actually build the image without AWS credentials, build secrets or publication, on a disposable runner. Missing, escaping or invalid Dockerfile, failed build or unexpected skipped job blocks the PR. Architecture must match the destination. A successful build is not a runtime smoke test.

Release with HOM enabled and Main publish verified images by immutable digest via the cloud adapter. Release with HOM disabled does not publish or deploy. Lambda ZIP is unaffected. Private registry base images and runtime smoke tests require separate qualification.
