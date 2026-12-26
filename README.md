# Arbora

<p align="center">
  <img src="docs/assets/brands/arbora-logo-v1.png" alt="Arbora logo" width="176">
</p>

<p align="center">
  <strong>The process the operator runs to open the Knuckles agent platform.</strong><br>
  <sub>MCP · REST · A2A · identity policy · fleet supervision · hosted interfaces</sub>
</p>

<p align="center">

[![PyPI - Version](https://img.shields.io/pypi/v/arbora)](https://pypi.org/project/arbora/)
[![Build](https://github.com/Knuckles-Team/arbora/actions/workflows/release.yml/badge.svg)](https://github.com/Knuckles-Team/arbora/actions/workflows/release.yml)
[![Documentation](https://github.com/Knuckles-Team/arbora/actions/workflows/pages.yml/badge.svg)](https://knuckles-team.github.io/arbora/)
[![MCP Server](https://badge.mcpx.dev?type=server "MCP Server")](https://github.com/Knuckles-Team/arbora)
[![GitHub Repo stars](https://img.shields.io/github/stars/Knuckles-Team/arbora)](https://github.com/Knuckles-Team/arbora/stargazers)
[![GitHub forks](https://img.shields.io/github/forks/Knuckles-Team/arbora)](https://github.com/Knuckles-Team/arbora/forks)
[![GitHub contributors](https://img.shields.io/github/contributors/Knuckles-Team/arbora)](https://github.com/Knuckles-Team/arbora/graphs/contributors)
[![GitHub license](https://img.shields.io/github/license/Knuckles-Team/arbora)](LICENSE)
[![GitHub last commit (by committer)](https://img.shields.io/github/last-commit/Knuckles-Team/arbora)](https://github.com/Knuckles-Team/arbora/commits/main)
[![GitHub pull requests](https://img.shields.io/github/issues-pr/Knuckles-Team/arbora)](https://github.com/Knuckles-Team/arbora/pulls)
[![GitHub closed pull requests](https://img.shields.io/github/issues-pr-closed/Knuckles-Team/arbora)](https://github.com/Knuckles-Team/arbora/pulls?q=is%3Apr+is%3Aclosed)
[![GitHub issues](https://img.shields.io/github/issues/Knuckles-Team/arbora)](https://github.com/Knuckles-Team/arbora/issues)
[![GitHub top language](https://img.shields.io/github/languages/top/Knuckles-Team/arbora)](https://github.com/Knuckles-Team/arbora)
[![GitHub language count](https://img.shields.io/github/languages/count/Knuckles-Team/arbora)](https://github.com/Knuckles-Team/arbora)
[![GitHub repo size](https://img.shields.io/github/repo-size/Knuckles-Team/arbora)](https://github.com/Knuckles-Team/arbora)
[![GitHub repo file count (file type)](https://img.shields.io/github/directory-file-count/Knuckles-Team/arbora)](https://github.com/Knuckles-Team/arbora)
[![PyPI - Downloads](https://img.shields.io/pypi/dd/arbora)](https://pypi.org/project/arbora/)
[![PyPI - License](https://img.shields.io/pypi/l/arbora)](https://pypi.org/project/arbora/)
[![PyPI - Wheel](https://img.shields.io/pypi/wheel/arbora)](https://pypi.org/project/arbora/)
[![PyPI - Implementation](https://img.shields.io/pypi/implementation/arbora)](https://pypi.org/project/arbora/)

</p>

<p align="center">
  <a href="https://knuckles-team.github.io/arbora/">Documentation</a> ·
  <a href="https://knuckles-team.github.io/arbora/capabilities/">Capabilities</a> ·
  <a href="https://knuckles-team.github.io/arbora/interfaces/">Interfaces</a> ·
  <a href="https://knuckles-team.github.io/arbora/status/">Status</a>
</p>

<!-- video:start -->
<!-- video:end -->

## Overview

Run Arbora when an MCP client, HTTP application, A2A peer, or hosted interface
needs one authenticated way into the platform. One serving lifecycle composes
the same application services across transports, applies identity and tenant
policy, and keeps tool discovery tied to the live fleet catalog.

Arbora is the platform edge and composition root. It is not the agent harness,
the durable database, a connector implementation, or the browser UI.

## Key Capabilities

- Serve local MCP over `stdio` and authenticated MCP over streamable HTTP.
- Project the same governed operations through REST and A2A.
- Discover, admit, supervise, and route the MCP connector fleet.
- Apply identity, tenant, action-policy, idempotency, and provenance controls.
- Host Overstory and coordinate terminal, desktop, messaging, and attended
  browser capabilities.
- Generate deployment configuration and report live readiness through `/health`.
- Runs of agents that work with programs: the model writes a short program, and it calls
  the tools under the rights and approvals of the person. Arbora does not store and offer
  such programs for later runs yet.

## Documentation

Start with the **[visual platform guide](https://knuckles-team.github.io/arbora/)**,
then use the task-oriented references:

- [Start Arbora](https://knuckles-team.github.io/arbora/get-started/)
- [Review capabilities](https://knuckles-team.github.io/arbora/capabilities/)
- [Choose an interface](https://knuckles-team.github.io/arbora/interfaces/)
- [Understand the architecture](https://knuckles-team.github.io/arbora/architecture/)
- [Check live status](https://knuckles-team.github.io/arbora/status/)
- [Configure a deployment](https://knuckles-team.github.io/arbora/deployment/)

## Architecture

| Layer | Authority | Relationship to Arbora |
|---|---|---|
| [Overstory](https://knuckles-team.github.io/overstory/) | Browser experience and local interaction state | Arbora hosts it and supplies governed application routes. |
| Tuig | Terminal and headless interaction | Uses the governed Arbora REST interface. |
| Axil | Desktop GUI | Uses the governed Arbora gateway for its primary panels. |
| Messaging channels | Chat and voice entrypoints | Arbora hosts and supervises them; Meristem holds no adapters or routing. |
| **Arbora** | MCP, REST, A2A, identity policy, fleet supervision | The running process and public door. |
| [Meristem](https://knuckles-team.github.io/meristem/) | In-run execution harness | Applies decisions it receives from Arbora. Holds no store and serves no MCP, API, or A2A. |
| [Medulla](https://knuckles-team.github.io/medulla/) | Durable graph, SQL, RDF, vector, time, reasoning, and provenance | Arbora uses a hand-written client tested on round-trip vectors. One engine, no synced second database. |
| [Scion SDK](https://knuckles-team.github.io/scion-sdk/) | Connector contracts and transports | Arbora admits and routes SDK-based connector services. External stores stay connector sources, read as virtual graphs. |

The boundary is deliberate: Arbora authenticates, composes, routes,
supervises, and projects. Each sibling remains the source of truth for its own
domain.

[![Knuckles platform runtime architecture](https://raw.githubusercontent.com/Knuckles-Team/medulla/main/docs/assets/runtime-architecture.svg)](https://knuckles-team.github.io/architecture/#node=arbora)

[Explore the live architecture](https://knuckles-team.github.io/architecture/#node=arbora)

## Quick Start

Requires Python 3.12–3.14 and [`uv`](https://docs.astral.sh/uv/). Install the
bundled runtime and generate the local profile:

```bash
uv tool install --compile-bytecode "arbora[overstory]"
setup-config generate --profile tiny
setup-config doctor --profile tiny
```

The doctor command is the first observable result: it reports whether the local
profile and required authorities are ready before a listener starts.
`setup-config reference` prints every option. To change one, edit the generated
`config.json` and restart. MCP clients can start the local transport directly:

```bash
arbora --transport stdio
```

The examples below are checked against the code on every change:

```deployment-example
profile: tiny
transport: stdio
argv: arbora --transport stdio
probe: mcp-initialize
```

```deployment-example
profile: tiny
transport: streamable-http
argv: arbora --transport streamable-http --host 127.0.0.1 --port 18765 --auth-type none
probe: mcp-initialize
```

Network deployments use the identity, TLS, and authorization settings in the
[deployment guide](https://knuckles-team.github.io/arbora/deployment/).

## Contributing

Issues and pull requests are welcome. Read [AGENTS.md](AGENTS.md) for source
boundaries and quality gates. Report vulnerabilities through
[GitHub Security Advisories](https://github.com/Knuckles-Team/arbora/security/advisories/new).

### Development

Run `scripts/bootstrap.sh`, then follow [CONTRIBUTING.md](CONTRIBUTING.md)
for the hooks, tests, and branch and pull-request flow.

## License

Arbora is released under the [MIT License](LICENSE).
