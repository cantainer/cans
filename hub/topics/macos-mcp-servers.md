+++
title = "Sandboxed MCP servers on macOS"
description = "Run MCP servers on a Mac confined to the files and hosts they declare, natively with macOS's own sandbox: no Docker, no VM. Apple silicon, macOS 14+."
filter = ["mcp", "platform:darwin/arm64"]
order = 7
docs = "getting-started/macos/"
related = ["mcp-without-docker", "claude-code-mcp-security", "offline-mcp-servers"]
+++

# Sandboxed MCP servers on macOS

On a Mac, Cantainer runs each MCP server natively under macOS's own sandbox (Seatbelt): `cant`
turns the can's label into a sandbox profile and applies it before the server starts. There's no
Docker and no virtual machine. The server gets its label's files, hosts and variables, and every
macOS service it isn't granted is closed to it too.

macOS support is **experimental**: macOS 14 or later, on Apple silicon only.

## Install

<!-- hub:install -->

## Add a server

<!-- hub:example -->

Claude Desktop, VS Code and other clients start `canx` the same way; each can's page has their
configuration.

## Servers built for macOS

<!-- hub:count -->, each signed in the same build as its Linux versions, with its own scan
reports for macOS:

<!-- hub:table -->

## What's different from Linux

- A can started from inside another can keeps the outer sandbox: macOS can't narrow a sandbox
  further.
- Host lists are enforced through `cant`'s proxy on your machine's loopback while the server runs.
- Apple has deprecated the sandbox interface `cant` uses, without a replacement (Chromium,
  Firefox and Nix use it too); a macOS release could change it.

[Cantainer on a Mac](https://cantainer.github.io/cantainer/latest/getting-started/macos/) has
the rest.

<!-- hub:cans -->
