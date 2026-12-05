# Research notes

## Class key and ledger rows name the real projection module

The market item lives in `arbora/api/domain/finance/read_models.py` as `MarketItem`
(there is no `MarketItemV1` and no `arbora/finance/read_models.py`). The rows
`ARBORA-DATA-MARKET-R009.8` and `ARBORA-DATA-MARKET-R009.9` named the older
spelling; they now name the module and type that exist. `class_key` is added to
the list filter only, because `markets.search` has a closed filter set in
`ARBORA-DATA-MARKET-R003.1`.
