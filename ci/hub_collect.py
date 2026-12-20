#!/usr/bin/env python3
"""Can Hub: the facts about each published can, on this machine's platform, for ci/hub.py
(cantainer design/CAN-HUB-SITE.md, step B4).

    hub_collect.py --recipes DIR --out DIR [--versions] [--featured FILE]
    hub_collect.py --self-test

For every recipe whose version is published in ghcr.io/cantainer, with a build for this
machine's platform, it pulls the can as anyone would (`cant pull`, the signature checked
against the built-in rule) and writes `cant inspect --json` of it to OUT/NAME/PLATFORM.json
(linux-amd64, darwin-arm64, ...). A recipe whose version isn't published yet is left out, as
is a platform the can has no build for; hub.py then decides what the site shows.

--versions also writes OUT/NAME/versions.json (every published version newest first: its index
digest, and per platform its manifest digest and download size) and OUT/NAME/tags.json (each moving tag and the version it points to), read from
the registry's tags. One row of the workflow passes it; the files don't depend on the platform.

Every MCP can is also started the way its Can Hub page tells an MCP client to start it
(`ci/hub.py client-spec`: the command, arguments and variables of every client tab), with the
variables it receives set empty and a placeholder path replaced by its recipe's [test] args:
OUT/NAME/client-check-PLATFORM.json says whether it answered MCP's initialize and tools/list,
and with how many tools, or why it wasn't checked.

--featured FILE (hub/featured.toml) names, as `first_run`, the can whose approval the home page
shows: once it's collected, `cant approve NAME:VERSION` runs as a user would, and what it prints
goes to OUT/first-run.json, with this machine's home directory written as ~.

The registry is read without a token: the cans are public. Nothing here is trusted by hub.py
beyond what `cant inspect` says about a can `cant pull` verified; the tags only name versions.
"""

import json
import os
import platform as host
import re
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.request

REGISTRY = "ghcr.io"
NAMESPACE = "cantainer"
INDEX_TYPES = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.oci.image.manifest.v1+json",
    ]
)
VERSION = re.compile(r"[A-Za-z0-9._+-]{1,64}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


def this_platform():
    """The OCI platform cant pulls on this machine (linux/amd64, linux/arm64, darwin/arm64)."""
    os_ = {"Linux": "linux", "Darwin": "darwin"}[host.system()]
    arch = {"x86_64": "amd64", "AMD64": "amd64", "aarch64": "arm64", "arm64": "arm64"}[host.machine()]
    return f"{os_}/{arch}"


# ---- The registry -----------------------------------------------------------------------------


def get(url, token=None, accept=None, method="GET"):
    req = urllib.request.Request(url, method=method)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if accept:
        req.add_header("Accept", accept)
    return urllib.request.urlopen(req, timeout=60)


def token_for(name):
    url = f"https://{REGISTRY}/token?scope=repository:{NAMESPACE}/{name}:pull"
    with get(url) as r:
        return json.load(r)["token"]


def tags_of(name, token):
    """Every tag, or None when the repository doesn't exist (or isn't public)."""
    url = f"https://{REGISTRY}/v2/{NAMESPACE}/{name}/tags/list?n=10000"
    try:
        with get(url, token) as r:
            return json.load(r).get("tags") or []
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 404):
            return None
        raise


def index_of(name, tag, token):
    """(digest, {platform: manifest digest}) of what a tag points to."""
    url = f"https://{REGISTRY}/v2/{NAMESPACE}/{name}/manifests/{tag}"
    with get(url, token, INDEX_TYPES) as r:
        d = r.headers["Docker-Content-Digest"]
        body = json.load(r)
    return d, platforms_of(body)


def platforms_of(index):
    """{platform: manifest digest} of a can's OCI index."""
    out = {}
    for m in index.get("manifests") or []:
        p = m.get("platform") or {}
        if p.get("os") and p.get("architecture") and DIGEST.fullmatch(str(m.get("digest", ""))):
            out[f"{p['os']}/{p['architecture']}"] = m["digest"]
    return out


def size_of(manifest):
    """What pulling a platform's build downloads: its config and layers, in bytes."""
    blobs = [manifest.get("config") or {}] + list(manifest.get("layers") or [])
    return sum(int(b.get("size", 0)) for b in blobs if isinstance(b.get("size", 0), int))


def manifest_size(name, digest, token):
    url = f"https://{REGISTRY}/v2/{NAMESPACE}/{name}/manifests/{digest}"
    with get(url, token, "application/vnd.oci.image.manifest.v1+json") as r:
        return size_of(json.load(r))


# ---- Versions and tags ------------------------------------------------------------------------


def numeric(v):
    parts = v.split(".")
    return tuple(int(p) for p in parts) if all(p.isdigit() for p in parts) else None


def versions_and_tags(digests):
    """From {tag: index digest} to (versions newest first, {moving tag: version}).

    Tags that point to one digest are one version: its own tag is the one with the most
    components (2.2.3 beside 2.2, 2 and latest), the rest are moving tags. cosign's own tags
    (sha256-....sig, .att) aren't versions."""
    groups = {}
    for tag, d in digests.items():
        if tag.startswith("sha256-") or not VERSION.fullmatch(tag):
            continue
        groups.setdefault(d, []).append(tag)
    versions, moving = [], {}
    for d, tags in groups.items():
        candidates = [t for t in tags if t != "latest"]
        if not candidates:
            continue
        own = max(candidates, key=lambda t: (len(t.split(".")), t))
        versions.append({"version": own, "index": d})
        for t in tags:
            if t != own:
                moving[t] = own

    def newest(v):
        n = numeric(v["version"])
        return (1, n, "") if n is not None else (0, (), v["version"])

    versions.sort(key=newest, reverse=True)
    return versions, dict(sorted(moving.items()))


# ---- Collecting -------------------------------------------------------------------------------


def recipes_of(recipes):
    """[(name, version)] of every recipe."""
    out = []
    for name in sorted(os.listdir(recipes)):
        path = os.path.join(recipes, name, "Canfile")
        if not os.path.isfile(path):
            continue
        with open(path, "rb") as f:
            version = str(tomllib.load(f).get("version", ""))
        if not VERSION.fullmatch(version):
            sys.exit(f"hub_collect: {name}: version {version!r} isn't a tag")
        out.append((name, version))
    return out


def plan(name, version, tags, platforms, here):
    """What to do with one recipe: "unpublished", "no-build" or "pull"."""
    if tags is None or version not in tags:
        return "unpublished"
    if here not in platforms:
        return "no-build"
    return "pull"


def cant(*args):
    return subprocess.run(["cant", *args], capture_output=True, text=True)


# The build workflow pushes a can, then signs it: for a moment its tag names a can with no
# signature yet, which `cant pull` refuses. A pull refused only for that is tried again.
UNSIGNED = "isn't signed"
WAITS = (30, 60, 90, 120, 180)


def pull(ref, run=cant, sleep=time.sleep, waits=WAITS):
    """`cant pull --quiet REF`, waiting out a can being signed; the last result."""
    p = run("pull", "--quiet", ref)
    for wait in waits:
        if p.returncode == 0 or UNSIGNED not in p.stderr:
            break
        print(f"{ref} isn't signed yet (being published?); trying again in {wait} s", flush=True)
        sleep(wait)
        p = run("pull", "--quiet", ref)
    return p


ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\\\)|\x1b.")


def first_run(name, version, run=cant, home=None):
    """{name, version, command, output}: what `cant approve` printed for the can, as a user
    sees it: escape sequences and progress dropped, the store's path left out, this home
    directory as ~. None if it failed."""
    p = run("approve", f"{REGISTRY}/{NAMESPACE}/{name}:{version}")
    if p.returncode != 0:
        print(f"hub_collect: cant approve {name}:{version} failed: {p.stderr.strip()}", file=sys.stderr)
        return None
    home = home or os.path.expanduser("~")
    lines = []
    for raw in (p.stdout + p.stderr).replace("\r\n", "\n").split("\n"):
        line = ANSI.sub("", raw.split("\r")[-1]).rstrip()
        if not line or line.startswith(("cant: installed in", "downloading", "pulling")):
            continue
        lines.append(line.replace(home, "~"))
    return {"name": name, "version": version, "command": f"cant approve {name}", "output": "\n".join(lines)}


CHECK_TIMEOUT = 90


def spec_of(recipes, name):
    p = subprocess.run([sys.executable, "-I", os.path.join(os.path.dirname(os.path.abspath(__file__)), "hub.py"),
                        "client-spec", "--recipes", recipes, name], capture_output=True, text=True)
    if p.returncode != 0:
        sys.exit(f"hub_collect: client-spec {name}: {p.stderr.strip()}")
    return json.loads(p.stdout)


def handshake(argv, env, cwd, timeout=CHECK_TIMEOUT):
    """Starts `argv` as an MCP client would and asks initialize, then tools/list:
    (number of tools, None) or (None, why not)."""
    import queue
    import threading

    try:
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, env=env, cwd=cwd)
    except OSError as e:
        return None, f"it didn't start ({e.strerror})"
    q = queue.Queue()

    def read(stream):
        for line in stream:
            q.put(line)
        q.put(None)

    threading.Thread(target=read, args=(proc.stdout,), daemon=True).start()
    err = []
    threading.Thread(target=lambda: err.extend(proc.stderr), daemon=True).start()

    def answer(want):
        deadline = time.monotonic() + timeout
        while True:
            try:
                line = q.get(timeout=max(0.1, deadline - time.monotonic()))
            except queue.Empty:
                return None, f"no answer within {timeout} s"
            if line is None:
                return None, exited(err)
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == want:
                if "error" in msg:
                    return None, f"it answered with an error: {str(msg['error'])[:150]}"
                return msg.get("result") or {}, None

    def send(msg):
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()

    try:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "can-hub", "version": "1"}}})
        _, why = answer(1)
        if why:
            return None, why
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        result, why = answer(2)
        if why:
            return None, why
        return len(result.get("tools") or []), None
    except (BrokenPipeError, OSError):
        return None, exited(err)
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def exited(err):
    """Why a server stopped: its last non-empty line on stderr, if it said anything."""
    said = [l.strip() for l in err if l.strip()]
    return "it exited without answering" + (f": {said[-1][:150]}" if said else "")


PLACEHOLDERS = {"/path/to/directory": "a directory", "https://mcp.example.com/mcp": "a server's URL"}


def client_check(spec, run=cant, shake=handshake):
    """{ok, tools, checked, reason}: the can started exactly as its page's client tabs say."""
    import datetime
    import tempfile

    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    args, test_args = list(spec["args"]), list(spec.get("test_args") or [])
    for i, a in enumerate(args):
        if a in PLACEHOLDERS:
            if not test_args:
                return {"ok": False, "tools": 0, "checked": now, "reason": f"it needs {PLACEHOLDERS[a]} to start"}
            args[i] = test_args.pop(0)
    a = run("approve", f"{REGISTRY}/{NAMESPACE}/{args[0]}")
    if a.returncode != 0:
        return {"ok": False, "tools": 0, "checked": now, "reason": "cant approve failed"}
    env = dict(os.environ) | {v: "" for v in spec["env"]}
    with tempfile.TemporaryDirectory() as cwd:
        tools, why = shake([spec["command"], *args], env, cwd)
    if tools is None:
        return {"ok": False, "tools": 0, "checked": now, "reason": why}
    return {"ok": True, "tools": tools, "checked": now, "reason": ""}


def collect(recipes, out, with_versions, show=None):
    here = this_platform()
    file = here.replace("/", "-") + ".json"
    pulled = skipped = 0
    for name, version in recipes_of(recipes):
        token = token_for(name)
        tags = tags_of(name, token)
        digest, platforms = (None, {})
        if tags is not None and version in tags:
            digest, platforms = index_of(name, version, token)
        what = plan(name, version, tags, platforms, here)
        if what != "pull":
            print(f"{name} {version}: {'not published' if what == 'unpublished' else f'no {here} build'}")
            skipped += 1
            continue
        ref = f"{REGISTRY}/{NAMESPACE}/{name}@{digest}"
        tagged = f"{REGISTRY}/{NAMESPACE}/{name}:{version}"
        p = pull(tagged)
        if p.returncode != 0:
            sys.exit(f"hub_collect: cant pull {tagged}: {p.stderr.strip()}")
        i = cant("inspect", "--json", tagged)
        if i.returncode != 0:
            sys.exit(f"hub_collect: cant inspect --json {tagged}: {i.stderr.strip()}")
        facts = json.loads(i.stdout)
        if (facts.get("pin") or {}).get("index") != digest:
            sys.exit(f"hub_collect: {tagged} moved while being collected ({ref})")
        if facts.get("platform") != here:
            sys.exit(f"hub_collect: {tagged} was inspected as {facts.get('platform')!r}, not {here}")
        os.makedirs(os.path.join(out, name), exist_ok=True)
        write(os.path.join(out, name, file), facts)
        if with_versions:
            indexes = {t: index_of(name, t, token) for t in tags if not t.startswith("sha256-")}
            versions, moving = versions_and_tags({t: d for t, (d, _) in indexes.items()})
            by_digest = {d: plats for d, plats in indexes.values()}
            for v in versions:
                v["platforms"] = [
                    {"platform": p, "manifest": m, "size": manifest_size(name, m, token)}
                    for p, m in sorted(by_digest[v["index"]].items())
                ]
            write(os.path.join(out, name, "versions.json"), versions)
            write(os.path.join(out, name, "tags.json"), moving)
        print(f"{name} {version}: {here} collected")
        pulled += 1
        if name == show:
            shown = first_run(name, version)
            if shown:
                write(os.path.join(out, "first-run.json"), shown)
        spec = spec_of(recipes, name)
        if spec.get("mcp"):
            result = client_check(spec)
            write(os.path.join(out, name, f"client-check-{here.replace('/', '-')}.json"), result)
            print(f"{name} {version}: " + (f"answered from its page's configuration, {result['tools']} tools"
                                           if result["ok"] else f"not checked from its configuration: {result['reason']}"))
    print(f"hub_collect: {pulled} cans collected on {here}, {skipped} left out")


def write(path, value):
    with open(path, "w") as f:
        json.dump(value, f, indent=1, sort_keys=True)
        f.write("\n")


# ---- Self-test --------------------------------------------------------------------------------


def self_test():
    a, b, c = ("sha256:" + x * 64 for x in "abc")
    versions, moving = versions_and_tags(
        {
            "2.2.3": a,
            "2.2": a,
            "2": a,
            "latest": a,
            "2.2.1": b,
            "2.10.0": c,
            "sha256-" + "a" * 64 + ".sig": a,
            "sha256-" + "a" * 64 + ".att": c,
        }
    )
    assert [v["version"] for v in versions] == ["2.10.0", "2.2.3", "2.2.1"], versions
    assert versions[1]["index"] == a
    assert moving == {"2": "2.2.3", "2.2": "2.2.3", "latest": "2.2.3"}, moving
    # A version that isn't all numbers is its own tag; numbered versions sort before it.
    versions, moving = versions_and_tags({"13171": a, "latest": a, "2026a": b})
    assert [v["version"] for v in versions] == ["13171", "2026a"], versions
    assert moving == {"latest": "13171"}
    # Only latest left on a digest: no version to name.
    assert versions_and_tags({"latest": a}) == ([], {})

    assert plan("x", "1.0", None, {}, "linux/amd64") == "unpublished"
    assert plan("x", "1.0", ["0.9", "latest"], {}, "linux/amd64") == "unpublished"
    assert plan("x", "1.0", ["1.0"], {"linux/amd64": a}, "darwin/arm64") == "no-build"
    assert plan("x", "1.0", ["1.0"], {"linux/amd64": a, "darwin/arm64": b}, "darwin/arm64") == "pull"

    assert platforms_of(
        {
            "manifests": [
                {"platform": {"os": "linux", "architecture": "amd64"}, "digest": a},
                {"platform": {"os": "darwin", "architecture": "arm64"}, "digest": b},
                {"platform": {"os": "linux", "architecture": "arm64"}, "digest": "sha256:short"},
                {"annotations": {}, "digest": c},
            ]
        }
    ) == {"linux/amd64": a, "darwin/arm64": b}
    assert size_of({"config": {"size": 10}, "layers": [{"size": 100}, {"size": 5}, {"size": "x"}]}) == 115
    assert size_of({}) == 0
    # A pull refused for a missing signature is tried again; other failures aren't.
    class R:
        def __init__(self, code, err=""):
            self.returncode, self.stderr = code, err

    unsigned = R(125, "cant: can't pull x: x isn't signed, and the built-in entry ...")
    answers, slept = [unsigned, unsigned, R(0)], []
    assert pull("x", run=lambda *a: answers.pop(0), sleep=slept.append, waits=(1, 2, 3)).returncode == 0
    assert slept == [1, 2]
    answers, slept = [unsigned] * 4, []
    assert pull("x", run=lambda *a: answers.pop(0), sleep=slept.append, waits=(1, 2, 3)).returncode == 125
    assert slept == [1, 2, 3]
    answers, slept = [R(125, "manifest unknown")], []
    assert pull("x", run=lambda *a: answers.pop(0), sleep=slept.append, waits=(1, 2, 3)).returncode == 125
    assert slept == []
    assert this_platform() in {"linux/amd64", "linux/arm64", "darwin/arm64"}
    # The approval as a user sees it: no progress, no store path, ~ for the home directory.
    class P:
        returncode = 0
        stdout = ""
        stderr = ("pulling x: 2 blobs\r\x1b[Kdownloading 1/2\r\x1b[Kcant: pulled x 1.0\n"
                  "cant: installed in /home/runner/.local/share/cantainer/cans/abc\n"
                  "approved x 1.0 (ghcr.io/cantainer/x:1.0), signed by S:\n  ! read and write /home/runner/.x\n    no network\n")
    got = first_run("x", "1.0", run=lambda *a: P, home="/home/runner")
    assert got == {"name": "x", "version": "1.0", "command": "cant approve x",
                   "output": "cant: pulled x 1.0\napproved x 1.0 (ghcr.io/cantainer/x:1.0), signed by S:\n  ! read and write ~/.x\n    no network"}, got
    P.returncode = 1
    assert first_run("x", "1.0", run=lambda *a: P) is None
    # The client check: placeholders from the recipe's test args, or not checked; the variables
    # set empty; the handshake against a tiny MCP server.
    ok = type("R", (), {"returncode": 0})
    seen = []
    spec = {"command": "canx", "args": ["fs:1", "/path/to/directory"], "env": ["TOKEN"], "test_args": ["."]}
    r = client_check(spec, run=lambda *a: ok, shake=lambda argv, env, cwd: (seen.append((argv, env["TOKEN"])), (3, None))[1])
    assert r["ok"] and r["tools"] == 3 and seen == [(["canx", "fs:1", "."], "")], (r, seen)
    r = client_check(dict(spec, test_args=[]), run=lambda *a: ok)
    assert not r["ok"] and r["reason"] == "it needs a directory to start", r
    r = client_check(dict(spec, args=["x:1"]), run=lambda *a: ok, shake=lambda *a: (None, "no answer within 1 s"))
    assert not r["ok"] and r["reason"] == "no answer within 1 s"
    server = ("import sys,json\n"
              "for line in sys.stdin:\n"
              " m=json.loads(line)\n"
              " if m.get('id')==1: print(json.dumps({'jsonrpc':'2.0','id':1,'result':{}}),flush=True)\n"
              " if m.get('id')==2: print('log line',flush=True); print(json.dumps({'jsonrpc':'2.0','id':2,'result':{'tools':[{'name':'a'},{'name':'b'}]}}),flush=True)\n")
    assert handshake([sys.executable, "-c", server], dict(os.environ), ".", timeout=20) == (2, None)
    tools, why = handshake([sys.executable, "-c", "import sys; print('bad token', file=sys.stderr); sys.exit(1)"], dict(os.environ), ".", timeout=20)
    assert tools is None and why.startswith("it exited without answering"), why
    assert handshake(["/nonexistent/canx"], {}, ".")[1].startswith("it didn't start")
    assert exited(["no kubeconfig\n", "\n"]) == "it exited without answering: no kubeconfig"
    assert exited(["\n"]) == exited([]) == "it exited without answering"
    print("hub_collect.py: self-test passed")


def main():
    args = sys.argv[1:]
    if args == ["--self-test"]:
        self_test()
        return
    opts, with_versions = {}, False
    it = iter(args)
    for a in it:
        if a == "--versions":
            with_versions = True
        elif a in ("--recipes", "--out", "--featured"):
            opts[a] = next(it, None)
        else:
            sys.exit(__doc__.split("\n\n")[1])
    if not opts.get("--recipes") or not opts.get("--out"):
        sys.exit(__doc__.split("\n\n")[1])
    show = None
    if opts.get("--featured"):
        with open(opts["--featured"], "rb") as f:
            show = tomllib.load(f).get("first_run")
    collect(opts["--recipes"], opts["--out"], with_versions, show)


if __name__ == "__main__":
    main()
