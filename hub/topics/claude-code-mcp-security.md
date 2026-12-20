+++
title = "Claude Code MCP security: sandboxing local servers"
description = "Limit what Claude Code's local MCP servers can read and reach: run each as a can, approve its label, and keep tokens to the hosts they belong to."
filter = ["mcp"]
order = 3
docs = "mcp/"
related = ["sandboxed-mcp-servers", "offline-mcp-servers", "npx-uvx-alternative"]
+++

# Claude Code MCP security: sandboxing local servers

Claude Code starts each local (stdio) MCP server you add as a process on your machine, with your
rights. Claude Code's own permission settings decide which tools Claude may call; they don't
limit what the server process itself can read or reach while it runs. A server, or any package
it depends on, can read your files and connect anywhere.

Running the server as a can adds that limit: the operating system holds the process to its
label (files, hosts, environment variables), whatever Claude asks it to do.

## Add a sandboxed server

Approve the can once in a terminal (Claude Code starts servers without one, so a can that isn't
approved yet is refused), then add it. Everything after `--` is the command Claude Code runs:

<!-- hub:example -->

Each can's page has this line with its own variables: pass a token with `-e NAME=value`, and
it reaches the server and nothing else.

## Scopes and shared configurations

`claude mcp add` stores a server in one of three scopes (`--scope`): `local` (the default, only
you, this project), `user` (you, every project) or `project`, which writes `.mcp.json` in the
project for everyone who opens it. Claude Code's documentation says it asks for approval in
interactive sessions before using project-scoped servers from `.mcp.json`
([Claude Code: MCP](https://code.claude.com/docs/en/mcp)).

A shared `.mcp.json` that starts `canx NAME:VERSION` gives everyone the same pinned server with
the same label, and each person approves that label on their own machine.

## Which servers can reach what

<!-- hub:table -->

## What this doesn't cover

- Claude's own actions: its file edits and shell commands are governed by Claude Code's
  permissions and sandboxing, not by a can.
- What the server does with what it's granted: a token allows on its service whatever it
  allows. Scope tokens to the task.
- Prompt injection through a server's output: Cantainer doesn't read MCP messages.
- Remote (HTTP) MCP servers, which run elsewhere.

## Install Cantainer

<!-- hub:install -->
