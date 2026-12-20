+++
title = "A Docker MCP Toolkit alternative that sandboxes each server"
description = "Docker MCP Toolkit runs MCP servers in containers; cans run them as confined processes with no daemon or VM. How they differ, and when each fits."
filter = ["mcp"]
order = 5
docs = "comparisons/docker/"
related = ["mcp-without-docker", "sandboxed-mcp-servers", "npx-uvx-alternative"]
+++

# A Docker MCP Toolkit alternative that sandboxes each server

[Docker MCP Toolkit](https://docs.docker.com/ai/mcp-catalog-and-toolkit/) runs MCP servers from
Docker's catalog in containers, managed by Docker Desktop, with a gateway in front of them.
Cantainer runs each server as a can: one process on your machine, confined by the operating
system to the files, hosts and variables its label declares.

## How they differ

- **What you need.** The Toolkit needs Docker Desktop (or Docker Engine with the gateway).
  Cantainer is one binary, no daemon; on a Mac it runs natively, without a VM.
- **Isolation.** A container gets its own filesystem, process tree and network, with CPU and
  memory limits. A can runs on the host you have, with only the paths and hosts it was
  granted, and no resource limits.
- **Network.** The Toolkit can block network access for servers. A can's network is none, any
  host, or a list of hosts, set in its label.
- **Permissions.** With a can, the label is part of the signed artifact, and you approve it
  before it runs; a version that asks for more asks again.
- **Catalog.** Docker's catalog is larger. Can Hub lists the cans built from
  [public recipes](https://github.com/cantainer/cans), each reproducible to the same digest.

The [full comparison](https://cantainer.github.io/cantainer/latest/comparisons/docker/) has the
details, tested commands and sources. When you want resource limits, or a server that's only
published as a container image, the Toolkit fits better.

## The MCP servers on Can Hub

<!-- hub:count -->. What each may access:

<!-- hub:table -->

## Try one

<!-- hub:install -->

<!-- hub:example -->
