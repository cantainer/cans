+++
title = "A sandboxed alternative to npx and uvx for MCP servers"
description = "npx and uvx run MCP servers with all your rights. canx runs them pinned, signed and confined to what they declare. The same server, both ways."
filter = ["mcp"]
order = 6
docs = "comparisons/npx-uvx/"
related = ["sandboxed-mcp-servers", "claude-code-mcp-security", "mcp-without-docker"]
+++

# A sandboxed alternative to npx and uvx for MCP servers

Most MCP setup instructions say `npx -y some-server` or `uvx some-server`. Both fetch the package
the registry resolves at that moment and run it as you, with everything you can read and reach.
uvx isolates a tool's Python dependencies from your project, which is not a sandbox.

`canx` is the same idea, a command that fetches and runs a server, with three differences:

- **Pinned.** The first run pins the can to a digest; later runs use exactly that, offline.
- **Signed.** Every pull checks the can's signature against a trust policy, with no flag to skip
  it.
- **Confined.** The server gets only what its label declares, and you approve the label once.

## The same server, both ways

```sh
# with all your rights
claude mcp add --transport stdio memory -- npx -y @modelcontextprotocol/server-memory

# confined to its label
cant approve server-memory
claude mcp add --transport stdio memory -- canx server-memory
```

## Install

<!-- hub:install -->

You can also get `canx` itself through npm or PyPI (`npx -y -p @cantainer/canx cant install`,
`uvx --from canx cant install`).

## The trade-off

npx and uvx run any package on npm or PyPI today. canx runs what has been built as a can: the
<!-- hub:count --> on Can Hub, or your own, from a short recipe. The
[full comparison](https://cantainer.github.io/cantainer/latest/comparisons/npx-uvx/) shows
what each can read and reach, tested.

<!-- hub:table -->
