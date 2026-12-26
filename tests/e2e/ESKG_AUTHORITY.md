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
