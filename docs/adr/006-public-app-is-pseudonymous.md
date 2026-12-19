# 006. The public app is an analyst view under salted pseudonyms

**Context.** Part D data names every prescriber, and it is public. A public website ranking named doctors as "risky"
could harm people who have legitimate reasons to be unusual. The NPI registry is public, so a plain hash of an NPI is
trivially reversible.

**Decision.** The public export replaces the NPI with `RX-` + 10 hex characters of SHA-256(secret salt + NPI). The salt
is generated once and kept in the private volume. City is dropped, and any specialty × state × year group under 11 is
suppressed (CMS's own small-cell rule). Names and NPIs stay in Unity Catalog behind the investigator role, enforced by
column masks and a row filter (`spark/governance.py`).

**Consequences.** The demo shows the full method without publishing a list of named doctors. A recruiter sees the
governance working rather than reading about it.
