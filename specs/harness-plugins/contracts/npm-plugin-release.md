# Contract: npm publication of the harness plugin packages

Provider: pipelines PIPE-RELEASE-R033
Consumer: arbora ARBORA-HARNESS-PLUGINS-R018
Consumer: arbora ARBORA-HARNESS-PLUGINS-R018.2

The arbora release calls the pipelines npm workflow once per plugin package. The workflow publishes with provenance. Arbora holds no publish script and no token.

## Wire shape

Input to the reusable workflow `npm_pipeline.yml`, one call per package:

```yaml
with:
  package-dir: dist/plugins/claude-code   # the directory written by `arbora plugin package`
  package-name: "@knuckles-team/arbora-plugin-claude-code"
  version: "<arbora release version>"
```

The package directory holds `package.json` with `name`, `version` and `arbora.bundleDigest`, plus the rendered tree. The second call uses `dist/plugins/opencode` and `@knuckles-team/arbora-plugin-opencode`.

## Refusal codes

- A package whose `version` differs from the release tag is refused by the workflow before publish.
- A package directory that fails the bundle validator of `ARBORA-HARNESS-PLUGINS-R001.7` is never passed to the workflow.
- A package that already exists at that version is refused by the registry; the workflow fails and publishes nothing.

## Authoritative types

- Provider: pipelines `.github/workflows/npm_pipeline.yml` (`PIPE-RELEASE-R033`).
- Consumer: arbora `arbora/harness_plugins/cli.py::package_command` and the arbora release workflow.

## Test vectors

- Consumer: `tests/harness_plugins/test_package.py::test_package_holds_the_tree_version_and_digest_only` (planned).
- Consumer: `tests/harness_plugins/test_release_workflow.py::test_release_builds_and_publishes_both_plugin_packages` (planned).
- Provider: the pipelines npm workflow tests in the pipelines repository.
