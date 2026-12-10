# Seam: skill rows with domain and tags

Provider: medulla MEDULLA-TYPED-PACKS-R821
Consumer: arbora ARBORA-FLEET-R098

## Wire shape

The `skill_graphs` catalog kind lists skills through the engine's served fleet catalog list operation and keeps the rows whose `skill_type` is `graph`. Each skill row carries `domain` (a string or null) and `tags` (a list of strings, possibly empty), taken from the skill's validated SKILL.md front matter. Arbora pages and shows the rows; it stores no skill and guesses no missing value.

## Refusal codes

None new. The engine list operation keeps its existing refusals, and the catalog page passes them through unchanged.

## Authoritative types

The engine's `FleetSkillRow` (medulla `crates/medulla-catalog-types/src/fleet_catalog/row.rs`); arbora's `KIND_SPECS` entry and row model in `arbora/gateway/registry_models.py`.

## Test vectors

The consumer vector is the planned test of `ARBORA-FLEET-R098` in `test-spec.md`; the provider vector is the planned test of `MEDULLA-TYPED-PACKS-R821` in medulla's `test-spec.md`.
