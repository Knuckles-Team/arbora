# ARBORA-BUILTIN — Data model

The catalog is package data (`arbora/builtin_agents/catalog.json`) loaded into
frozen records by `arbora/builtin_agents/catalog.py`. No new engine type, table
or ontology class is added; library entries are built from the records with the
`DefaultAgentDefinition.item()` shape.

## catalog.json

Top level: `catalog_version` (string), `agents` (array), `forge_templates`
(array).

### agents[] — one `BuiltinAgentSpec`

| Field | Type | Rule |
|---|---|---|
| `agent_id` | str | kebab-case `^[a-z][a-z0-9-]{1,63}$`, unique, the name a run passes as `metadata.agent_name` |
| `tier` | int | 1 (core) or 2 (domain); tier 3 lives in `forge_templates` |
| `role` | str | non-empty one-line role |
| `mission` | str | non-empty outcome statement |
| `prompt` | str | `builtin-<agent_id>`, the prompt-document stem |
| `requires` | list[str] | non-empty; each in the allowed capability set |
| `triggers` | list[str] | non-empty; when the agent works |
| `guardrails` | list[str] | non-empty; refusal and approval rules |
| `evidence` | list[str] | non-empty; public directory provenance (bot, rank, installs) |

### forge_templates[] — one `ForgeTemplate`

| Field | Type | Rule |
|---|---|---|
| `template_id` | str | kebab-case, unique |
| `name` | str | non-empty |
| `domain` | str | non-empty |
| `mission` | str | non-empty |
| `starter` | str | non-empty opening directive for the forge agent |
| `requires` | list[str] | same allowed capability set |
| `source` | object | `bot` (str, non-empty), `rank` (int ≥ 1), `installs` (int ≥ 0) |

## Validation rules (import time, `load_catalog`)

1. Unknown top-level keys refuse.
2. Ids must be unique within and across `agents` and `forge_templates`.
3. `tier` must be 1 or 2 for agents; counts are data, not schema.
4. Every agent's `prompt` stem must exist as `arbora/prompts/<prompt>.json` on
   disk, with a non-empty `instructions.core_directive`.
5. Every `requires` entry must be in `ALLOWED_REQUIRES`.
6. Any violation raises `CatalogError` naming the record; the host fails closed.

## Library entry mapping (`shipped_library.py`)

`shipped_agents()` in `arbora/builtin_agents/content.py` gives each agent with the bytes of
its parts: prompt, model profile, tools, skill and ontology. `shipped_library.py` builds the
drafts of the parts, the entry that pins each part by its digest, and the card. The same
functions build the drafts for the publication and for the comparison before a run.
