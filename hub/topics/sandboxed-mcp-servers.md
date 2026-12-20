+++
title = "Sandboxed MCP servers: a catalog with each one's permissions"
description = "MCP servers that run with only the files, network hosts and environment variables they declare, enforced by the kernel. What each may access."
filter = ["mcp"]
order = 1
docs = "mcp/"
related = ["mcp-without-docker", "claude-code-mcp-security", "offline-mcp-servers"]
+++

# Sandboxed MCP servers: a catalog with each one's permissions

A local MCP server is a program your AI client starts on your machine. Started the usual way,
with `npx -y some-server` or `uvx some-server`, it runs as you: it can read your SSH keys, your
cloud credentials and every project you have, and send them anywhere. So can every package it
depends on.

A **can** runs the same server with a **label**: the files, network hosts and environment
variables it may use. Cantainer has the operating system enforce it (Landlock and seccomp on
Linux, Seatbelt on macOS), so a dependency that tries to read `~/.ssh` or reach another host is
refused, whatever it is written in. You see the label and approve it once; an update that asks
for more asks again.

## What each server may access

<!-- hub:count --> on Can Hub. Each row is the server's published label, read from the signed
can when this page was built:

<!-- hub:table -->

"Only" a list of hosts means the server can't reach any other host, so a token it holds can't be
sent anywhere else. "Receives" lists the environment variables it gets from you: usually its
API key or token.

## Try one

<!-- hub:install -->

<!-- hub:example -->

## What the sandbox doesn't do

- It confines the server process, not what the server does with what it's granted: a GitHub
  token still allows everything it allows on GitHub. Give it a token scoped to the task.
- It doesn't read MCP messages, so it doesn't stop prompt injection through a server's output.
- Remote (HTTP) MCP servers run elsewhere; a can confines only what runs on your machine.

## The servers

<!-- hub:cans -->
