# Compare semantic versions

**Given** two versions `MAJOR.MINOR.PATCH`, each optionally followed by `-` and a pre-release tag (for example `1.10.0` or `2.0.0-rc.1`),
**When** `compare_versions(a, b)` is called,
**Then** it returns -1, 0 or 1 as `a` is lower than, equal to or higher than `b`, comparing MAJOR, MINOR and PATCH as numbers from left to right (`1.10.0` is higher than `1.9.0`), and, when those are equal, a version with a pre-release tag is lower than the same version without one (`1.0.0-rc.1` is lower than `1.0.0`).
