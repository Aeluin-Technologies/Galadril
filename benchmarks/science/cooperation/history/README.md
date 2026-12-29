# Historical reliability peer

The test-only executable `//benchmarks/science/cooperation/history:audit` reads a single LF-terminated TSV row with the left and right mismatch counts. Each count is a canonical decimal integer from 0 to 32. The fixture assumes separate 32-record pre-outcome audits supplied by a trusted synthetic generator. It cannot verify independence or calibration. Do not feed assignment truth, outcomes, arm labels or cohort identifiers to this peer.

The pair shares one visibility domain within an isolated process. At phenomenon time 1, each audit is a distinct observation backed by its own source, acquisition activity and evidence. The following aligned times are synthetic microseconds.

| Revision | Recorded | Published | Payload |
| --- | ---: | ---: | --- |
| 1 | 2 | 3 | Supplied counts |
| 2 | 4 | 5 | Replacement canary with 32 left and 0 right errors |
| 3 | 6 | 7 | Both observations withdrawn |

The benchmark query uses the historical publication cut at origin 3 for instant 1. The peer must retrieve the original counts despite later revisions. A pending replacement or withdrawal at the requested origin withholds both values. Synthetic access decisions cover historical and current obligations, including consumed predecessors. One denied side aborts the entire response. Neither a partial pair nor an earlier superseded value may be substituted.

Success returns the two counts and a lowercase SHA-256 digest separated by tabs, ending in LF. The digest covers ASCII `galadril/audit/v1`, a zero byte, the shared exact publication revision as a big-endian unsigned 64-bit integer, ASCII `left`, zero, the left count as one byte, ASCII `right`, zero and the right count as one byte. Revision 1 with 3 and 31 errors gives `f6c999baee6e4fc3dea592999c0973b51d5499adf6cd166d8ae666953bd34159`. Equal audit states have equal digests across runs. Bind the independent environment and pairing metadata in the outer manifest.

This peer measures historical selection under a controlled host. A flat control with the same counts should carry identical scientific information. A gain over a control deprived of those counts cannot establish a scientific benefit from the journal representation alone. The fixture uses no external authorities, persistent store or real-world credentials. The digest provides reproducibility only. Keep the executable outside deployed services.

Use the BuildBuddy target `//benchmarks/science/cooperation/history:audit_test` for the canonical frame, temporal, denial and substitution controls.
