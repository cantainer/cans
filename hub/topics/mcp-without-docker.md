+++
title = "Sandbox MCP servers without Docker"
description = "Sandbox MCP servers without Docker, a daemon or a VM: each confined by the kernel to the files and hosts it declares, on Linux and macOS."
filter = ["mcp"]
order = 2
docs = "comparisons/docker/"
related = ["sandboxed-mcp-servers", "docker-mcp-toolkit-alternative", "macos-mcp-servers"]
+++

# Sandbox MCP servers without Docker

Running an MCP server in a container keeps it away from your files, but it brings a container
runtime: on Linux a daemon, and on a Mac or Windows a virtual machine (Docker Desktop). Each
server then starts a container when your client launches it.

A can takes another route. It's the server with its own libraries, and Cantainer starts it as an
ordinary process on your machine, confined by the operating system to what its label declares:

- **No daemon, no VM, no root.** `cant` sets up the sandbox and runs the program; on a Mac,
  natively, with macOS's own sandbox.
- **The permissions travel with the server.** The label is part of the signed can, shown to you
  before the first run. With a container, whoever writes the `docker run` line decides the mounts
  and network.
- **Network by host.** A server may be limited to the hosts it needs (`api.github.com`), not
  only on or off.
- **A pinned, signed server.** A can is pinned to a digest on the first pull and its signature is
  checked on every pull.

## Install and run one

<!-- hub:install -->

<!-- hub:example -->

## What you give up

Containers do things a can doesn't: CPU and memory limits, a separate process tree and network
namespace for every server, and any image from any registry. A can confines one program on the
host you have; it doesn't give it a different userland. The
[full comparison](https://cantainer.github.io/cantainer/latest/comparisons/docker/) covers both,
tested side by side.

Cantainer runs on Linux 6.2 or later, and experimentally on macOS 14 or later on Apple silicon.
It hasn't had a security audit.

## MCP servers you can run this way

<!-- hub:count -->, each with its label on its page:

<!-- hub:cans -->
