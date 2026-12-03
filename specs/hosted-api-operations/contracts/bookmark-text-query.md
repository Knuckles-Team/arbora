# Contract — bookmark search and export by text query

Provider: arbora ARBORA-OPS-R979
Consumer: arbora ARBORA-OPS-R979
Provider: medulla MEDULLA-MEDIA-VOCAB-R001.102.5
Consumer: overstory OVERSTORY-APPS-R036.2
Consumer: overstory OVERSTORY-APPS-R036.3
Consumer: overstory OVERSTORY-APPS-R036.6
Consumer: overstory OVERSTORY-APPS-R001.6

## Wire shape

- `bookmarks.search` and `bookmarks.export` take exactly one of `query_embedding` and `query_text` (1 to 2000 characters, no control character).
- Arbora forwards `query_text` as the `BookmarkSemanticSearch` request field of the same name; the engine embeds it with the model of the index binding and answers `binding.embedder {model_id, dimension}` unchanged.

## Refusal codes

- `PARAMS_INVALID` for both or neither query field.
- `UNAVAILABLE` naming `BookmarkSemanticSearchRequest.query_text` while the pinned engine lacks it; engine refusals pass through.

## Authoritative types

The engine's `BookmarkSemanticSearch` request and answer.

## Test vectors

`tests/api/test_bookmarks_served.py::test_text_query_is_forwarded_and_exclusive_with_the_embedding`.
