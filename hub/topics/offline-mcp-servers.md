+++
title = "Offline MCP servers and local AI models, with no network"
description = "MCP servers and local AI models whose label grants no network at all: they can't send your data anywhere, enforced by the operating system."
filter = ["network-none"]
order = 4
docs = "concepts/permissions/"
related = ["sandboxed-mcp-servers", "claude-code-mcp-security", "macos-mcp-servers"]
+++

# Offline MCP servers and local AI models, with no network

Some tools need no network at all: a memory store, a filesystem server, a time server, a
secrets scanner, a small language model. Running them with no network means nothing they read
can leave your machine, even if a dependency tries.

Every can below has a label that grants **no network**. Cantainer enforces it with the operating
system: on Linux the network system calls are refused (seccomp), on macOS the sandbox profile
allows none. It isn't a setting the program could ignore.

## Cans with no network

<!-- hub:count -->, read from each signed can's label when this page was built:

<!-- hub:table -->

## Run one

<!-- hub:install -->

<!-- hub:example -->

No network also means no updates from inside the can: a new version comes as a new can, pinned
and signed, and you pull it with `cant pull` or `canx --refresh`.

## The cans

<!-- hub:cans -->
