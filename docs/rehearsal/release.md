# Release rehearsal

This draft follows the open Feature PR. The rehearsal reads its current head and base, finds the input revision in Git and checks the original successful producer and handoff. It has no cloud credentials or write permissions.

## Verification

Require a single raw Lambda ZIP matching the Feature record and the artifact API. Verify the Release receipt includes both PR numbers, both heads, producer, artifact ID and digest. A missing qualification, an expired artifact or any non-documentation commit blocks the simulation. No deployment or tag is requested.
