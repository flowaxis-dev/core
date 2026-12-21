# ADR 0002 — Offline adapter contract

The root pipeline.yaml declares the application and target. Core validates the document and selects exactly one static adapter per axis. Configuration never grants authority. The initial executable target is Go on Linux, Lambda ZIP and OpenTofu. Other accepted shapes are syntax previews.

## Go

Replace the draft build.flags with build.parameters. Build accepts -trimpath and the single argument "-ldflags=-w -s". Tests accept -v and ./... and must cover all packages. The adapter owns output, coverage and JSON destinations. Pass separate argv elements. Keep build GOARCH out of native tests. Default to app, Linux amd64, CGO disabled, bootstrap for Lambda, and native go test ./... for tests. Validate resolved directories inside app before execution.

Scripts are mutually exclusive with parameters. This validator parses scripts as data only. The pinned runtime executes scripts in a network-disabled container on a disposable runner. Require bounded time, verified build output and independent mandatory native tests. Never run consumer code in an authenticated publisher.

## Evidence and authority

Return revision, tree, run and attempt, repository and artifact IDs, SHA-256, architecture, tool versions, config and lock digests and exact adapter revisions. Verify trusted workflow origin before reuse. Requalify changed content. The single-file ZIP check limits compressed input to 50 MiB and expanded data to 250 MiB. It checks basic ELF metadata and CRC. It cannot establish provenance or Lambda behavior.

Use existing roles for publish, plan, apply and deploy per environment. Keep administration separate. Disabled HOM has no account, credentials or operations. Feature has no cloud identity. Use separate artifact and state stores. Bind approval to one saved plan and its context, expire it and reject drift or replay. The optional bootstrap module follows the MVP.
