# 013. A sorted lookup table to find one prescriber

**Context.** `mart_prescriber_year` (5.1 million prescriber-years) is sorted by year, specialty and state so that
peer-group queries read only a few row groups. A load test on the real serving database showed the cost of that
choice for the other access path: finding one prescriber by pseudonym scanned the whole table (about 50 ms alone),
and a prescriber's page, peer distribution and search all did it. With 20 concurrent reviewers on one worker the
95th percentile for those pages was 1.4 to 1.9 seconds.

**Options.** An ART index on `prescriber_id` would make the point lookup fast but not the prefix search, and on 5
million strings it costs memory a 512 MB instance does not have to spare. Re-sorting the big table by prescriber
would make peer queries slow instead.

**Decision.** A narrow `mart_prescriber_lookup` (pseudonym, year, specialty, state, risk score) sorted by pseudonym.
DuckDB's zone maps on the sorted column skip almost every row group for an equality or prefix filter. The API looks
the prescriber up there, then reads their full rows from `mart_prescriber_year` by peer group, which uses that
table's own sort. `mart_prescriber_drug` is sorted by prescriber for the same reason. The API falls back to the old
queries when it is pointed at a serving build without the lookup table, so code and data can deploy in either order.

**Consequences.** The serving file grows by about 60 MB (576 to 637 MB). On the real data, one worker:

| | Before | After |
|:--|--:|--:|
| p95, 1 client | 200 ms | 24 ms |
| p95, 20 clients | 1,567 ms | 344 ms |
| Throughput, 20 clients | 37 requests/s | 107 requests/s |

A test checks that the lookup path returns exactly the rows a full scan would.
