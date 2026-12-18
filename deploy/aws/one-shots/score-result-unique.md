# One result per score run

Last verified: 2026-12-18

After tryout keys, apply [score-result-unique.sql](score-result-unique.sql)
(`20261218_0001_result_per_run`) before rolling the API and worker.
The index permits one result per tenant and run. A rescore uses a new run.
The build briefly blocks writes to `score_results` while reads continue.
The lock timeout is 5 seconds and the statement timeout is 60 seconds.
A duplicate, wrong revision or timeout aborts the transaction. Stop the roll
and investigate the failure. The migration never selects a winning result.

[score-result-unique-reverse.sql](score-result-unique-reverse.sql) drops
only this index and restores the tryout keys revision. Both directions
preserve all scores.
