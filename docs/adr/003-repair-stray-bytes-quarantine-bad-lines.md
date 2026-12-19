# 003. Repair stray bytes, set aside malformed lines, cap both

**Context.** The first full run failed on the 2020 Part D drug file: one line among 25 million contained a byte that is
not valid UTF-8, and Latin-1 was not a fit either. Failing the whole year for one byte is wrong; silently dropping or
guessing is worse.

**Decision.** When a file has valid non-ASCII UTF-8 elsewhere, invalid bytes are replaced with U+FFFD and the
manifest records `utf-8 (repaired N bytes)`. Files with no valid non-ASCII UTF-8 are read as Latin-1. Lines that do
not parse (column count, quoting) are written to `_rejects/` with line number, error and raw text. More than 100
repaired bytes or rejected lines, or more than one per million rows, fails the run.

**Consequences.** Every row is either landed, or visible in a rejects file with a reason. The cap means a genuinely
broken release still stops the pipeline.
