# Door skills

Seam between `ARBORA-HARNESS-PLUGINS` and the content packages that own the always-on skills. Owner rows: `ARBORA-HARNESS-PLUGINS-R022`, `R022.1` and `R024` in this repository; `US-CONTENT-R007` in universal-skills and `SCION-CONNECTOR-BUILDER-R045` in scion-sdk. The repository of each skill is named in `arbora/core/always_on.toml`.

Provider: universal-skills US-CONTENT-R007
Provider: scion-sdk SCION-CONNECTOR-BUILDER-R045
Consumer: arbora ARBORA-HARNESS-PLUGINS-R022.1

## Wire shape

The declaration `always_on.toml` lists `[[skill]]` entries with `group` (`use`, `build`, `research` or `develop`), `name`, `repository` and `why`. Each named skill is one folder `<name>/SKILL.md` in the `skills/` directory of an installed content package, and exists in exactly one repository: the owner named in the entry. `using-arbora` and `agent-builder` are arbora's own. Each frontmatter carries `name` equal to the folder name, at most 64 characters of lowercase letters, digits and hyphens, and a one-line `description` of at most 1024 characters that also says when not to load the skill. Harness-specific keys appear only under `metadata`. The composer reads the folders through the SDK content convention and copies them unchanged. The `session-handoff` skill is not always on; the harness commands `handoff` and `resume` and `using-arbora` carry the workstream path.

## Refusal codes

- `SKILL_UNKNOWN`: a declared skill folder is absent from every installed content package; the composer refuses the bundle.
- `LAYER_REMOVES_ENTRY`, `LAYER_LOOSENS_POLICY`, `LAYER_MALFORMED`: a layer switches off a required group, switches a group back on, or names an unknown group.

## Authoritative types

- `arbora/core/always_on.toml`: the declaration.
- `arbora/core/always_on.py`: its parser.

## Test vectors

- `tests/harness_plugins/test_always_on.py::test_declaration_has_four_groups_and_every_skill_resolves`.
- `tests/harness_plugins/test_always_on.py::test_set_cost_stays_in_budget_and_each_description_says_when_not_to_load`.
