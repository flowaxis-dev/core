# Engineering checkpoint

## 2026-12-19 · Candidate pipeline contract and Go ZIP validation

Initial integration targets `release/0.1.0` from `feature/offline-foundation`.
See the [pull request and checks](https://github.com/flowaxis-dev/core/pulls?q=is%3Apr+head%3Afeature%2Foffline-foundation) for the exact head and merge candidate. Local scope only. No release or cloud qualification.

24 unit tests plus Lambda and ECS CLI validation.

Next step — Wire normalized parameters and artifact evidence into Feature. Qualify Docker and promotion gates before Release and Main.

## 2026-12-19 · F3 and F4

[PR #1](https://github.com/flowaxis-dev/core/pull/1) runs a read-only Feature matrix on the candidate merge. See [Feature](feature.md) for boundaries and pin updates. The fixtures cover native Go tests, Linux arm64 packaging, ZIP checks, an independent Buildx job for OCI, backend-free validation and a promotion preview. The previous local-only checkpoint is historical.

Core helpers d89fafe2, runtime-go 226376aa and iac-opentofu 72a85950. Run the full suite when changing these. Next qualify provenance and provider policy before any downstream reuse. No artifact publication, AWS validation or real PR creation by Feature.

[First matrix run](https://github.com/flowaxis-dev/core/actions/runs/50474246033) at 2cf3f273 passed 12 jobs and skipped only Lambda Docker. Both previews selected reuse for release/0.1.0. Check the PR for the current head after documentation and permissions tests.
