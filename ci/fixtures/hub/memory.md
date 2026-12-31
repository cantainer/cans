---
title: "memory: @modelcontextprotocol/server-memory, sandboxed MCP server"
description: "MCP knowledge-graph memory server (stdio). Sandboxed: no network, writes files. Run it with canx memory."
jsonld: "{\"@context\": \"https://schema.org\", \"@graph\": [{\"@type\": \"SoftwareApplication\", \"name\": \"memory\", \"description\": \"MCP knowledge-graph memory server (stdio)\", \"softwareVersion\": \"2.2.3\", \"applicationCategory\": \"DeveloperApplication\", \"operatingSystem\": \"Linux\", \"url\": \"https://cantainer.pages.dev/cans/memory/\", \"downloadUrl\": \"https://github.com/cantainer/cans/pkgs/container/memory\", \"isAccessibleForFree\": true, \"offers\": {\"@type\": \"Offer\", \"price\": \"0\", \"priceCurrency\": \"USD\"}, \"publisher\": {\"@type\": \"Organization\", \"name\": \"Cantainer\", \"url\": \"https://cantainer.github.io/cantainer/\"}, \"isBasedOn\": \"https://github.com/modelcontextprotocol/servers\", \"datePublished\": \"2026-12-15\"}, {\"@type\": \"BreadcrumbList\", \"itemListElement\": [{\"@type\": \"ListItem\", \"position\": 1, \"name\": \"Can Hub\", \"item\": \"https://cantainer.pages.dev/cans/\"}, {\"@type\": \"ListItem\", \"position\": 2, \"name\": \"MCP servers\", \"item\": \"https://cantainer.pages.dev/cans/category/mcp-server/\"}, {\"@type\": \"ListItem\", \"position\": 3, \"name\": \"memory\", \"item\": \"https://cantainer.pages.dev/cans/memory/\"}]}]}"
hide:
  - navigation
  - toc
---

<div class="hub-head">
<span class="hub-icon hub-icon-large" aria-hidden="true"></span>
<div>
<h1 id="memory">memory</h1>
<p class="hub-facts"><span class="hub-version">2&#46;2&#46;3</span> · <span class="hub-signed" title="Signed by https&#58;//github&#46;com/cantainer/cans/&#46;github/workflows/build&#46;yml@refs/heads/main">Signed by cantainer/cans</span> · <a href="./../category/mcp&#45;server/">MCP servers</a> · <time datetime="2026&#45;12&#45;15T10&#58;00&#58;00Z" data-verb="Released">Released 2026&#45;12&#45;15</time></p>
<p class="hub-head-description">MCP knowledge&#45;graph memory server &#40;stdio&#41;</p>
<p class="hub-badges"><span class="hub-badge hub-platform" title="linux/amd64">Linux x86&#45;64</span> <span class="hub-badge hub-platform" title="linux/arm64">Linux arm64</span></p>
</div>
</div>
<nav class="hub-tabs" aria-label="memory"><a href="./" aria-current="page">Overview</a><a href="./tags/">Tags</a><a href="./supply-chain/">Supply chain</a></nav>

<div class="hub-columns" markdown>

<div class="hub-main" markdown>

**Runs** [@modelcontextprotocol/server&#45;memory](https://www.npmjs.com/package/@modelcontextprotocol/server-memory) 2&#46;2&#46;3 (npm) · [modelcontextprotocol/servers](https://github.com/modelcontextprotocol/servers) on GitHub

## What it can access

<table class="hub-access"><thead><tr><th scope="col">Access</th><th scope="col">Scope</th><th scope="col">Details</th></tr></thead><tbody>
<tr><th scope="row">Files it reads</th><td><span class="hub-state hub-state-none">none</span></td><td>Reads none of your files</td></tr>
<tr><th scope="row">Files it writes</th><td><span class="hub-state hub-state-scoped">limited</span></td><td>Reads and writes &#126;/&#46;local/share/mcp&#45;memory</td></tr>
<tr><th scope="row">Network</th><td><span class="hub-state hub-state-none">none</span></td><td>No network</td></tr>
<tr><th scope="row">Environment variables</th><td><span class="hub-state hub-state-none">none</span></td><td>Receives none of your variables</td></tr>
<tr><th scope="row">Other programs</th><td><span class="hub-state hub-state-none">none</span></td><td>Runs no other programs</td></tr>
</tbody></table>

Anything else is refused: by the kernel on Linux (Landlock and seccomp), by macOS's own sandbox (Seatbelt) on a Mac.

<details class="hub-label" markdown="1"><summary>Its label, as <code>cant approve</code> shows it</summary>

- `!` read and write &#126;/&#46;local/share/mcp&#45;memory
- no network
- `!` environment&#58; HOME

`!` marks what deserves a second look.

</details>

## Run it

Approve its label once, in a terminal:

```sh
cant approve memory:2.2.3
```

Then add it to your MCP client:

=== "Claude Code"

    In a terminal:

    ```sh
    claude mcp add --transport stdio memory -- canx memory:2.2.3
    ```

=== "Claude Desktop"

    In `claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/`, Linux: `~/.config/Claude/`), then quit and reopen Claude Desktop:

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

=== "VS Code"

    For GitHub Copilot, in `.mcp.json` at the workspace root, or `~/.copilot/mcp-config.json`:

    ```json
    {
      "mcpServers": {
        "memory": {
          "type": "stdio",
          "command": "canx",
          "args": [
            "memory:2.2.3"
          ]
        }
      }
    }
    ```

=== "Codex CLI"

    In a terminal, or the same in `~/.codex/config.toml`:

    ```sh
    codex mcp add memory -- canx memory:2.2.3

    # ~/.codex/config.toml
    [mcp_servers.memory]
    command = "canx"
    args = ["memory:2.2.3"]
    ```

=== "Other clients"

    Clients that take an `mcpServers` block:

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


Checked 2026&#45;12&#45;16: started from this configuration on Linux x86&#45;64, it answered and listed 9 tools.

More in [MCP servers](https://cantainer.github.io/cantainer/latest/mcp/) in the documentation.

Arguments after the name go to the program. New to cans? [Install Cantainer](https://cantainer.github.io/cantainer/latest/getting-started/install/).

`ghcr.io/cantainer/memory@sha256:0000000000000000000000000000000000000000000000000000000000000000` pins 2&#46;2&#46;3 on every platform; [all versions and tags](tags/).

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
| gitleaks 8&#46;30&#46;1 | Linux x86&#45;64 | none | 2026&#45;12&#45;16T09&#58;40&#58;02Z |
| osv&#45;scanner 2&#46;3&#46;1 | Linux x86&#45;64 | 2 warning | 2026&#45;12&#45;16T09&#58;41&#58;00Z |
| OMG Security | Linux x86&#45;64 | incomplete, so not clean (1 can&#39;t be looked up by version&#58; node 24&#46;12&#46;0 &#40;pkg&#58;generic/node@24&#46;12&#46;0&#41;); found: none | 2026&#45;12&#45;16T09&#58;41&#58;00Z |

## Tested

Before publishing, the build starts it and calls: `create_entities`, `search_nodes`.

<details class="hub-badges-box" markdown="1"><summary>Add a badge to your README</summary>

<p class="hub-badge-preview"><img src="badge.svg" alt="cantainer: sandboxed 2&#46;2&#46;3"> <img src="badge-network.svg" alt="network: none"></p>

They say only what this page does: the version and whether it has network. They aren't a review of the program, and they're updated each time the hub is rebuilt.

**Markdown**

```markdown
[![Sandboxed with Cantainer](https://cantainer.github.io/cans/memory/badge.svg)](https://cantainer.github.io/cans/memory/)
[![Network](https://cantainer.github.io/cans/memory/badge-network.svg)](https://cantainer.github.io/cans/memory/)
```

**HTML**

```html
<a href="https://cantainer.github.io/cans/memory/"><img alt="Sandboxed with Cantainer" src="https://cantainer.github.io/cans/memory/badge.svg"></a>
<a href="https://cantainer.github.io/cans/memory/"><img alt="Network" src="https://cantainer.github.io/cans/memory/badge-network.svg"></a>
```

**A section for the upstream project's README**, if its maintainers want one (the can is built from their release by cantainer/cans, not published by them):

````markdown
### Run it sandboxed

[![Sandboxed with Cantainer](https://cantainer.github.io/cans/memory/badge.svg)](https://cantainer.github.io/cans/memory/)

[Cantainer](https://cantainer.github.io/cantainer/latest/) runs this program with only the files, network hosts and environment variables its label declares (Linux, and macOS on Apple silicon):

```sh
cant approve memory
claude mcp add --transport stdio memory -- canx memory
```

The can is built from this project's release by [cantainer/cans](https://github.com/cantainer/cans) and signed by that build; it isn't published by this project. [What it may access](https://cantainer.github.io/cans/memory/).
````

**shields.io**, if your README's other badges come from there:

```text
https://img.shields.io/endpoint?url=https%3A%2F%2Fcantainer.github.io%2Fcans%2Fmemory%2Fshields.json
```

</details>

</div>

<aside class="hub-rail" markdown>

**Run this can**

```sh
canx memory
```

Approve its label first, once, in a terminal:

```sh
cant approve memory
```

**Claude Code**

```sh
claude mcp add --transport stdio memory -- canx memory
```

[Other MCP clients](#run-it)

Pin it: [2 versions](tags/)

</aside>

</div>

---

<p class="hub-build"><a href="https&#58;//github&#46;com/cantainer/cans/blob/7ea945c/recipes/memory/Canfile">Recipe</a> · <a href="../index.json">Catalog entry</a> · Generated 2026&#45;12&#45;16T12&#58;00&#58;00Z</p>
