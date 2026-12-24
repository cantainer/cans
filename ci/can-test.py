#!/usr/bin/env python3
"""Runs a Canfile's [test] against a can: `can-test.py CANFILE CAN_OR_REF`.

`cant` must be on PATH. The can runs as `cant run CAN_OR_REF`, so run this with an empty store
(XDG_DATA_HOME set to an empty directory) to test what a user would get.

[test] (cantainer docs/CANFILE.md section 3.4):
  mcp = true   send MCP `initialize` and `tools/list` over stdio; both must be answered, with at
               least one tool
  args = [...] with mcp: arguments to start the can with; it runs in a new empty directory,
               so ["."] gives it that directory and nothing else
  run = [...]  run with these arguments instead; must exit 0
  env = {...}  variables for the test run only
  home = {...} files for a throwaway home directory (HOME points at it): relative path ->
               contents, e.g. { ".kube/config" = "..." }
  [[test.call]] with mcp: tools to call after tools/list, in order: tool, arguments (a table),
               expect (text the answer must contain); each must answer without an error
  grant = [...] `cant run --grant` options, as a user would give them (a protected path such
               as ~/.kube/config is never granted by the manifest alone); `~/` is the test's
               home, expanded here as a shell would
"""

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import tomllib

TIMEOUT = 60  # seconds, per answer


def fail(msg):
    print(f"can-test: {msg}", file=sys.stderr)
    sys.exit(1)


def lines(stream, q):
    for line in stream:
        q.put(line)
    q.put(None)


def answer(q, want_id, proc):
    """The JSON-RPC response with id `want_id`; notifications and log lines are skipped."""
    while True:
        try:
            line = q.get(timeout=TIMEOUT)
        except queue.Empty:
            fail(f"no answer to request {want_id} within {TIMEOUT} s")
        if line is None:
            fail(f"the server exited (status {proc.wait()}) before answering request {want_id}")
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            print(f"(not JSON) {line.rstrip()}", file=sys.stderr)
            continue
        if msg.get("id") == want_id:
            if "error" in msg:
                fail(f"request {want_id} failed: {msg['error']}")
            return msg["result"]


def send(proc, msg):
    proc.stdin.write(json.dumps(msg) + "\n")
    proc.stdin.flush()


def call(proc, q, n, c):
    """Calls the tool `c` names ([[test.call]]: tool, arguments, expect) as request `n`."""
    send(proc, {"jsonrpc": "2.0", "id": n, "method": "tools/call",
                "params": {"name": c["tool"], "arguments": c.get("arguments", {})}})
    result = answer(q, n, proc)
    text = "\n".join(p.get("text", "") for p in result.get("content", []) if isinstance(p, dict))
    if result.get("isError"):
        fail(f"{c['tool']} answered with an error: {text[:500]}")
    if c.get("expect") is not None and c["expect"] not in text:
        fail(f"{c['tool']}: expected {c['expect']!r} in its answer, got: {text[:500]}")
    print(f"tools/call {c['tool']}: ok ({len(text)} characters)")


def mcp(cmd, env, cwd, calls=()):
    proc = subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env, cwd=cwd
    )
    q = queue.Queue()
    threading.Thread(target=lines, args=(proc.stdout, q), daemon=True).start()
    try:
        send(proc, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "cans-ci", "version": "0"},
            },
        })
        init = answer(q, 1, proc)
        server = init.get("serverInfo", {})
        print(f"initialize: {server.get('name')} {server.get('version')}, "
              f"protocol {init.get('protocolVersion')}")
        send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        send(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = answer(q, 2, proc).get("tools", [])
        if not tools:
            fail("tools/list answered with no tools")
        print(f"tools/list: {len(tools)} tools: {', '.join(t['name'] for t in tools)}")
        names = {t["name"] for t in tools}
        for n, c in enumerate(calls, start=3):
            if c["tool"] not in names:
                fail(f"[[test.call]] names {c['tool']}, which tools/list doesn't")
            call(proc, q, n, c)
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def main():
    if len(sys.argv) != 3:
        fail("usage: can-test.py CANFILE CAN_OR_REF")
    canfile, can = sys.argv[1], sys.argv[2]
    with open(canfile, "rb") as f:
        test = tomllib.load(f).get("test")
    if not test:
        fail(f"{canfile} has no [test]")
    env = dict(os.environ)
    env.update({k: str(v) for k, v in test.get("env", {}).items()})
    can = os.path.abspath(can) if os.path.exists(can) else can
    with tempfile.TemporaryDirectory() as home:
        if test.get("home"):
            # `cant build` checked that every path stays inside the directory.
            for rel, text in test["home"].items():
                path = os.path.join(home, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w") as f:
                    f.write(text)
            env["HOME"] = home
        # A leading ~/ in grants, arguments and tool arguments is the test's home, as a shell
        # expands it for a user (recipes/mcp-server-git: a repository laid out by [test] home).
        def tilde(v):
            if isinstance(v, str) and v.startswith("~/"):
                return env["HOME"] + v[1:]
            if isinstance(v, dict):
                return {k: tilde(x) for k, x in v.items()}
            if isinstance(v, list):
                return [tilde(x) for x in v]
            return v

        grants = tilde(test.get("grant", []))
        # CAN_TEST_RUNNER=canx: the same test through `canx REF` (a pulled registry reference);
        # CAN_TEST_RUNNER=lint: through `cant lint`, which prints what the sandbox refused and
        # what the label grants that the test never used, and keeps that as a report.
        runner = {"canx": ["canx"], "lint": ["cant", "lint"]}.get(
            os.environ.get("CAN_TEST_RUNNER", ""), ["cant", "run"]
        )
        run = [*runner, *(f"--grant={g}" for g in grants), can]
        if test.get("mcp"):
            with tempfile.TemporaryDirectory() as empty:
                mcp([*run, *tilde(test.get("args", []))], env, empty, tilde(test.get("call", [])))
        elif "run" in test:
            status = subprocess.run([*run, *test["run"]], env=env).returncode
            if status != 0:
                fail(f"`{' '.join(runner)} {can} {' '.join(test['run'])}` exited with {status}")
        else:
            fail(f"{canfile}: [test] needs `mcp = true` or `run = [...]`")
    print("can-test: passed")


main()
