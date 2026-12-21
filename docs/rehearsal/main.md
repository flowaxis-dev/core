# Main rehearsal

This draft follows the open Release rehearsal. Its receiver verifies the current stack and requires a successful Release check for the same Feature head, source run and artifact. The download always comes directly from the Feature producer.

## Verification

Compare the ZIP digest after download and verify the simulated publisher returns the original bytes. The simulated tag exists in memory only. Any stale upstream receipt, input drift or candidate mismatch stops the run. No merge, tag publication or real cloud operation is part of this draft.
