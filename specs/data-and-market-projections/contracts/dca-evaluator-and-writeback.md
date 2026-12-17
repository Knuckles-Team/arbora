# Seam: DCA evaluator and governed writeback

Provider: medulla MEDULLA-FINANCE-PRIMITIVES-R007.1
Provider: scion-sdk SCION-GOVERNED-WRITEBACK-R001
Consumer: arbora ARBORA-DATA-MARKET-R006

## Wire shape

The recurring DCA loop calls the medulla DCA evaluator (`MEDULLA-FINANCE-PRIMITIVES-R007.1`) through the strategy route for proposal sizing and holds no formula of its own. A live-mode write-back travels the governed writeback path (`SCION-GOVERNED-WRITEBACK-R001`) through a write-back lease, so a venue write carries its governance record. Paper mode submits through the one existing paper order handler only.

## Refusal codes

`SCOPE_REQUIRED`, `UNAVAILABLE`, `INVALID_ARGUMENT` and `SUBJECT_ACCESS_DENIED` on the arbora side; the write-back path carries the governed-writeback refusals of `SCION-GOVERNED-WRITEBACK-R001`.

## Authoritative types

`DCAPlan` (`arbora/api/domain/finance/dca.py`), the proposal key `build_dca_proposal_key`, and the claim receipt (`ARBORA-DATA-MARKET-R001.1`, kind `dca_proposal`) are arbora's; the sizing output is the engine evaluator's.

## Test vectors

`tests/finance/test_dca_served.py::test_replay_and_clock_drift_yield_one_proposal_and_missed_is_reported` proves the loop; the governed writeback path proves its lease in the scion-sdk suite.
