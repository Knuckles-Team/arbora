# Seam: recommendation reaches an order only through the proposal door

Provider: medulla MEDULLA-FINANCE-PRIMITIVES-R015.1.1
Consumer: arbora ARBORA-DATA-MARKET-R007.8

## Wire shape

Every recommendation source (a decision-engine recommendation, a recurring DCA plan `ARBORA-DATA-MARKET-R006`, an automated trading loop) enters the order path only as a staged proposal: arbora's `market.order.stage` calls the engine's `FinanceOrderProposal.Stage` (`MEDULLA-FINANCE-PRIMITIVES-R015.1.1`). No path places an order directly from a recommendation; the human confirmation receipt (`ARBORA-OPS-R070`) stays between stage and placement.

## Refusal codes

The venue connector door carries `ORDER_CONFIRMATION_REQUIRED` without a receipt (the emerald-exchange door); the admission boundary refuses without the staged proposal. The outlet row itself adds no new code.

## Authoritative types

The proposal snapshot is `MEDULLA-FINANCE-PRIMITIVES-R015.1`'s immutable snapshot; the stage and confirm operations are `ARBORA-DATA-MARKET-R007.7`'s `OpSpec`s.

## Test vectors

`tests/api/test_recommendation_order_outlet.py::test_no_order_path_bypasses_the_stage_door` proves the outlet; `tests/api/test_order_confirmation.py::test_stage_confirm_promote` proves the door (bound to `ARBORA-DATA-MARKET-R007.7`).
