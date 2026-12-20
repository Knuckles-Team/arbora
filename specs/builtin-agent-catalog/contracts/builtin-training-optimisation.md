# Seam: built-in agent training through the optimisation job

Provider: medulla MEDULLA-DECISION-ENGINE-R810
Consumer: arbora ARBORA-BUILTIN-R007

## Wire shape

The training loop runs a built-in agent through the eval harness (`arbora/evals/`) and the engine's program and prompt optimisation job (`MEDULLA-DECISION-ENGINE-R810`, op `AnalyticsJob` with `JobKind::ProgramOptimize`). The eval scores are the job's inputs; the job's prompt revision lands as the built-in's served prompt document (`ARBORA-BUILTIN-R004`) only through the normal catalog cut (`ARBORA-BUILTIN-R001`). arbora never writes a prompt revision outside the job.

## Refusal codes

No new code on this seam: the catalog validation refuses a malformed entry (`ARBORA-BUILTIN-R001`), and the job refuses under the engine's own job codes. A training run that bypasses the loop is not a training run.

## Authoritative types

The prompt revision is the engine job's output type; the served prompt document is `ARBORA-BUILTIN-R004`'s; the catalog is `ARBORA-BUILTIN-R001`'s validated data; the infrastructure agent entry is `ARBORA-BUILTIN-R006`'s.

## Test vectors

`tests/evals/test_builtin_training_loop.py::test_a_training_run_lands_the_prompt_revision_through_the_loop` proves the loop; `tests/builtin_agents/test_catalog.py::test_the_home_infra_agent_is_a_catalog_entry_with_a_served_prompt` proves the catalog-side entry.
