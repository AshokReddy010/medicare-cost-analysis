# 007. Oracle migration proven by checksum reconciliation

**Context.** Moving reference data from a legacy database into a lakehouse is common and risky: rows get lost or
changed in casts, and nobody notices until a report is wrong.

**Decision.** Provider reference data lives in Oracle (`RX_LEGACY`: normalised tables, soft deletes,
`LAST_UPDATED_TS`). A read-only login extracts changed rows by watermark inside one read-only transaction and records
Oracle's own row count, distinct keys, active rows and an order-independent checksum (sum of the first 32 bits of MD5
of each row). After applying each extract, silver recomputes the same four numbers with the same definition
(`legacy/schema.py`); any difference fails the run. Changes feed an SCD Type 2 history.

**Consequences.** "Nothing was lost" is a comparison of numbers, not a belief. The checksum definition has a unit test
proving Spark and Oracle semantics agree (NULL vs empty string, encoding, hex case).
