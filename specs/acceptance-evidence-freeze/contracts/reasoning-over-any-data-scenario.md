# The reasoning-over-any-data scenario

Seam between `ARBORA` and the repositories named below. The medulla side of the seam is `cross-source-competency/contracts/reasoning-over-any-data-scenario.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: medulla MEDULLA-CQ-XSRC-R051
Provider: medulla MEDULLA-CQ-XSRC-R051.1
Provider: medulla MEDULLA-CQ-XSRC-R051.2
Provider: medulla MEDULLA-UNIFIED-DATA-PLANE-R940
Provider: medulla MEDULLA-SDLC-R013
Consumer: arbora ARBORA-ACCEPTANCE-R006.9

## Wire shape

- `ARBORA-ACCEPTANCE-R006.9`: n/a: the test uses existing served operations only. Wire change: no.

## Refusal codes

- `SCENARIO_FIXTURE_DIGEST_MISMATCH`: the SHA-256 of a fixture file under `tests/scenarios/fixtures/reasoning/` differs from the digest recorded for it in `digests.json`, a listed file is missing, or `digests.json` differs from the pinned SHA-256; the scenario fails before any call.

## Authoritative types

- `ARBORA-ACCEPTANCE-R006.9`: `load_fixture_set(root) -> FixtureSet` (`FixtureSet`: `question: dict`, `files: dict[str, bytes]`, `digests: dict[str, str]`), the constant `DIGESTS_SHA256: str` and `verify_digests(fixture_set) -> None` in `tests/scenarios/reasoning_support.py`.

## Test vectors

- `tests/scenarios/test_reasoning_any_data.py::test_reasoning_over_any_data_answers_peanut_recipes_and_explains_the_first_row`.
- The provider tests named in the medulla contract are the shared vectors; each side proves its calls against the same requests and refusal codes.
