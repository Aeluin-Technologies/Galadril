# Event visibility and revocation protocol

Run `//tests/e2e:eskg_authority_test` on the isolated BuildBuddy Docker runner.
The existing Compose fixture provisions synthetic accounts, Gateway, PostgreSQL
with the Vision schema and SpiceDB. Use only its disposable endpoints.

1. Remove bootstrap administration. Two ordinary members read the same two
   events. A separate tenant has its own event with the same ID and timestamp
   as the upcoming restricted row and a distinct payload.
2. Record explicit search, top one, the first structured page including its
   opaque cursor, and continuation. Insert a newer event readable by only one
   local member, then correct its payload. The authorized witness must see
   both versions. Require identical selected GraphQL data for the other
   member and foreign tenant across hidden changes.
3. Grant, revoke and restore the local reader edge. Verify fully consistent
   SpiceDB decisions and immediately repeat authenticated reads. Replay the
   original cursor after revocation. Revoke a pending result between pages
   and require the remaining visible row on continuation. Fail on transport
   or GraphQL errors, missing revisions or indeterminate permissions.
4. Report changed response fields by stage. Keep the top-one and cursor
   comparisons blocking even when all larger reads agree.
5. Return an entity state before the visible events. Revoke only its reader
   edge and require a restart on the existing cursor. A fresh query must
   still reach the next event. Restore the grant and replay the cursor.

SQL changes only the synthetic input history. The test qualifies the existing
Gateway event projection, including its limit and continuation behavior. It
assumes a cursor remains usable when a pending row loses access and the
previously returned prefix remains visible. A withdrawn state in that prefix
invalidates the continuation. Correction APIs, USI adapters,
production deployment, timing equivalence and arbitrary histories remain
outside this test.

## Search snapshot and limits

Gateway reads each participating source once per request, in a single
PostgreSQL statement. The transaction ends before live permission checks,
which can need the same pool. A denied insertion during these checks cannot
displace a row within that source. Only public source descriptors participate
in event text matching and appear in the response.

The external page remains capped at 50 hits. At most 1,024 candidates across
all sources can be checked, including replay of the visible prefix. One extra
row witnesses overflow. If the requested page or its permitted lookahead
cannot be decided within that budget, Gateway rejects the request without
returning partial results or a cursor. For a page size of one and two readable
events A and B, 1,022 preceding denials leave room for A and the lookahead B.
With 1,023 denials the page fails, while explicit top-one still returns A.

The cap bounds rows, not their byte size. Exhaustion can affect availability.
Separate sources and requests do not share a snapshot. These checks do not
serialize revocation with publication across services.

## A private Amarth result after an input changes

Request `//tests/e2e:investigation_lineage_test` explicitly on a fresh
BuildBuddy Docker executor. The test uses the same service fixture and
the [active investigation contract](../../platform/amarth/src/amarth/knowledge/ACTIVE.md).
All eight events are fixture-owned data. The reader is a member without
tenant administration. A method check sees the terminal result only.
The lineage check compares the expected dependencies with current
Gateway event projections for this reader. The base, terms and answer
have distinct event types. Optional answers are excluded from baseline
and catalogue requests even if other rows disappear.

| Change with terminal rights intact | Required observation |
| --- | --- |
| Remove access to an unrelated event | Identical result without a second purchase |
| Remove access to the sensor source, its intermediate transformation, or the catalogue source separately | Only that input is absent. The whole retained trace is refused |
| Restore each grant | The previous handle stays invalid. A new analysis recovers the original trace |
| Correct the source while preserving its identifier and the terminal payload | A visible but changed digest invalidates the trace without buying another answer |

The binary instrument has stipulated rates 1/4 and 3/4, equal prior masses
and cost 1/100. A positive response must produce probability 3/4 on the
second world. Four fresh analyses consume exactly four readings. The
displayed probabilities are contract fixtures, without empirical calibration.
The fixture declares the lineage. Direct SQL seeds and corrects events,
while inspection uses authenticated Gateway requests. Both actions here
are private to the same reader. No external transfer, journal publication,
or distributed atomicity is exercised. A service error does not count
as successful revocation.
