---
title: "memory"
description: "memory: MCP knowledge-graph memory server (stdio)"
hide:
  - navigation
---

# memory

MCP knowledge&#45;graph memory server &#40;stdio&#41;

**Version** 2&#46;2&#46;3 · **Category** [MCP servers](../category/mcp-server/) · **Upstream** [https&#58;//github&#46;com/modelcontextprotocol/servers](https://github.com/modelcontextprotocol/servers) · **Built from** npm @modelcontextprotocol/server&#45;memory 2&#46;2&#46;3

## What it can do

Its label, in the words `cant` uses when it asks you to approve it:

- **read and write &#126;/&#46;local/share/mcp&#45;memory** (notable)
- no network
- **environment&#58; HOME** (notable)

Anything else is refused: by the kernel on Linux (Landlock and seccomp), by macOS's own sandbox (Seatbelt) on a Mac.

## Run it

Approve its label once, in a terminal:

```sh
cant approve memory:2.2.3
```

Then add it to your MCP client. **Claude Code:**

```sh
claude mcp add --transport stdio memory -- canx memory:2.2.3
```

**Clients that take an `mcpServers` block:**

```json
{
  "mcpServers": {
    "memory": {
      "command": "canx",
      "args": [
        "memory:2.2.3"
      ]
    }
  }
}
```

**VS Code:** add a server with **Command (stdio)** and enter `canx memory:2.2.3`.

See [MCP servers](https://cantainer.github.io/cantainer/latest/mcp/) in the documentation.

Arguments after the name go to the program. New to cans? [Install Cantainer](https://cantainer.github.io/cantainer/latest/getting-started/install/).

## Versions

| Version | Platform | Digest | Built |
|---|---|---|---|
| 2&#46;2&#46;3 | linux/amd64 | `sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa` | 2026&#45;12&#45;16T09&#58;12&#58;00Z |
| 2&#46;2&#46;3 | linux/arm64 | `sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb` | 2026&#45;12&#45;16T09&#58;12&#58;00Z |

`ghcr.io/cantainer/memory@sha256:0000000000000000000000000000000000000000000000000000000000000000` pins every platform at once.

Earlier versions:

- 2&#46;2&#46;1: `sha256:1111111111111111111111111111111111111111111111111111111111111111`

Tags: `2` → 2&#46;2&#46;3, `2.2` → 2&#46;2&#46;3, `latest` → 2&#46;2&#46;3

## Trust

Signed by this repository's build workflow, keyless (Sigstore): `https://github.com/cantainer/cans/.github/workflows/build.yml@refs/heads/main`.
`cant` trusts exactly that signer for `ghcr.io/cantainer/*`, and `cant pull` refuses a can it didn't sign.
What this page says, `cant pull` checks again on your machine; `cant inspect` shows it.

## Licenses and contents

412 files, 61,234,567 bytes; 97 packages, 94 with a known license.

| License | Packages |
|---|---|
| MIT | 88 |
| ISC | 6 |

## Reports

Scanned by the build, signed by it, and pulled with the can (`cant scan --list`).

| Scanner | Platform | Results | Scanned |
|---|---|---|---|
| gitleaks 8&#46;30&#46;1 | linux/amd64 | none | 2026&#45;12&#45;16T09&#58;40&#58;02Z |
| osv&#45;scanner 2&#46;3&#46;1 | linux/amd64 | 2 warning | 2026&#45;12&#45;16T09&#58;41&#58;00Z |

## Tested

Before publishing, the build starts it and calls: `create_entities`, `search_nodes`.

---

[Recipe](https://github.com/cantainer/cans/blob/7ea945c/recipes/memory/Canfile) · [Catalog entry](../index.json) · Generated 2026&#45;12&#45;16T12&#58;00&#58;00Z
