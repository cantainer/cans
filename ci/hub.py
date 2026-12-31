#!/usr/bin/env python3
"""Can Hub: the catalog site of these cans, and its index.json (cantainer
design/CAN-HUB-SITE.md, spec/catalog-format.md).

    hub.py generate --facts DIR --src DIR --out DIR --commit SHA [--recipes DIR]
                    [--generated TIME] [--skip-unpublished] [--lastmod FILE] [--featured FILE]
                    [--topics DIR] [--quarantine FILE]
    hub.py readme --recipes DIR [--check] README.md
    hub.py client-spec --recipes DIR NAME   (what an MCP client runs, as JSON, for hub_collect.py)
    hub.py --self-test

--facts DIR holds what CI learned from each published can, pulled with its signature checked:
  NAME/PLATFORM.json   `cant inspect --json` of the pulled can (PLATFORM: linux-amd64, ...)
  NAME/versions.json   optional: [{"version": "2.2.3", "index": "sha256:..."}], newest first
  NAME/tags.json       optional: {"latest": "2.2.3", "2": "2.2.3", ...}

--src is the hand-written part of the site (hub/src); it's copied to --out, then the generated
pages are written beside it: index.md (the hub), NAME/index.md (a page per can),
category/CATEGORY/index.md, index.json (the catalog) and llms.txt. Zensical builds --out.

The site is never a source of trust. Rights, digests, signer, licenses and reports come only
from the facts, the can as `cant pull` verified it; the Canfile gives only words (category,
keywords, homepage, the tools its test calls, the environment variables a user passes). A
Canfile whose label differs from its published can's is refused, and so is a can not signed by
this repository's build workflow.

--quarantine FILE (factory/quarantine.toml) names published versions a person quarantined (cantainer
design/CAN-FACTORY-OPS.md): such a can leaves index.json, the lists, topics, feed and llms.txt;
its page stays, with the reason and no way to run it. Copies already pulled aren't revoked.

Every string the generator didn't write is untrusted (recipes come from pull requests):
control characters and ANSI sequences are dropped, lengths are capped, and text is escaped for
where it goes: HTML for raw HTML, HTML plus character references for Markdown syntax, JSON for
front matter. URLs are built from known shapes only.
"""

import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import urllib.parse

NAMESPACE = "ghcr.io/cantainer"
SITE = "https://cantainer.github.io/cans/"
# The address search engines should index (hub/mkdocs.yml, extra.canonical_root).
CANONICAL = "https://cantainer.pages.dev/cans/"
DOCS = "https://cantainer.github.io/cantainer/latest/"
REPO = "https://github.com/cantainer/cans"
SIGNER = "https://github.com/cantainer/cans/.github/workflows/build.yml@refs/heads/main"
ISSUER = "https://token.actions.githubusercontent.com"

# spec/catalog-format.md §4.1, in the order the hub shows them.
CATEGORIES = {
    "mcp-server": "MCP servers",
    "developer-tools": "Developer tools",
    "security": "Security",
    "data": "Data",
    "web": "Web",
    "ai-model": "AI models",
    "cloud": "Cloud",
    "productivity": "Productivity",
}
OTHER = "Other"

# spec/catalog-format.md §2.
MAX_BYTES = 5 * 1024 * 1024
MAX_CANS = 1000
NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
WORD = re.compile(r"[a-z0-9-]{1,32}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{7,40}")
PLATFORM = re.compile(r"[a-z0-9]+/[a-z0-9]+")
ENV_VAR = re.compile(r"[A-Z_][A-Z0-9_]{0,63}")
LIMITS = {"description": 300, "url": 2048, "other": 1024}

ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b.")
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


class Refused(Exception):
    """The facts or a recipe can't be published as they are."""


# ---- Untrusted text ---------------------------------------------------------------------------


def clean(s, limit=LIMITS["other"]):
    """`s` without escape sequences or control characters, at most `limit` characters."""
    if not isinstance(s, str):
        s = "" if s is None else str(s)
    s = CONTROL.sub("", ANSI.sub("", s))
    return s if len(s) <= limit else s[: limit - 1] + "…"


# Characters Markdown (and its extensions here: attr_list, tables, abbr, footnotes) may read as
# syntax. As character references they are only text.
# HTML's own (&<>"') are written the same way, in one pass: escaping HTML first and Markdown
# after would turn the `#` of `&#39;` into `&#35;` and show the reference as text.
ESCAPED = {c: f"&#{ord(c)};" for c in "&<>\"'" + "\\`*_{}[]()#+-.!|~:^=$"}


def md(s, limit=LIMITS["other"]):
    """Untrusted text for Markdown: cleaned, and every character HTML or Markdown may read as
    syntax written as a character reference, once."""
    return "".join(ESCAPED.get(c, c) for c in clean(s, limit))


def h(s, limit=LIMITS["other"]):
    """Untrusted text for raw HTML (text or a quoted attribute). The same as `md`: raw HTML
    inside a `markdown` element (md_in_html) may be read as Markdown too, and character
    references are text in either."""
    return md(s, limit)


# canx's command words (cantainer cant_registry::catalog::RESERVED, spec/catalog-format.md
# §1): `canx search` must never mean a can called search, so the catalog lists none.
CANX_RESERVED = frozenset({"help", "info", "list", "run", "search", "source", "update", "x"})
TOKEN = re.compile(r"[A-Za-z0-9_.+-]{1,64}")


def span(s):
    """A code span for a name, tag or tool: written as is when it's only safe characters
    (character references don't work inside code spans), as escaped text otherwise."""
    return f"`{s}`" if isinstance(s, str) and TOKEN.fullmatch(s) else md(s, 64)


def safe_url(url):
    """`url` if it's an https:// URL with a host and nothing odd in it, percent-encoded so it
    can't close a Markdown link or an HTML attribute; None otherwise."""
    if not isinstance(url, str) or len(url) > LIMITS["url"] or CONTROL.search(url):
        return None
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        return None
    if re.search(r"\s", url):
        return None
    return urllib.parse.quote(url, safe=":/?#@!$&'*+,;=%-._~")


def digest(s):
    if not isinstance(s, str) or not DIGEST.fullmatch(s):
        raise Refused(f"not a sha256 digest: {clean(s, 80)!r}")
    return s


# ---- Reading the facts and the recipes --------------------------------------------------------


def read_json(path):
    with open(path, "rb") as f:
        return json.load(f)


def upstream_of(build):
    """What a recipe builds from, as the catalog says it, and a homepage guess."""
    if isinstance(build.get("npm"), str):
        spec = build["npm"]
        at = spec.rfind("@")
        name, version = (spec[:at], spec[at + 1 :]) if at > 0 else (spec, "")
        url = "https://www.npmjs.com/package/" + urllib.parse.quote(name, safe="@/")
        return {"type": "npm", "name": name, "version": version}, url
    if isinstance(build.get("pypi"), str):
        name, _, version = build["pypi"].partition("==")
        url = "https://pypi.org/project/" + urllib.parse.quote(name, safe="") + "/"
        return {"type": "pypi", "name": name, "version": version}, url
    if isinstance(build.get("url"), str):
        url = build["url"]
        m = re.match(r"https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/", url)
        home = f"https://github.com/{m.group(1)}/{m.group(2)}" if m else None
        return {"type": "url", "name": url}, home
    return None, None


def paths(caps, *keys):
    out = set()
    for k in keys:
        v = caps.get("fs", {}).get(k, [])
        out.update(p for p in v if isinstance(p, str) and not p.startswith("$CAN"))
    return out


def env_hosts(net):
    """A Canfile's allow_env items as a can's rights write them: VAR, or HOST_VAR:PORT_VAR for
    the split form { host, port, default } (cant-manifest's EnvHost; the default port isn't
    part of the rights). An item of any other shape is dropped: cant build refuses it."""
    out = []
    for item in net.get("allow_env", []):
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, dict) and isinstance(item.get("host"), str) and isinstance(item.get("port"), str):
            out.append(f"{item['host']}:{item['port']}")
    return out


def label_differences(canfile, rights):
    """How a Canfile's label differs from its published can's rights (an empty list: no
    difference). Compares what the Canfile writes: files, network kind and its host variables.
    The preset's additions (environment only) and the canonical host forms are the can's."""
    caps = canfile.get("capabilities", {})
    out = []
    want_write = paths(caps, "rw", "ensure_dirs", "ensure_files")
    want_read = paths(caps, "ro")
    if want_write != set(rights.get("write", [])):
        out.append(f"files written: Canfile {sorted(want_write)}, can {rights.get('write', [])}")
    if want_read != set(rights.get("read", [])):
        out.append(f"files read: Canfile {sorted(want_read)}, can {rights.get('read', [])}")
    net = caps.get("network", False)
    want = "none" if net is False else "any" if net is True else "hosts"
    got = rights.get("network")
    have = "none" if got is None else "any" if got == "any" else "hosts"
    if want != have:
        out.append(f"network: Canfile {want}, can {have}")
    if want == "hosts" == have:
        want_env = set(env_hosts(net))
        have_env = set(got.get("hosts", {}).get("from_env", []))
        if want_env != have_env:
            out.append(f"hosts from variables: Canfile {sorted(want_env)}, can {sorted(have_env)}")
    return out


def about_of(canfile):
    """[about], checked again (cant build checks it too, but the hub doesn't rely on that)."""
    about = canfile.get("about", {})
    cat = about.get("category")
    if cat is not None and cat not in CATEGORIES:
        raise Refused(f"[about] category {clean(cat, 40)!r} is not one of {sorted(CATEGORIES)}")
    words = about.get("keywords", [])
    if len(words) > 10 or not all(isinstance(w, str) and WORD.fullmatch(w) for w in words):
        raise Refused("[about] keywords: at most 10, each 1 to 32 of a-z, 0-9 and -")
    home = about.get("homepage")
    if home is not None and safe_url(home) is None:
        raise Refused(f"[about] homepage {clean(home, 80)!r} is not an https:// URL")
    title = about.get("title")
    if title is not None and not (
        isinstance(title, str) and 1 <= len(title) <= 60 and title == title.strip() and not CONTROL.search(title)
    ):
        raise Refused("[about] title: 1 to 60 characters, no control characters or spaces at either end")
    passes = [p for p in (canfile.get("env") or {}).get("pass", []) if isinstance(p, str)]
    variables = []
    env = about.get("env", {})
    if not isinstance(env, dict) or len(env) > 32:
        raise Refused("[about.env]: at most 32 variables")
    for var, v in sorted(env.items()):
        if not ENV_VAR.fullmatch(var) or not any(var == p or (p.endswith("*") and var.startswith(p[:-1])) for p in passes):
            raise Refused(f"[about.env] {clean(var, 70)!r} is not a variable [env] pass gives it")
        if not isinstance(v, dict) or set(v) - {"required", "description"} or not isinstance(v.get("required", False), bool):
            raise Refused(f"[about.env] {var}: only required (true or false) and description")
        d = v.get("description")
        if d is not None and not (isinstance(d, str) and 1 <= len(d) <= 200 and not CONTROL.search(d)):
            raise Refused(f"[about.env] {var}: a description of 1 to 200 characters")
        variables.append({"name": var, "required": v.get("required", False)} | ({"description": d} if d else {}))
    return {"category": cat, "keywords": list(words), "homepage": home, "title": title, "variables": variables}


# ---- What a can may access ---------------------------------------------------------------------
#
# One summary of a label for every place that shows one (can pages, topic pages, the README's
# table), so they can't disagree. It reads rights in the shape of `cant inspect --json`'s
# (spec/catalog-format.md §4.3); a Canfile is first put in that shape by rights_of_canfile.

# Variables every can of a preset gets, not passed by you: not worth a line in a summary.
BASIC_ENV = {"HOME"}


def rights_of_canfile(canfile):
    """A Canfile's label as rights: what the README can say before a can is published. The
    published can's own rights may add its preset's basics (BASIC_ENV); hub.py refuses a can
    whose files or network differ from its Canfile's."""
    caps = canfile.get("capabilities", {})
    out = {}
    write, read = sorted(paths(caps, "rw", "ensure_dirs", "ensure_files")), sorted(paths(caps, "ro"))
    if write:
        out["write"] = write
    if read:
        out["read"] = read
    net = caps.get("network", False)
    if net is True:
        out["network"] = "any"
    elif isinstance(net, dict):
        hosts = [h if re.search(r":\d+$", h) else f"{h}:443" for h in net.get("allow", []) if isinstance(h, str)]
        out["network"] = {"hosts": {k: v for k, v in (("hosts", sorted(hosts)), ("from_env", sorted(env_hosts(net)))) if v}}
    env = [v for v in (canfile.get("env") or {}).get("pass", []) if isinstance(v, str)]
    if env:
        out["env"] = sorted(env)
    for k in ("exec", "cants"):
        v = caps.get(k)
        if isinstance(v, list) and v:
            out[k] = sorted(x for x in v if isinstance(x, str))
    return out


def args_of_canfile(canfile):
    """Which kinds of command-line argument the label grants (powerbox): files read, files or
    directories written, URLs whose host it may reach. From a Canfile, or from `cant inspect
    --json` (its `args` has the same shape, since cant 0.0.54)."""
    a = canfile.get("args") or {}
    kinds = [a.get("operands")] + list((a.get("options") or {}).values())
    return {"read": "r" in kinds, "write": "rw" in kinds, "url": "url" in kinds}


def access(rights, args=None):
    """The label as rows: [{"kind", "state", "text", "items"}], kinds files read, files
    written, network, variables, programs. `state` is a word, never only a color: none,
    scoped, broad or unknown. `args` None means the argument kinds aren't known."""
    def names(xs):
        return [clean(x, 256) for x in xs if isinstance(x, str)]

    unknown_args = args is None
    args = args or {}
    rows = []
    for kind, key, verb, named in (("files read", "read", "reads", "read"), ("files written", "write", "reads and writes", "write")):
        items = names(rights.get(key, []))
        if args.get(named):
            items.append("paths you name on its command line")
        broad = any(p in ("/", "~", "~/") or p.startswith("$CWD") for p in rights.get(key, []))
        if items:
            rows.append({"kind": kind, "state": "broad" if broad else "scoped", "text": f"{verb} " + ", ".join(items), "items": items})
        elif unknown_args:
            rows.append({"kind": kind, "state": "unknown", "text": f"{verb.split()[-1]} none of its own; files you name: unknown", "items": []})
        else:
            rows.append({"kind": kind, "state": "none", "text": f"{verb.split()[-1]} none of your files", "items": []})
    net = rights.get("network")
    if net is None:
        rows.append({"kind": "network", "state": "none", "text": "no network", "items": []})
    elif net == "any":
        rows.append({"kind": "network", "state": "broad", "text": "any host", "items": []})
    else:
        hosts = net.get("hosts", {}) if isinstance(net, dict) else {}
        items = [h.removesuffix(":443") for h in names(hosts.get("hosts", []))]
        items += [
            f"the host in ${v.split(':')[0]} (its port in ${v.split(':')[1]})" if ":" in v else f"the host in ${v}"
            for v in names(hosts.get("from_env", []))
        ]
        if args.get("url"):
            items.append("the hosts of URLs you name on its command line")
        if items:
            text = "only " + ", ".join(items)
        else:
            items = ["hosts you allow when you run it (cant run --allow-host)"]
            text = "only " + items[0]
        rows.append({"kind": "network", "state": "scoped", "text": text, "items": items})
    env = [v for v in names(rights.get("env", [])) if v not in BASIC_ENV]
    rows.append({"kind": "variables", "state": "scoped" if env else "none",
                 "text": ("receives " + ", ".join(env)) if env else "receives none of your variables", "items": env})
    progs = names(rights.get("exec", [])) + [f"the cant {c}" for c in names(rights.get("cants", []))]
    rows.append({"kind": "programs", "state": "scoped" if progs else "none",
                 "text": ("may run " + ", ".join(progs)) if progs else "runs no other programs", "items": progs})
    return rows


# ---- MCP clients ------------------------------------------------------------------------------
#
# One spec per can (the command a client runs, its arguments and variables), written out in
# each client's format, and run as it is by the collect job (hub_collect.py), which records
# whether the server answered. Each format is from the client's documentation, read 2026-12-20:
#   Claude Code     https://code.claude.com/docs/en/mcp  (claude mcp add ... -- CMD ARGS; -e KEY=value)
#   Claude Desktop  https://modelcontextprotocol.io/docs/develop/connect-local-servers
#                   (mcpServers in claude_desktop_config.json; macOS and Linux paths below)
#   VS Code         https://code.visualstudio.com/docs/agents/reference/mcp-configuration
#                   (Copilot: mcpServers with "type": "stdio", in .mcp.json or ~/.copilot/mcp-config.json;
#                   .vscode/mcp.json is deprecated there)
#   Codex CLI       https://learn.chatgpt.com/docs/extend/mcp?surface=cli
#                   ([mcp_servers.NAME] in ~/.codex/config.toml; codex mcp add NAME --env K=V -- CMD)
# Cursor isn't offered: its documentation couldn't be read (it redirected to another site).

# What a can's first operand stands for in a configuration, by its argument kind.
OPERANDS = {"r": "/path/to/directory", "rw": "/path/to/directory", "url": "https://mcp.example.com/mcp"}


def client_spec(name, version, env, operand=None):
    args = [f"{name}:{version}"] + ([OPERANDS[operand]] if operand in OPERANDS else [])
    return {"name": name, "command": "canx", "args": args, "env": list(env)}


def toml_key(k):
    return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else json.dumps(k)


def client_configs(spec):
    """[(client, where, language, text)] for every client whose format is documented."""
    import shlex

    name, cmd, args, env = spec["name"], spec["command"], spec["args"], spec["env"]
    server = {"command": cmd, "args": args} | ({"env": {v: "..." for v in env}} if env else {})
    desktop = json.dumps({"mcpServers": {name: server}}, indent=2)
    vscode = json.dumps({"mcpServers": {name: {"type": "stdio"} | server}}, indent=2)
    claude = "claude mcp add --transport stdio " + shlex.quote(name) + "".join(f" -e {v}=..." for v in env) + \
        " -- " + " ".join(shlex.quote(x) for x in [cmd, *args])
    codex_add = "codex mcp add " + shlex.quote(name) + "".join(f" --env {v}=..." for v in env) + \
        " -- " + " ".join(shlex.quote(x) for x in [cmd, *args])
    toml = [f"[mcp_servers.{toml_key(name)}]", f"command = {json.dumps(cmd)}", f"args = {json.dumps(args)}"]
    if env:
        toml += ["", f"[mcp_servers.{toml_key(name)}.env]"] + [f"{v} = \"...\"" for v in env]
    return [
        ("Claude Code", "In a terminal:", "sh", claude),
        ("Claude Desktop", "In `claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/`, "
         "Linux: `~/.config/Claude/`), then quit and reopen Claude Desktop:", "json", desktop),
        ("VS Code", "For GitHub Copilot, in `.mcp.json` at the workspace root, or `~/.copilot/mcp-config.json`:", "json", vscode),
        ("Codex CLI", "In a terminal, or the same in `~/.codex/config.toml`:", "sh", codex_add + "\n\n# ~/.codex/config.toml\n" + "\n".join(toml)),
        ("Other clients", "Clients that take an `mcpServers` block:", "json", desktop),
    ]


def client_checks(facts_dir):
    """What the collect job found when it ran the spec, per platform: [{platform, ok, tools,
    checked, reason}], from FACTS/NAME/client-check-PLATFORM.json, checked field by field."""
    out = []
    for f in sorted(os.listdir(facts_dir)) if os.path.isdir(facts_dir) else []:
        m = re.fullmatch(r"client-check-([a-z0-9]+)-([a-z0-9]+)\.json", f)
        if not m:
            continue
        j = read_json(os.path.join(facts_dir, f))
        if not isinstance(j.get("ok"), bool) or not RFC3339.fullmatch(str(j.get("checked", ""))):
            continue
        out.append({"platform": f"{m.group(1)}/{m.group(2)}", "ok": j["ok"],
                    "tools": int(j["tools"]) if isinstance(j.get("tools"), int) else 0,
                    "checked": utc(j["checked"]), "reason": clean(j.get("reason", ""), 200)})
    return out


def platforms_of_canfile(canfile):
    """The builds every recipe gets (CI builds Linux on both architectures), and macOS when it
    has [build.darwin]."""
    return ["linux/amd64", "linux/arm64"] + (["darwin/arm64"] if "darwin" in canfile.get("build", {}) else [])


README_BEGIN = "<!-- cans:begin (generated by ci/hub.py readme from recipes/*/Canfile; don't edit) -->"
README_END = "<!-- cans:end -->"


# The README is reviewed with each pull request and read on GitHub: only the characters that
# could make a table cell, a link, a tag or emphasis are escaped, so its source stays readable.
README_ESCAPED = {c: f"&#{ord(c)};" for c in "&<>|[]`*_\\"}


def readme_text(s, limit=LIMITS["other"]):
    return "".join(README_ESCAPED.get(c, c) for c in clean(s, limit))


def readme_table(recipes):
    """The README's table of the recipes' cans: what each is and may access, from its Canfile."""
    rows = ["| Can | What it is | Network | Files | Receives | Builds |", "|---|---|---|---|---|---|"]
    for name in sorted(os.listdir(recipes)):
        path = os.path.join(recipes, name, "Canfile")
        if not os.path.isfile(path):
            continue
        if not NAME.fullmatch(name):
            raise Refused(f"recipe name {clean(name, 80)!r} is not a can name")
        with open(path, "rb") as f:
            canfile = tomllib.load(f)
        a = {r["kind"]: r for r in access(rights_of_canfile(canfile), args_of_canfile(canfile))}
        net = a["network"]
        files = [a[k]["text"] for k in ("files read", "files written") if a[k]["state"] != "none"]

        def one(x):
            if TOKEN.fullmatch(x.replace("/", "").replace("~", "").replace("*", "")):
                return f"`{x}`"
            m = re.fullmatch(r"the host in \$([A-Z_][A-Z0-9_]*)(?: \(its port in \$([A-Z_][A-Z0-9_]*)\))?", x)
            if not m:
                return readme_text(x)
            return f"the host in `${m.group(1)}`" + (f" (its port in `${m.group(2)}`)" if m.group(2) else "")

        def cell(items):
            return ", ".join(one(x) for x in items)

        rows.append(
            "| " + " | ".join([
                f"[`{name}`]({SITE}{name}/) ([recipe](recipes/{name}/Canfile))",
                readme_text(canfile.get("description", ""), LIMITS["description"]),
                {"none": "none", "broad": "any host"}.get(net["state"]) or cell(net["items"]),
                "; ".join(readme_text(t) for t in files) or "none of yours",
                cell(a["variables"]["items"]) or "none",
                ", ".join(readme_text(platform_name(p)) for p in platforms_of_canfile(canfile)),
            ]) + " |"
        )
    return "\n".join(rows)


def readme(recipes, path, check=False):
    """Writes the table between the README's markers; with `check`, only says if it's current."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if text.count(README_BEGIN) != 1 or text.count(README_END) != 1:
        raise Refused(f"{path}: needs one {README_BEGIN!r} and one {README_END!r}")
    head, rest = text.split(README_BEGIN)
    _, tail = rest.split(README_END)
    new = f"{head}{README_BEGIN}\n{readme_table(recipes)}\n{README_END}{tail}"
    if check:
        if new != text:
            raise Refused(f"{path}: the table of cans is out of date: run python3 -I ci/hub.py readme --recipes {recipes} {path}")
        return
    with open(path, "w", encoding="utf-8") as f:
        f.write(new)


RFC3339 = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:Z|[+-]\d\d:\d\d)")


def utc(iso):
    """An RFC 3339 time in UTC with Z, so times from git (local offsets) and from reports
    compare as text."""
    import datetime

    t = datetime.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return t.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def releases_of(recipe_dir):
    """{version: when it was released}: for each version a recipe ever had, the time of the
    earliest commit that set it (git). A release is that commit, not a rebuild: a recipe edit
    that keeps the version (its `[about]`, a relock) changes nothing here. {} outside git."""
    def git(*args):
        return subprocess.run(["git", "-C", recipe_dir, *args], capture_output=True, text=True)

    log = git("log", "--format=%H %cI", "-G", "^version *=", "--", "Canfile")
    if log.returncode != 0:
        return {}
    out = {}
    for line in log.stdout.splitlines():  # newest first: the earliest per version wins
        sha, _, when = line.partition(" ")
        if not COMMIT.fullmatch(sha) or not RFC3339.fullmatch(when):
            continue
        shown = git("show", f"{sha}:./Canfile")
        if shown.returncode != 0:
            continue
        try:
            version = str(tomllib.loads(shown.stdout).get("version", ""))
        except tomllib.TOMLDecodeError:
            continue
        if TOKEN.fullmatch(version):
            out[version] = utc(when)
    return out


def entry(name, recipe_dir, facts_dir, commit, released=releases_of):
    """The catalog entry (spec/catalog-format.md §4) of one can, from its facts and recipe,
    plus what only the page needs."""
    with open(os.path.join(recipe_dir, "Canfile"), "rb") as f:
        canfile = tomllib.load(f)
    if canfile.get("name") != name:
        raise Refused(f"{name}: the Canfile names {clean(canfile.get('name'), 64)!r}")
    if name in CANX_RESERVED:
        raise Refused(f"{name}: a name canx reserves for its commands ({', '.join(sorted(CANX_RESERVED))})")
    # The version goes into commands and code blocks: letters, digits and ._+- only.
    if not TOKEN.fullmatch(str(canfile.get("version", ""))):
        raise Refused(f"{name}: version {clean(canfile.get('version'), 64)!r} isn't 1-64 of A-Za-z0-9._+-")
    files = sorted(
        f for f in os.listdir(facts_dir) if f.endswith(".json") and "-" in f[:-5] and not f.startswith("client-check-")
    )
    facts = {}
    for f in files:
        os_, _, arch = f[:-5].partition("-")
        platform = f"{os_}/{arch}"
        if not PLATFORM.fullmatch(platform):
            raise Refused(f"{name}: odd platform file {clean(f, 80)!r}")
        facts[platform] = read_json(os.path.join(facts_dir, f))
    if not facts:
        raise Refused(f"{name}: no facts (cant inspect --json of the pulled can)")
    first = facts[sorted(facts)[0]]
    for platform, j in facts.items():
        where = f"{name} ({platform})"
        if j.get("schema") != 1:
            raise Refused(f"{where}: cant inspect --json schema {j.get('schema')!r}, not 1")
        if j.get("source", {}).get("kind") != "can":
            raise Refused(f"{where}: not a can")
        if j.get("name") != name or j.get("version") != canfile.get("version"):
            raise Refused(
                f"{where}: the can is {clean(j.get('name'), 64)} {clean(j.get('version'), 64)}, "
                f"the Canfile {name} {clean(canfile.get('version'), 64)}"
            )
        if j.get("platform") != platform:
            raise Refused(f"{where}: inspected on {clean(j.get('platform'), 40)!r}")
        if j.get("rights") != first.get("rights"):
            raise Refused(f"{name}: its platforms' labels differ")
        sig = j.get("signature") or {}
        if sig.get("signer") != SIGNER or sig.get("issuer") != ISSUER:
            raise Refused(f"{where}: not signed by {SIGNER}")
        pin = j.get("pin") or {}
        if pin.get("index") != first.get("pin", {}).get("index"):
            raise Refused(f"{name}: its platforms were pulled from different indexes")
        digest(pin.get("index"))
        digest(pin.get("manifest"))
    rights = first.get("rights") or {}
    diff = label_differences(canfile, rights)
    if diff:
        raise Refused(f"{name}: the Canfile's label differs from the published can's: " + "; ".join(diff))
    about = about_of(canfile)
    category, keywords, homepage = about["category"], about["keywords"], about["homepage"]
    upstream, home_guess = upstream_of(canfile.get("build", {}))
    version = canfile["version"]

    versions_file = os.path.join(facts_dir, "versions.json")
    versions = read_json(versions_file) if os.path.exists(versions_file) else []
    def registry_platforms(v):
        """A version's platforms as the registry lists them: platform, manifest, size."""
        out = []
        for p in v.get("platforms") or []:
            if not PLATFORM.fullmatch(str(p.get("platform", ""))):
                raise Refused(f"{name}: odd platform {clean(p.get('platform'), 40)!r} in versions.json")
            size = p.get("size")
            out.append(
                {"platform": p["platform"], "manifest": digest(p.get("manifest"))}
                | ({"size": size} if isinstance(size, int) and size >= 0 else {})
            )
        return out

    sizes = {}
    for v in versions:
        if v.get("version") == version and v.get("index") == first["pin"]["index"]:
            sizes = {p["platform"]: p for p in registry_platforms(v)}
    releases = released(recipe_dir)
    versions = [
        {"version": clean(v["version"], 64), "index": digest(v["index"]), "platforms": registry_platforms(v)}
        | ({"released": releases[v["version"]]} if v.get("version") in releases else {})
        for v in versions
        if v.get("version") != version
    ]
    platforms = []
    for platform in sorted(facts):
        j = facts[platform]
        sbom = j.get("sbom") or {}
        platforms.append(
            {
                "platform": platform,
                "manifest": j["pin"]["manifest"],
                **(
                    {"size": sizes[platform]["size"]}
                    if sizes.get(platform, {}).get("manifest") == j["pin"]["manifest"] and "size" in sizes[platform]
                    else {}
                ),
                **({"built": clean(sbom["built"], 40)} if sbom.get("built") else {}),
                "reports": [
                    {
                        "label": clean(r.get("label"), 64),
                        "tool": clean(r.get("tool"), 128),
                        "started": clean(r.get("started"), 40),
                        "results": int(r.get("summary", {}).get("results", 0)),
                        "levels": {
                            clean(k, 16): int(v) for k, v in r.get("summary", {}).get("levels", {}).items()
                        },
                        "severities": {
                            clean(k, 16): int(v)
                            for k, v in r.get("summary", {}).get("severities", {}).items()
                        },
                        # A scan that didn't cover everything (cant 0.0.68 keeps its reasons):
                        # never shown as clean. Only present when there are reasons.
                        **({"incomplete": [clean(x, 200) for x in r["summary"]["incomplete"][:5]
                                           if isinstance(x, str)]}
                           if isinstance(r.get("summary", {}).get("incomplete"), list)
                           and r["summary"]["incomplete"] else {}),
                    }
                    for r in j.get("reports") or []
                    if r.get("signer") == SIGNER
                ],
            }
        )
    versions.insert(
        0,
        {"version": version, "index": first["pin"]["index"], "platforms": platforms}
        | ({"released": releases[version]} if version in releases else {}),
    )

    tags_file = os.path.join(facts_dir, "tags.json")
    tags = read_json(tags_file) if os.path.exists(tags_file) else {"latest": version}
    tags = {clean(k, 64): clean(v, 64) for k, v in tags.items()}

    sbom_of = facts.get("linux/amd64", first).get("sbom") or {}
    copyleft = sorted({clean(c, 128) for j in facts.values() for c in (j.get("sbom") or {}).get("copyleft", [])})
    test = canfile.get("test") or {}
    passes = (canfile.get("env") or {}).get("pass", [])
    e = {
        "name": name,
        "description": clean(first.get("description") or canfile.get("description"), LIMITS["description"]),
        **({"title": about["title"]} if about["title"] else {}),
        **({"variables": about["variables"]} if about["variables"] else {}),
        **({"category": category} if category else {}),
        **({"keywords": keywords} if keywords else {}),
    }
    home = homepage or home_guess
    if home and safe_url(home):
        e["homepage"] = home
    if upstream:
        e["upstream"] = {k: clean(v, 256) for k, v in upstream.items()}
    e.update(
        {
            "latest": version,
            "tags": tags,
            "versions": versions,
            "rights": rights,
            "label": [
                {"text": clean(line.get("text"), 256), "notable": bool(line.get("notable"))}
                for line in first.get("label") or []
            ],
            "signer": {"identity": SIGNER, "issuer": ISSUER},
            "sbom": {
                k: int(sbom_of.get(k, 0)) for k in ("files", "bytes", "packages", "licensed")
            }
            | {"licenses": {clean(k, 128): int(v) for k, v in (sbom_of.get("licenses") or {}).items()}},
            "copyleft": copyleft,
            "tests": [clean(c.get("tool"), 64) for c in test.get("call", []) if isinstance(c, dict)],
            "recipe": {"url": f"{REPO}/blob/{commit}/recipes/{name}/Canfile"},
        }
    )
    page = {
        "mcp": bool(test.get("mcp")),
        "env": [v for v in passes if isinstance(v, str) and ENV_VAR.fullmatch(v)],
        "preset": clean(first.get("preset"), 32) if first.get("preset") else None,
        "args": args_of_canfile(first if isinstance(first.get("args"), dict) else canfile),
        "operand": (canfile.get("args") or {}).get("operands") if (canfile.get("args") or {}).get("operands") in OPERANDS else None,
        "checks": client_checks(facts_dir),
        "supply": supply_facts(name, recipe_dir, canfile, facts),
        "sboms": {p: {k: int((j.get("sbom") or {}).get(k, 0)) for k in ("files", "bytes", "packages", "licensed")}
                  for p, j in facts.items() if j.get("sbom")},
    }
    return e, page


def catalog(recipes, facts, commit, generated, skip_unpublished=False, released=releases_of):
    """The catalog (spec/catalog-format.md) and, per can, what only its page needs."""
    if not COMMIT.fullmatch(commit):
        raise Refused(f"--commit {clean(commit, 60)!r} is not a commit")
    cans, pages, missing = [], {}, []
    for name in sorted(os.listdir(recipes)):
        if not os.path.isfile(os.path.join(recipes, name, "Canfile")):
            continue
        if not NAME.fullmatch(name):
            raise Refused(f"recipe name {clean(name, 80)!r} is not a can name")
        fdir = os.path.join(facts, name)
        if not os.path.isdir(fdir):
            if skip_unpublished:
                missing.append(name)
                continue
            raise Refused(f"{name}: no facts; is it published?")
        e, page = entry(name, os.path.join(recipes, name), fdir, commit, released)
        cans.append(e)
        pages[name] = page
    cat = {
        "catalog_version": 1,
        "publisher": {"name": "Cantainer", "namespace": NAMESPACE, "url": SITE},
        "generated": generated,
        "cans": cans,
    }
    check_catalog(cat)
    return cat, pages, missing


def check_catalog(cat):
    """spec/catalog-format.md §2-4, as a reader checks them."""
    text = json.dumps(cat, ensure_ascii=False)
    if len(text.encode()) > MAX_BYTES:
        raise Refused("the catalog is over 5 MiB")
    if cat.get("catalog_version") != 1:
        raise Refused("catalog_version is not 1")
    cans = cat["cans"]
    if len(cans) > MAX_CANS:
        raise Refused("over 1,000 cans")
    names = [c["name"] for c in cans]
    if names != sorted(set(names)):
        raise Refused("cans are not sorted by name, or a name repeats")

    def strings(v, path):
        if isinstance(v, str):
            if CONTROL.search(v):
                raise Refused(f"{path}: a control character")
            limit = LIMITS["url"] if path.endswith(("url", "homepage")) else LIMITS["other"]
            if len(v) > limit:
                raise Refused(f"{path}: over {limit} characters")
        elif isinstance(v, dict):
            for k, x in v.items():
                strings(k, path + ".key")
                strings(x, f"{path}.{k}")
        elif isinstance(v, list):
            for i, x in enumerate(v):
                strings(x, f"{path}[{i}]")

    strings(cat, "catalog")
    for c in cans:
        if not NAME.fullmatch(c["name"]) or len(c["description"]) > LIMITS["description"]:
            raise Refused(f"{c['name']}: name or description out of limits")
        if c["latest"] not in [v["version"] for v in c["versions"]]:
            raise Refused(f"{c['name']}: latest isn't among its versions")
        for k in ("homepage",):
            if k in c and safe_url(c[k]) is None:
                raise Refused(f"{c['name']}: {k} is not an https:// URL")
        if "title" in c and not (isinstance(c["title"], str) and 1 <= len(c["title"]) <= 60):
            raise Refused(f"{c['name']}: title out of limits")
        variables = c.get("variables", [])
        names = [v.get("name") for v in variables]
        if len(variables) > 32 or names != sorted(set(names)) or not all(
            isinstance(n, str) and ENV_VAR.fullmatch(n) for n in names
        ) or any(len(v.get("description") or "") > 200 or not isinstance(v.get("required", False), bool) for v in variables):
            raise Refused(f"{c['name']}: variables out of limits, unsorted or repeated")


# ---- Pages ------------------------------------------------------------------------------------


def front(title, description, hide=("navigation",), jsonld=None):
    """YAML front matter: JSON strings are valid YAML, so nothing in them can escape."""
    # Templates escape these, but no template has to: the characters that make markup go.
    def plain(s, limit):
        return re.sub(r"[<>&]", "", clean(s, limit + 20))[:limit]

    lines = ["---", f"title: {json.dumps(plain(title, 120))}", f"description: {json.dumps(plain(description, 160))}"]
    if jsonld is not None:
        # Written raw into <script type="application/ld+json"> by overrides/main.html. JSON
        # (a JSON string is a YAML string) with <, > and & as \u escapes: nothing in it can end
        # the element or change how the HTML parser reads it ("</script", "<!--").
        ld = json.dumps(jsonld, ensure_ascii=False)
        for c, esc in (("<", "\\u003c"), (">", "\\u003e"), ("&", "\\u0026")):
            ld = ld.replace(c, esc)
        lines.append(f"jsonld: {json.dumps(ld)}")
    if hide:
        lines.append("hide:")
        lines += [f"  - {x}" for x in hide]
    return "\n".join(lines + ["---", ""])


def network_of(rights):
    n = rights.get("network")
    return "none" if n is None else "any" if n == "any" else "hosts"


# How the pages name platforms; others are shown as they are (os/arch).
PLATFORM_NAMES = {
    "linux/amd64": "Linux x86-64",
    "linux/arm64": "Linux arm64",
    "darwin/arm64": "macOS Apple silicon",
}


def platform_name(p):
    return PLATFORM_NAMES.get(p, p)


def platform_tags(platforms):
    """Raw HTML: one tag per platform, in a fixed order (Linux first)."""
    return " ".join(
        f'<span class="hub-badge hub-platform" title="{h(p)}">{h(platform_name(p))}</span>'
        for p in sorted(platforms, key=lambda p: (p.startswith("darwin"), p))
    )


def badges(e):
    rights = e["rights"]
    net = {"none": "no network", "hosts": "named hosts only", "any": "any host"}[network_of(rights)]
    out = [(net, network_of(rights) == "any")]
    if rights.get("write"):
        out.append(("writes files", any(not p.startswith("$CWD") for p in rights["write"])))
    else:
        out.append(("writes no files", False))
    if rights.get("exec") or rights.get("cants"):
        out.append(("runs other programs", True))
    return out


def released_of(e):
    """When the latest version was released (its recipe's git history), or None if unknown."""
    return e["versions"][0].get("released")


def when(iso, verb="Released"):
    """A date hub.js turns into "Released 3 days ago"; the date itself without JavaScript."""
    return f'<time datetime="{h(iso)}" data-verb="{h(verb)}">{h(verb)} {h(iso[:10])}</time>'


def human_size(n):
    for unit in ("bytes", "kB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1000


def signed_badge():
    return f'<span class="hub-signed" title="Signed by {h(SIGNER)}">Signed by cantainer/cans</span>'


def card(e, link, community=False):
    """One can in a list: raw HTML, every value escaped; hub.js reads data-can to filter and
    sort, and turns the <time> into "Released 3 days ago". A community can is named
    SOURCE/NAME, with the community badge instead of Cantainer's signature."""
    b = "".join(
        f'<span class="hub-badge{" hub-notable" if notable else ""}">{h(t)}</span>'
        for t, notable in badges(e)
    )
    released = released_of(e)
    meta = [h(category_title(e.get("category") or OTHER))]
    if released:
        meta.append(when(released))
    key = f'{e["source"]}/{e["name"]}' if community else e["name"]
    mark = community_badge(e) if community else signed_badge()
    return (
        f'<li class="hub-can{" hub-community-can" if community else ""}" data-can="{h(key)}">'
        '<span class="hub-icon" aria-hidden="true"></span><span class="hub-body">'
        f'<span class="hub-title"><a href="{h(link)}"><strong>{h(key)}</strong></a> '
        + (f'<span class="hub-display">{h(e["title"])}</span> ' if e.get("title") and e["title"] != e["name"] else "")
        + f'<span class="hub-version">{h(e["latest"])}</span> {mark}</span>'
        f'<span class="hub-description">{h(e["description"])}</span>'
        f'<span class="hub-badges">{b}'
        f'{platform_tags(p["platform"] for p in e["versions"][0].get("platforms", []))}</span>'
        f'<span class="hub-meta">{" · ".join(meta)}</span></span></li>'
    )


def grouped(cans):
    groups = {}
    for e in cans:
        groups.setdefault(e.get("category") or OTHER, []).append(e)
    order = [c for c in CATEGORIES if c in groups] + ([OTHER] if OTHER in groups else [])
    return [(c, groups[c]) for c in order]


def category_title(c):
    return CATEGORIES.get(c, OTHER)


HOME_TITLE = "A catalog of sandboxed MCP servers, AI models and CLI tools"
HOME_DESCRIPTION = ("Signed MCP servers, local AI models and CLI tools that run with only the files, "
                    "network and secrets they declare, on Linux and macOS, without Docker.")


DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def read_quarantine(path, recipes):
    """factory/quarantine.toml: {name: entry}, each a recipe, once, with versions, a reason and
    a date (the rules `cant factory reconcile --quarantine` checks too)."""
    if not path:
        return {}
    with open(path, "rb") as f:
        conf = tomllib.load(f)
    unknown = set(conf) - {"can"}
    if unknown:
        raise Refused(f"{path}: unknown keys {sorted(unknown)}")
    out = {}
    for c in conf.get("can", []):
        name = c.get("name") if isinstance(c, dict) else None
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise Refused(f"{path}: {clean(str(name), 80)!r} isn't a can name")
        if not os.path.isfile(os.path.join(recipes, name, "Canfile")):
            raise Refused(f"{path}: {name} isn't a recipe")
        if name in out:
            raise Refused(f"{path}: {name} is listed twice")
        extra = set(c) - {"name", "versions", "reason", "since", "advisories", "instead"}
        if extra:
            raise Refused(f"{path}: {name}: unknown keys {sorted(extra)}")
        versions, reason, since = c.get("versions"), c.get("reason"), c.get("since")
        if not isinstance(versions, list) or not versions or not all(isinstance(v, str) and v.strip() for v in versions):
            raise Refused(f"{path}: {name}: versions must name at least one version")
        if not isinstance(reason, str) or not reason.strip():
            raise Refused(f"{path}: {name}: a reason is required")
        if not isinstance(since, str) or not DATE.fullmatch(since):
            raise Refused(f"{path}: {name}: since must be YYYY-MM-DD")
        advisories = c.get("advisories", [])
        if not isinstance(advisories, list) or not all(isinstance(a, str) for a in advisories):
            raise Refused(f"{path}: {name}: advisories must be a list of ids")
        instead = c.get("instead")
        if instead is not None and (not isinstance(instead, str) or not NAME.fullmatch(instead)
                                    or instead == name
                                    or not os.path.isfile(os.path.join(recipes, instead, "Canfile"))):
            raise Refused(f"{path}: {name}: instead must be another recipe")
        out[name] = {"versions": [v.strip() for v in versions], "reason": reason, "since": since,
                     "advisories": advisories, "instead": instead}
    return out


def quarantined_of(cat, quarantine):
    """Takes the cans whose published version is quarantined out of the catalog: the catalog
    without them, and [(entry, quarantine)] for their pages."""
    def bare(v):
        return v[1:] if v.startswith("v") else v
    kept, out = [], []
    for e in cat["cans"]:
        q = quarantine.get(e["name"])
        if q and bare(e["latest"]) in {bare(v) for v in q["versions"]}:
            out.append((e, q))
        else:
            kept.append(e)
    return dict(cat, cans=kept), out


def quarantine_banner(e, q):
    """The top of a quarantined can's page: why, since when, what instead, what it means."""
    out = ['!!! danger "Quarantined"', "",
           f"    {md(e['latest'])} was quarantined on {md(q['since'])}: {md(q['reason'], 300)}", ""]
    if q["advisories"]:
        out += ["    Advisories: " + ", ".join(span(a) for a in q["advisories"][:20]) + ".", ""]
    if q["instead"]:
        out += [f"    Use [{md(q['instead'])}](../{h(q['instead'])}/) instead.", ""]
    out += ["    It is no longer listed on Can Hub or in its catalog, so `cant search` doesn't show it. "
            "Copies already pulled still run: quarantine doesn't revoke them, and `cant` doesn't check it. "
            "This page stays for the record.", ""]
    return out


def home_of(cat, featured_file, facts, recipes):
    """What the home page shows beyond the list: the featured cans (hub/featured.toml) that are
    published, and the approval the collect job recorded (FACTS/first-run.json), if it is of
    the can's current version. A featured name that isn't a recipe stops the build."""
    names = {e["name"]: e for e in cat["cans"]}
    home = {"featured": [], "first_run": None}
    if not featured_file:
        return home
    with open(featured_file, "rb") as f:
        conf = tomllib.load(f)
    for name in conf.get("featured", []):
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise Refused(f"{featured_file}: {clean(name, 80)!r} isn't a can name")
        if name in names:
            home["featured"].append(name)
        elif os.path.isfile(os.path.join(recipes, name, "Canfile")):
            print(f"hub: featured {name} isn't published yet; left out", file=sys.stderr)
        else:
            raise Refused(f"{featured_file}: featured {name} isn't a recipe")
    shown = os.path.join(facts, "first-run.json") if facts else None
    want = conf.get("first_run")
    if shown and os.path.isfile(shown) and want in names:
        j = read_json(shown)
        lines = [clean(l, 400) for l in str(j.get("output", "")).split("\n")][:20]
        if j.get("name") == want and j.get("version") == names[want]["latest"] and any(lines):
            home["first_run"] = {"name": want, "version": names[want]["latest"], "lines": lines}
    return home


def counts(cans):
    """The numbers the home page states, each from the catalog. hub_check.py counts again."""
    return {
        "cans": len(cans),
        "mcp": sum(1 for e in cans if e.get("category") == "mcp-server"),
        "offline": sum(1 for e in cans if network_of(e["rights"]) == "none"),
        "macos": sum(1 for e in cans if any(p["platform"].startswith("darwin") for p in e["versions"][0]["platforms"])),
    }


def count(key, n, one, many):
    """A number hub_check.py can find and recount: <strong data-hub-count="KEY">N</strong>."""
    return f'<strong data-hub-count="{key}">{n}</strong> {one if n == 1 else many}'


def hub_page(cat, home=None, topics=(), community=()):
    """The home page: what Can Hub is, three ways in, the counts, a real approval, the featured
    cans; then the search (filters on the left, results with their count and order on the
    right, like a registry's search). Without JavaScript the search is the full list, by name,
    and the categories as links."""
    home = home or {"featured": [], "first_run": None}
    cans = sorted(cat["cans"], key=lambda e: e["name"])
    by_name = {e["name"]: e for e in cans}
    n = counts(cans)
    links = " · ".join(
        f'<a href="category/{h(c if c in CATEGORIES else "other")}/">{h(category_title(c))}</a> ({len(g)})'
        for c, g in grouped(cans)
    )
    out = [
        front(HOME_TITLE, HOME_DESCRIPTION, hide=("navigation", "toc"), jsonld=site_jsonld(cat)),
        f"# {HOME_TITLE}",
        "",
        '<p class="hub-lead">Can Hub, the Cantainer Hub, lists <strong>cans</strong>: programs packed with their '
        "libraries and a <strong>label</strong>, the files, network hosts and environment variables they may use. "
        "Cantainer enforces the label with the kernel on Linux (Landlock and seccomp) and with macOS's own "
        "sandbox (Seatbelt) on Apple silicon: no Docker, no daemon, no virtual machine. "
        "You see the label and approve it once before a can runs.</p>",
        "",
        '<p class="hub-actions">'
        f'<a class="md-button md-button--primary" href="{DOCS}getting-started/install/">Install Cantainer</a> '
        '<a class="md-button" href="category/mcp-server/">Browse MCP servers</a> '
        f'<a class="md-button" href="{REPO}#recipes">Publish a can</a></p>',
        "",
        '<p class="hub-counts">'
        + ", ".join([count("cans", n["cans"], "can", "cans"), count("mcp", n["mcp"], "MCP server", "MCP servers"),
                     count("offline", n["offline"], "with no network", "with no network"),
                     count("macos", n["macos"], "built for macOS too", "built for macOS too")])
        + ". Each built from a public recipe, signed by its build and scanned.</p>",
        "",
    ]
    shown = home.get("first_run")
    if shown:
        e = by_name[shown["name"]]
        out += [
            '<div class="hub-first-run" markdown>',
            "",
            f'**A first run.** What <code>cant approve {h(e["name"])}</code> printed when this site '
            f"was built ({h(e['name'])} {h(e['latest'])}, as CI ran it). `!` marks what deserves a second look:",
            "",
            '<pre class="hub-console"><code>' + h(f"$ cant approve {e['name']}") + "\n"
            + "\n".join(h(l) for l in shown["lines"]) + "</code></pre>",
            "",
            f'Then <code>canx {h(e["name"])}</code> runs it, or an MCP client does: [its page]({h(e["name"])}/).',
            "",
            "</div>",
            "",
        ]
    if home.get("featured"):
        out += ["## Featured", "", '<ul class="hub-list hub-featured">',
                *[card(by_name[x], f"{x}/") for x in home["featured"]], "</ul>", ""]
    if topics:
        out += ["## Topics", "", '<ul class="hub-topics">',
                *[f'<li><a href="{h(t["slug"])}/">{h(t["title"])}</a> <span>{h(t["description"])}</span></li>' for t in topics],
                "</ul>", ""]
    out += [
        "## All cans",
        "",
        f'<p class="hub-nojs">Browse by category: {links}</p>',
        "",
        '<form class="hub-search" role="search">',
        '<div class="hub-layout">',
        filters(cans + list(community)),
        '<div class="hub-results">',
        '<div class="hub-bar hub-js" hidden>',
        '<input type="search" name="q" placeholder="Search cans" aria-label="Search cans">',
        f'<span class="hub-count" aria-live="polite">{len(cans) + len(community)} cans</span>',
        '<label>Sort by <select name="sort">'
        '<option value="">Best match</option><option value="name">Name</option>'
        '<option value="released">Recently released</option></select></label>',
        "</div>",
        '<ul class="hub-list hub-all">',
        *[card(e, f"{e['name']}/") for e in cans],
        # Community cans after Cantainer's, badged; hub.js keeps them after Cantainer's in every order.
        *[card(c, community_link(c), community=True) for c in community],
        "</ul>",
        '<p class="hub-empty" hidden>No can matches.</p>',
        "</div>",
        "</div>",
        "</form>",
        "",
        "[How Can Hub works](about.md) · [Community cans](community/) · [Releases (Atom feed)](feed.xml) · "
        "[The catalog as JSON](index.json)",
        "",
    ]
    return "\n".join(out)


def filters(cans):
    """The filter panel, shown by hub.js. Values and labels are fixed words or counts;
    nothing from a recipe."""
    def count(pred):
        return sum(1 for e in cans if pred(e))

    def boxes(name, title, options):
        rows = "".join(
            f'<label><input type="checkbox" name="{h(name)}" value="{h(v)}"> {h(t)} '
            f'<span class="hub-n">{n}</span></label>'
            for v, t, n in options
        )
        return f"<fieldset><legend>{h(title)}</legend>{rows}</fieldset>"

    def radios(name, title, options):
        rows = "".join(
            f'<label><input type="radio" name="{h(name)}" value="{h(v)}"{" checked" if not v else ""}> {h(t)}</label>'
            for v, t in options
        )
        return f"<fieldset><legend>{h(title)}</legend>{rows}</fieldset>"

    plats = sorted(
        {p["platform"] for e in cans for p in e["versions"][0]["platforms"]},
        key=lambda p: (p.startswith("darwin"), p),
    )
    return "".join(
        [
            '<aside class="hub-filters hub-js" hidden>',
            boxes("category", "Category", [
                (c, category_title(c), len(g)) for c, g in grouped(cans)
            ]),
            boxes("platform", "Platform", [
                (p, platform_name(p), count(lambda e, p=p: p in [x["platform"] for x in e["versions"][0]["platforms"]]))
                for p in plats
            ]),
            radios("network", "Network", [("", "Any"), ("none", "No network"), ("hosts", "Named hosts only"), ("any", "Any host")]),
            radios("writes", "Writes files", [("", "Any"), ("no", "No"), ("yes", "Yes")]),
            "</aside>",
        ]
    )


def code(lang, text):
    """A fenced block: Markdown and the highlighter treat its lines as text. Every value in
    `text` is a can name, version, variable name or fixed word, checked by a pattern."""
    return f"```{lang}\n{text}\n```"


KINDS = {"mcp-server": "MCP server", "security": "security tool", "ai-model": "AI model"}
ALT_NAME = "Cantainer Hub"  # "Can Hub" alone is also a CAN-bus hardware term


def site_jsonld(cat):
    """The site itself, with both its names, for the homepage."""
    return {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "name": "Can Hub",
        "alternateName": [ALT_NAME, "Cantainer Can Hub"],
        "url": CANONICAL,
        "description": "Signed, sandboxed cans (MCP servers, tools and AI models) that run with only "
        "the files, network and programs their label grants, enforced by Cantainer.",
        "publisher": {"@type": "Organization", "name": "Cantainer", "url": DOCS.rsplit("latest/", 1)[0]},
    }
TITLE_MAX = 70  # before the theme's " - Can Hub"


def upstream_label(e):
    """How people know what a can runs: its npm or PyPI package, or its GitHub repository."""
    u = e.get("upstream") or {}
    if u.get("type") in ("npm", "pypi") and u.get("name"):
        return clean(u["name"], 80)
    m = re.match(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)$", e.get("homepage") or "")
    return m.group(1) if m else None


def seo_title(e):
    """A title people search with: the can, what it runs, and what kind of thing it is."""
    name, kind = e["name"], KINDS.get(e.get("category"), "tool")
    offline = " (no network)" if network_of(e["rights"]) == "none" else ""
    label = e.get("title") or upstream_label(e)
    for t in (
        f"{name}: {label}, sandboxed {kind}{offline}" if label and label != name else None,
        f"{name}: {label}, sandboxed {kind}" if label and label != name else None,
        f"{name}: sandboxed {kind}{offline}",
        f"{name}: sandboxed {kind}",
    ):
        if t and len(t) <= TITLE_MAX:
            return t
    return name[:TITLE_MAX]


def seo_description(e):
    """At most 160 characters: what it does, what it may touch, how to run it."""
    rights = ", ".join(t for t, _ in badges(e))
    desc = clean(e["description"], 300).rstrip(".")
    tail = f". Sandboxed: {rights}. Run it with canx {e['name']}."
    if len(desc) + len(tail) > 160:
        tail = f". Sandboxed: {rights}."
    if len(desc) + len(tail) > 160:
        desc = desc[: 160 - len(tail) - 1].rstrip() + "…"
    return desc + tail


def can_jsonld(e):
    """schema.org facts for search engines, every value from the catalog."""
    name = e["name"]
    systems = sorted({"macOS" if p["platform"].startswith("darwin") else "Linux"
                      for p in e["versions"][0]["platforms"]})
    app = {
        "@type": "SoftwareApplication",
        "name": name,
        "description": clean(e["description"], 300),
        "softwareVersion": e["latest"],
        "applicationCategory": "DeveloperApplication",
        "operatingSystem": ", ".join(systems),
        "url": f"{CANONICAL}{name}/",
        "downloadUrl": f"{REPO}/pkgs/container/{name}",
        "isAccessibleForFree": True,
        "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
        "publisher": {"@type": "Organization", "name": "Cantainer", "url": DOCS.rsplit("latest/", 1)[0]},
    }
    if e.get("homepage"):
        app["isBasedOn"] = e["homepage"]
    if released_of(e):
        app["datePublished"] = released_of(e)[:10]
    crumbs = [("Can Hub", CANONICAL)]
    if e.get("category"):
        crumbs.append((category_title(e["category"]), f"{CANONICAL}category/{e['category']}/"))
    crumbs.append((name, f"{CANONICAL}{name}/"))
    trail = {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i + 1, "name": t, "item": u} for i, (t, u) in enumerate(crumbs)
        ],
    }
    return {"@context": "https://schema.org", "@graph": [app, trail]}


def can_head(e, tab, up):
    """The top of a can's pages: icon, name, signed badge, facts, description, and the tabs
    (Overview, Tags) as links, each tab its own page. `up` leads from the page to the can's."""
    name = e["name"]
    facts = [f'<span class="hub-version">{h(e["latest"])}</span>', signed_badge()]
    if e.get("category"):
        facts.append(f'<a href="{up}../category/{h(e["category"])}/">{h(category_title(e["category"]))}</a>')
    released = released_of(e)
    if released:
        facts.append(when(released))
    plats = platform_tags(p["platform"] for p in e["versions"][0]["platforms"])
    tabs = "".join(
        f'<a href="{href}"{" aria-current=\"page\"" if key == tab else ""}>{label}</a>'
        for key, label, href in (("overview", "Overview", f"{up}"), ("tags", "Tags", f"{up}tags/"),
                                 ("supply-chain", "Supply chain", f"{up}supply-chain/"))
    )
    return [
        '<div class="hub-head">',
        '<span class="hub-icon hub-icon-large" aria-hidden="true"></span>',
        "<div>",
        f'<h1 id="{h(name)}">{h(e.get("title") or name)}</h1>',
        *([f'<p class="hub-name"><code>{h(name)}</code></p>'] if e.get("title") and e["title"] != name else []),
        f'<p class="hub-facts">{" · ".join(facts)}</p>',
        f'<p class="hub-head-description">{h(e["description"])}</p>',
        f'<p class="hub-badges">{plats}</p>',
        "</div>",
        "</div>",
        f'<nav class="hub-tabs" aria-label="{h(name)}">{tabs}</nav>',
        "",
    ]


def run_box(e, page):
    """The box beside the page: the commands to copy, as a registry shows its pull command."""
    name = e["name"]
    out = [
        '<aside class="hub-rail" markdown>',
        "",
        "**Run this can**",
        "",
        code("sh", f"canx {name}"),
        "",
        "Approve its label first, once, in a terminal:",
        "",
        code("sh", f"cant approve {name}"),
        "",
    ]
    if page["mcp"]:
        out += ["**Claude Code**", "", code("sh", claude_command(name, page["env"], operand=page.get("operand"))), "",
                "[Other MCP clients](#run-it)", ""]
    out += [
        f"Pin it: [{len(e['versions'])} version{'s' if len(e['versions']) != 1 else ''}](tags/)",
        "",
        "</aside>",
        "",
    ]
    return out


def also_known_as(e):
    """How people know what a can runs, as Markdown links: its npm or PyPI package (at the
    version built) and its upstream repository."""
    out = []
    u = e.get("upstream") or {}
    if u.get("type") in ("npm", "pypi") and u.get("name"):
        home = {"npm": "https://www.npmjs.com/package/", "pypi": "https://pypi.org/project/"}[u["type"]]
        url = safe_url(home + urllib.parse.quote(u["name"], safe="@/") + ("/" if u["type"] == "pypi" else ""))
        out.append(f"[{md(u['name'], 200)}]({url}) {md(u.get('version', ''), 64)} ({'npm' if u['type'] == 'npm' else 'PyPI'})")
    m = re.match(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/?$", e.get("homepage") or "")
    if m:
        out.append(f"[{md(m.group(1))}]({safe_url(e['homepage'])}) on GitHub")
    elif e.get("homepage"):
        out.append(f"[{md(e['homepage'], 200)}]({safe_url(e['homepage'])})")
    return out


STATE_WORDS = {"none": "none", "scoped": "limited", "broad": "broad", "unknown": "unknown"}
KIND_WORDS = {"files read": "Files it reads", "files written": "Files it writes", "network": "Network",
              "variables": "Environment variables", "programs": "Other programs"}


def permission_summary(e, page):
    """What the can may access: one row per kind with its state in words (never color alone),
    the exact paths, hosts and variables, then the label in cant's own words."""
    rows = access(e["rights"], page.get("args"))
    out = ["## What it can access", "",
           '<table class="hub-access"><thead><tr><th scope="col">Access</th><th scope="col">Scope</th>'
           '<th scope="col">Details</th></tr></thead><tbody>']
    for r in rows:
        detail = h(r["text"][0].upper() + r["text"][1:])
        out.append(f'<tr><th scope="row">{h(KIND_WORDS[r["kind"]])}</th>'
                   f'<td><span class="hub-state hub-state-{r["state"]}">{h(STATE_WORDS[r["state"]])}</span></td>'
                   f"<td>{detail}</td></tr>")
    out += ["</tbody></table>", ""]
    by = {r["kind"]: r for r in rows}
    if by["variables"]["items"] and by["network"]["state"] != "none":
        out += ["A token it receives works where the server may connect: within those hosts, it can do "
                "whatever the token allows. Give it a token scoped to what you want it to do.", ""]
    out += ["Anything else is refused: by the kernel on Linux (Landlock and seccomp), by macOS's own sandbox "
            "(Seatbelt) on a Mac.", "",
            '<details class="hub-label" markdown="1"><summary>Its label, as <code>cant approve</code> shows it</summary>', ""]
    for line in e["label"]:
        text = md(line["text"], 256)
        out.append(f"- `!` {text}" if line["notable"] else f"- {text}")
    if not e["label"]:
        out.append("- nothing beyond its own files")
    out += ["", "`!` marks what deserves a second look.", "", "</details>", ""]
    return out


def check_note(page):
    """What the collect job found when it ran the configuration above."""
    checks = page.get("checks") or []
    good = [c for c in checks if c["ok"]]
    if good:
        when_ = max(c["checked"] for c in good)[:10]
        plats = " and ".join(platform_name(c["platform"]) for c in good)
        tools = max(c["tools"] for c in good)
        return [f"Checked {md(when_)}: started from this configuration on {md(plats)}, it answered and listed "
                f"{tools} tool{'s' if tools != 1 else ''}."]
    if checks:
        return ["Not checked from this configuration: " + md(checks[0]["reason"] or "it didn't answer without your values") + "."]
    return []


def variables_list(e):
    """The publisher's help for the variables it receives (catalog `variables`): which it
    needs, which are optional, and what each is for. Help only: what it receives is its label."""
    vs = e.get("variables") or []
    if not vs:
        return []
    out = ["", "| Variable | | What it's for |", "|---|---|---|"]
    for v in vs:
        d = md(v.get("description") or "", 200)
        out.append(f"| `{v['name']}` | {'required' if v.get('required') else 'optional'} | {d} |")
    return out + [""]


def can_page(e, page, generated, quarantine=None):
    name, version = e["name"], e["latest"]
    v0 = e["versions"][0]
    description = seo_description(e)
    if quarantine:
        description = clean(f"{name} {version} is quarantined on Can Hub: {quarantine['reason']}", 160)
    out = [front(seo_title(e), description, hide=("navigation", "toc"), jsonld=can_jsonld(e))]
    # A quarantined can's category page may have no other can: no link to it.
    out += can_head(dict(e, category=None) if quarantine else e, "overview", "./")
    if quarantine:
        out += quarantine_banner(e, quarantine)
    out += ['<div class="hub-columns" markdown>', "", '<div class="hub-main" markdown>', ""]
    known = also_known_as(e)
    if known:
        out += ["**Runs** " + " · ".join(known), ""]

    out += permission_summary(e, page)

    if not quarantine:
        out += ["## Run it", "", "Approve its label once, in a terminal:", "", code("sh", f"cant approve {name}:{version}"), ""]
        if page["mcp"]:
            spec = client_spec(name, version, page["env"], page.get("operand"))
            out += ["Then add it to your MCP client:", ""]
            for client, where, lang, text in client_configs(spec):
                out += [f'=== "{client}"', "", f"    {where}", "", *("    " + l if l else "" for l in code(lang, text).split("\n")), ""]
            if page.get("operand") in OPERANDS:
                out += [f"Replace `{OPERANDS[page['operand']]}` with the "
                        + ("directory it may use: it gets that and nothing else of yours." if page["operand"] != "url" else "server's URL: it may reach that host.")]
            if page["env"]:
                out += ["Replace each `...` with your value, or leave out the variables you don't use. The can receives "
                        "these and no others."]
            out += variables_list(e)
            out += ["", *check_note(page), "", f"More in [MCP servers]({DOCS}mcp/) in the documentation.", ""]
        else:
            out += ["Then run it:", "", code("sh", f"canx {name}:{version}"), ""]
        out += ["Arguments after the name go to the program. New to cans? [Install Cantainer]"
                f"({DOCS}getting-started/install/).", ""]
        out += [f"`{NAMESPACE}/{name}@{v0['index']}` pins {md(version)} on every platform; "
                "[all versions and tags](tags/).", ""]

    out += [
        "## Trust",
        "",
        f"Signed by this repository's build workflow, keyless (Sigstore): `{SIGNER}`.",
        f"`cant` trusts exactly that signer for `{NAMESPACE}/*`, and `cant pull` refuses a can it didn't sign.",
        "What this page says, `cant pull` checks again on your machine; `cant inspect` shows it.",
        "",
    ]

    s = e["sbom"]
    out += ["## Licenses and contents", ""]
    out.append(f"{s['files']} files, {s['bytes']:,} bytes; {s['packages']} packages, {s['licensed']} with a known license.")
    if s["licenses"]:
        out += ["", "| License | Packages |", "|---|---|"]
        out += [f"| {md(k, 128)} | {v} |" for k, v in sorted(s["licenses"].items(), key=lambda kv: (-kv[1], kv[0]))]
    if e["copyleft"]:
        out += ["", "Copyleft parts, whose sources travel with the can (`cant pull --sources`): "
                + ", ".join(md(c, 128) for c in e["copyleft"]) + "."]
    out.append("")

    out += ["## Reports", ""]
    rows = [(p["platform"], r) for p in v0["platforms"] for r in p["reports"]]
    if rows:
        out += ["Scanned by the build, signed by it, and pulled with the can (`cant scan --list`).", "",
                "| Scanner | Platform | Results | Scanned |", "|---|---|---|---|"]
        for platform, r in rows:
            res = report_results(r)
            out.append(f"| {md(r['tool'], 128)} | {md(platform_name(platform))} | {res} | {md(r['started'])} |")
    else:
        out.append("No signed reports yet.")
    out.append("")

    if e["tests"]:
        out += ["## Tested", "", "Before publishing, the build starts it and calls: "
                + ", ".join(span(t) for t in e["tests"]) + ".", ""]
    if not quarantine:
        out += badge_snippets(e)
    out += ["</div>", ""] + ([] if quarantine else run_box(e, page)) + ["</div>", ""]
    out += [
        "---",
        "",
        # class hub-build: what changes with every build, not with the can (the commit, the time);
        # hub_indexnow.py leaves it out when it decides whether the page changed.
        f'<p class="hub-build"><a href="{h(safe_url(e["recipe"]["url"]))}">Recipe</a> · <a href="../index.json">Catalog entry</a> · Generated {h(generated)}</p>',
        "",
    ]
    return "\n".join(out)


# ---- Community (14.6b) -------------------------------------------------------------------------

COMMUNITY_DIR = "community"
SOURCE_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
PLAIN = re.compile(r"[!#-\[\]-~]+")
GUIDE = DOCS + "guides/publishing-cans/"


def community_sources(path):
    """hub/community.toml (ci/hub_collect.py checks it the same way, and cant itself before
    anything is collected): [{name, catalog, namespace, identity, issuer}], sorted by name."""
    if not path:
        return []
    with open(path, "rb") as f:
        conf = tomllib.load(f)
    out = []
    for x in conf.get("source", []):
        x = dict(x, issuer=x.get("issuer", ISSUER))
        ok = (
            set(x) == {"name", "catalog", "namespace", "identity", "issuer"}
            and all(isinstance(v, str) and PLAIN.fullmatch(v) for v in x.values())
            and SOURCE_NAME.fullmatch(x["name"]) and x["name"] not in ("cantainer", "localhost")
            and x["catalog"].startswith("https://") and x["identity"].startswith("https://")
            and "/" in x["namespace"]
            and x["namespace"] != NAMESPACE and not x["namespace"].startswith(NAMESPACE + "/")
        )
        if not ok:
            raise Refused(f"{path}: source {clean(x.get('name'), 40)!r} doesn't keep the rules in the file's header")
        out.append(x)
    if [x["name"] for x in out] != sorted({x["name"] for x in out}):
        raise Refused(f"{path}: sources aren't sorted by name, or a name repeats")
    return out


def community_entry(src, pub, e, facts_dir):
    """One community can: what people search by from its publisher's catalog entry (text,
    cleaned), everything else from the cans the collect job pulled and checked against the
    source's own signer. Refused (and the can left out) when the facts don't hold up."""
    name, version = e.get("name"), e.get("latest")
    where = f"{src['name']}/{clean(name, 64)}"
    if not isinstance(name, str) or not NAME.fullmatch(name) or not TOKEN.fullmatch(str(version or "")):
        raise Refused(f"{where}: name or version out of limits")
    v = next((x for x in e.get("versions") or [] if x.get("version") == version), None)
    if v is None:
        raise Refused(f"{where}: its latest version isn't among its versions")
    facts = {}
    for f in sorted(os.listdir(facts_dir)):
        if f.endswith(".json") and "-" in f[:-5]:
            os_, _, arch = f[:-5].partition("-")
            if PLATFORM.fullmatch(f"{os_}/{arch}"):
                facts[f"{os_}/{arch}"] = read_json(os.path.join(facts_dir, f))
    if not facts:
        raise Refused(f"{where}: no facts")
    first = facts[sorted(facts)[0]]
    for platform, j in facts.items():
        sig = j.get("signature") or {}
        if (j.get("schema") != 1 or (j.get("source") or {}).get("kind") != "can" or j.get("name") != name
                or j.get("version") != version or j.get("platform") != platform):
            raise Refused(f"{where} ({platform}): the facts aren't of this can")
        if sig.get("signer") != src["identity"] or sig.get("issuer") != src["issuer"]:
            raise Refused(f"{where} ({platform}): not signed by {src['identity']}")
        if (j.get("pin") or {}).get("index") != v.get("index") or j.get("rights") != first.get("rights"):
            raise Refused(f"{where} ({platform}): another index than the catalog's, or another label")
        digest(j["pin"]["index"])
        digest(j["pin"].get("manifest"))
    sbom_of = facts.get("linux/amd64", first).get("sbom") or {}
    c = {
        "name": name,
        "source": src["name"],
        "namespace": src["namespace"],
        "catalog": src["catalog"],
        "publisher": clean((pub or {}).get("name"), 80) or src["name"],
        "description": clean(e.get("description"), LIMITS["description"]),
        "latest": version,
        "versions": [{
            "version": version,
            "index": first["pin"]["index"],
            "platforms": [
                {"platform": p, "manifest": facts[p]["pin"]["manifest"],
                 **({"built": clean((facts[p].get("sbom") or {})["built"], 40)} if (facts[p].get("sbom") or {}).get("built") else {}),
                 "reports": [
                     {"label": clean(r.get("label"), 64), "tool": clean(r.get("tool"), 128),
                      "started": clean(r.get("started"), 40),
                      "results": int((r.get("summary") or {}).get("results", 0)),
                      "levels": {clean(k, 16): int(n) for k, n in ((r.get("summary") or {}).get("levels") or {}).items()},
                      **({"incomplete": [clean(x, 200) for x in r["summary"]["incomplete"][:5] if isinstance(x, str)]}
                         if isinstance((r.get("summary") or {}).get("incomplete"), list) and r["summary"]["incomplete"] else {})}
                     for r in facts[p].get("reports") or [] if r.get("signer") == src["identity"]
                 ]}
                for p in sorted(facts)
            ],
        }],
        "rights": first.get("rights") or {},
        "label": [{"text": clean(l.get("text"), 256), "notable": bool(l.get("notable"))} for l in first.get("label") or []],
        "signer": {"identity": src["identity"], "issuer": src["issuer"]},
        "sbom": {k: int(sbom_of.get(k, 0)) for k in ("files", "bytes", "packages", "licensed")}
        | {"licenses": {clean(k, 128): int(n) for k, n in (sbom_of.get("licenses") or {}).items()}},
        "copyleft": sorted({clean(x, 128) for j in facts.values() for x in (j.get("sbom") or {}).get("copyleft", [])}),
    }
    if e.get("category") in CATEGORIES:
        c["category"] = e["category"]
    keywords = [k for k in e.get("keywords") or [] if isinstance(k, str) and WORD.fullmatch(k)][:12]
    if keywords:
        c["keywords"] = keywords
    if isinstance(e.get("homepage"), str) and safe_url(e["homepage"]):
        c["homepage"] = e["homepage"]
    if isinstance((pub or {}).get("url"), str) and safe_url(pub["url"]):
        c["publisher_url"] = pub["url"]
    return c


def community_cans(sources, facts):
    """Every listed source's cans that the collect job collected. A source or can whose facts
    are missing or don't hold up is left out, with a note; it never stops the build."""
    out = []
    for src in sources:
        d = os.path.join(facts, COMMUNITY_DIR, src["name"]) if facts else ""
        catalog = os.path.join(d, "index.json")
        if not os.path.isfile(catalog):
            print(f"hub: community source {src['name']}: nothing collected; left out", file=sys.stderr)
            continue
        cat = read_json(catalog)
        for e in cat.get("cans") or []:
            fdir = os.path.join(d, str(e.get("name")))
            if not isinstance(e, dict) or not NAME.fullmatch(str(e.get("name"))) or not os.path.isdir(fdir):
                continue
            try:
                out.append(community_entry(src, cat.get("publisher"), e, fdir))
            except (Refused, KeyError, TypeError, ValueError) as x:
                print(f"hub: community can left out: {x}", file=sys.stderr)
    return sorted(out, key=lambda c: (c["source"], c["name"]))


def community_badge(c):
    return (f'<span class="hub-community" title="From the catalog of {h(c["publisher"])}, signed by '
            f'{h(c["signer"]["identity"])}: not built or reviewed by Cantainer">community</span>')


def community_link(c, up=""):
    return f"{up}{COMMUNITY_DIR}/{c['source']}/{c['name']}/"


def source_add(c):
    issuer = "" if c["signer"]["issuer"] == ISSUER else f" \\\n  --issuer {c['signer']['issuer']}"
    return (f"cant source add {c['source']} {c['catalog']} \\\n  --identity {c['signer']['identity']}{issuer}")


def trust_rule(c):
    return (f'[[trust]]\nmatch    = "{c["namespace"]}/*"\nidentity = "{c["signer"]["identity"]}"\n'
            f'issuer   = "{c["signer"]["issuer"]}"')


def community_page(c, generated):
    ref, version = f"{c['source']}/{c['name']}", c["latest"]
    v0 = c["versions"][0]
    title = f"{ref}: {c['description']}"[:TITLE_MAX]
    out = [front(title, f"{c['description']} A community can on Can Hub, from {c['publisher']}'s catalog.", hide=("navigation", "toc"))]
    out += [
        '<div class="hub-head">',
        '<span class="hub-icon hub-icon-large" aria-hidden="true"></span>',
        "<div>",
        f'<h1 id="{h(c["source"])}-{h(c["name"])}">{h(ref)}</h1>',
        f'<p class="hub-facts"><span class="hub-version">{h(version)}</span> · {community_badge(c)} · '
        f'from <a href="../../">{h(c["publisher"])}</a></p>',
        f'<p class="hub-head-description">{h(c["description"])}</p>',
        f'<p class="hub-badges">{platform_tags(p["platform"] for p in v0["platforms"])}</p>',
        "</div>",
        "</div>",
        "",
        '<div class="hub-community-note" markdown>',
        "",
        f"**A community can.** {md(c['publisher'], 80)} publishes it in their own catalog; Cantainer didn't build "
        "or review it. Can Hub pulled it and checked that it's signed by the identity below and that what it "
        "may access is what this page shows. Trusting it is your decision: you add the rule below yourself.",
        "",
        "</div>",
        "",
    ]
    if c.get("homepage"):
        out += [f"**Homepage** [{md(c['homepage'], 200)}]({safe_url(c['homepage'])})", ""]
    out += permission_summary(c, {"args": None})
    out += [
        "## Run it",
        "",
        "Add the publisher's catalog once (it is fetched and its signature checked):",
        "",
        code("sh", source_add(c)),
        "",
        "Trust their signer for their cans: add this to `~/.config/cantainer/policy.toml`"
        " (`cant source add` prints it too, and never writes it for you):",
        "",
        code("toml", trust_rule(c)),
        "",
        "Then approve its label once, in a terminal, and run it:",
        "",
        code("sh", f"cant approve {ref}:{version}\ncanx {ref}:{version}"),
        "",
        f"`{c['namespace']}/{c['name']}@{v0['index']}` pins {md(version)} on every platform.",
        "",
        "## Trust",
        "",
        f"Signed by `{c['signer']['identity']}` (keyless, issuer `{c['signer']['issuer']}`). `cant` doesn't trust it "
        f"by default: `{NAMESPACE}/*`'s built-in rule doesn't cover `{c['namespace']}`, and `cant pull` refuses "
        "its cans until you add the rule above. What this page says, `cant pull` checks again on your machine.",
        "",
    ]
    sb = c["sbom"]
    out += ["## Licenses and contents", "",
            f"{sb['files']} files, {sb['bytes']:,} bytes; {sb['packages']} packages, {sb['licensed']} with a known license.", ""]
    rows = [(p["platform"], r) for p in v0["platforms"] for r in p["reports"]]
    out += ["## Reports", ""]
    if rows:
        out += ["Signed by the publisher's signer and pulled with the can.", "",
                "| Scanner | Platform | Results | Scanned |", "|---|---|---|---|"]
        for platform, r in rows:
            res = report_results(r)
            out.append(f"| {md(r['tool'], 128)} | {md(platform_name(platform))} | {res} | {md(r['started'])} |")
    else:
        out.append("No signed reports.")
    out += ["", "---", "",
            f'<p class="hub-build"><a href="{h(safe_url(c["catalog"]))}">The publisher\'s catalog</a> · '
            f'<a href="../../">Community</a> · Generated {h(generated)}</p>', ""]
    return "\n".join(out)


def community_index(sources, cans, generated):
    """community/: the listed sources and their cans, and how to be listed."""
    by = {}
    for c in cans:
        by.setdefault(c["source"], []).append(c)
    out = [front("Community cans", "Cans other publishers list on Can Hub from their own signed catalogs.", hide=("navigation", "toc")),
           "# Community cans", "",
           '<p class="hub-lead">Cans from other publishers\' catalogs, each signed by its publisher and checked by '
           "Can Hub against that signer. Cantainer didn't build or review them: they're named "
           "<code>SOURCE/NAME</code>, and you trust each publisher yourself.</p>", ""]
    for src in sources:
        mine = by.get(src["name"], [])
        if not mine:
            continue
        pub = mine[0]["publisher"]
        url = mine[0].get("publisher_url")
        out += [f"## {md(src['name'], 40)}", "",
                f"{md(pub, 80)}" + (f" ([{md(url, 200)}]({safe_url(url)}))" if url else "")
                + f": `{src['namespace']}`, signed by `{src['identity']}`.", "",
                '<ul class="hub-list">', *[card(c, f"{c['source']}/{c['name']}/", community=True) for c in mine], "</ul>", ""]
    if not cans:
        out += ["No community cans yet.", ""]
    out += ["## Being listed", "",
            f"Publish a signed catalog ([the guide]({GUIDE})), then open a pull request adding it to "
            f"[hub/community.toml]({REPO}/blob/main/hub/community.toml). Its check adds your catalog as a user's `cant` "
            "would and pulls every can; a maintainer merges.", "",
            f'<p class="hub-build">Generated {h(generated)}</p>', ""]
    return "\n".join(out)


def community_json(cans):
    """What hub.js searches by for community cans: names SOURCE/NAME, and only the fields it
    reads. Not a catalog: Can Hub's signed catalog (index.json) lists Cantainer's cans only."""
    keep = ("description", "category", "keywords", "homepage", "rights", "versions")
    return {"community_version": 1,
            "cans": [{"name": f"{c['source']}/{c['name']}", **{k: c[k] for k in keep if k in c}} for c in cans]}


# ---- Badges ----------------------------------------------------------------------------------

# Approximate advance widths (px) of Verdana 11 px, the badge font, by character class. Each
# <text> also sets textLength, so the text fills exactly the width computed here whatever font
# the viewer has: the box and its text can never disagree.
NARROW, WIDE = set("fijlrt.,:;'!|()[] "), set("mwMW@%")


def text_width(s):
    w = 0.0
    for c in s:
        if c in NARROW:
            w += 3.9
        elif c in WIDE:
            w += 10.6
        elif c.isdigit():
            w += 7.0
        elif c.isupper():
            w += 7.6
        else:
            w += 6.6
    return round(w)


BADGE_GREEN, BADGE_BLUE, BADGE_AMBER, BADGE_DARK = "#a3e635", "#3b82f6", "#f59e0b", "#2b2f36"


def badge_svg(label, message, color):
    """A flat badge, like shields.io's: label on dark, message on color. Text-only; nothing
    outside it is loaded."""
    pad = 6
    lw, mw = text_width(label) + 2 * pad, text_width(message) + 2 * pad
    total = lw + mw
    dark_text = color in (BADGE_GREEN, BADGE_AMBER)
    fg = "#111" if dark_text else "#fff"
    esc = lambda t: html.escape(t, quote=True)  # noqa: E731
    whole = esc(f"{label}: {message}")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total}" height="20" role="img" aria-label="{whole}">'
        f"<title>{whole}</title>"
        f'<clipPath id="r"><rect width="{total}" height="20" rx="3"/></clipPath>'
        f'<g clip-path="url(#r)"><rect width="{lw}" height="20" fill="{BADGE_DARK}"/>'
        f'<rect x="{lw}" width="{mw}" height="20" fill="{color}"/></g>'
        '<g font-family="Verdana,Geneva,DejaVu Sans,sans-serif" font-size="11">'
        f'<text x="{pad}" y="14" fill="#fff" textLength="{lw - 2 * pad}" lengthAdjust="spacingAndGlyphs">{esc(label)}</text>'
        f'<text x="{lw + pad}" y="14" fill="{fg}" textLength="{mw - 2 * pad}" lengthAdjust="spacingAndGlyphs">{esc(message)}</text>'
        "</g></svg>\n"
    )


def version_badge(e):
    return badge_svg("cantainer", f"sandboxed {e['latest']}", BADGE_GREEN)


NETWORK_BADGE = {"none": ("none", BADGE_GREEN), "hosts": ("named hosts", BADGE_BLUE), "any": ("any host", BADGE_AMBER)}


def network_badge(e):
    message, color = NETWORK_BADGE[network_of(e["rights"])]
    return badge_svg("network", message, color)


def hub_badge():
    return badge_svg(ALT_NAME, "available", BADGE_GREEN)


def shields_json(e):
    """shields.io's endpoint badge format (https://shields.io/badges/endpoint-badge)."""
    return {"schemaVersion": 1, "label": "cantainer", "message": f"sandboxed {e['latest']}", "color": BADGE_GREEN[1:]}


def upstream_section(e):
    """A README section an upstream project could paste: the badge, approving, adding it to
    Claude Code, and who builds the can. Only the checked name and fixed words."""
    name = e["name"]
    lines = [
        "### Run it sandboxed",
        "",
        f"[![Sandboxed with Cantainer]({SITE}{name}/badge.svg)]({SITE}{name}/)",
        "",
        f"[Cantainer]({DOCS}) runs this program with only the files, network hosts and environment "
        "variables its label declares (Linux, and macOS on Apple silicon):",
        "",
        "```sh",
        f"cant approve {name}",
    ]
    if e.get("category") == "mcp-server":
        lines.append(f"claude mcp add --transport stdio {name} -- canx {name}")
    else:
        lines.append(f"canx {name}")
    lines += [
        "```",
        "",
        f"The can is built from this project's release by [cantainer/cans]({REPO}) and signed by that "
        f"build; it isn't published by this project. [What it may access]({SITE}{name}/).",
    ]
    return "\n".join(lines)


def badge_snippets(e):
    """The fold-out on a can's page: both badges and what to paste into a README."""
    name = e["name"]
    page, badge, net = f"{SITE}{name}/", f"{SITE}{name}/badge.svg", f"{SITE}{name}/badge-network.svg"
    markdown = f"[![Sandboxed with Cantainer]({badge})]({page})\n[![Network]({net})]({page})"
    html_snippet = (
        f'<a href="{page}"><img alt="Sandboxed with Cantainer" src="{badge}"></a>\n'
        f'<a href="{page}"><img alt="Network" src="{net}"></a>'
    )
    shields = f"https://img.shields.io/endpoint?url={urllib.parse.quote(f'{SITE}{name}/shields.json', safe='')}"
    return [
        '<details class="hub-badges-box" markdown="1"><summary>Add a badge to your README</summary>',
        "",
        f'<p class="hub-badge-preview"><img src="badge.svg" alt="cantainer: sandboxed {h(e["latest"])}"> '
        f'<img src="badge-network.svg" alt="network: {h(NETWORK_BADGE[network_of(e["rights"])][0])}"></p>',
        "",
        "They say only what this page does: the version and whether it has network. They aren't a "
        "review of the program, and they're updated each time the hub is rebuilt.",
        "",
        "**Markdown**",
        "",
        code("markdown", markdown),
        "",
        "**HTML**",
        "",
        code("html", html_snippet),
        "",
        "**A section for the upstream project's README**, if its maintainers want one (the can is "
        "built from their release by cantainer/cans, not published by them):",
        "",
        # Four backticks: the section has a fenced block of its own.
        f"````markdown\n{upstream_section(e)}\n````",
        "",
        "**shields.io**, if your README's other badges come from there:",
        "",
        code("text", shields),
        "",
        "</details>",
        "",
    ]


# ---- Supply chain (M7) ------------------------------------------------------------------------
#
# Where a can came from and what vouches for it, per platform: upstream (the recipe's [lock] at
# the commit that built it), the build (the Sigstore certificate's claims, `cant inspect
# --json`'s signature.build since cant 0.0.54), digests, the signature, the SBOM, attestations
# and scans. Facts only: never a score, and nothing here is called safe.

REPORT_TYPE = "https://cantainer.github.io/cantainer/spec/report/v1"
CATALOG_TYPE = "https://cantainer.github.io/cantainer/spec/catalog/v1"
OSV_FRESH_DAYS = 7  # advisories change; an osv report older than this is outdated
FRESH_DAYS = {"osv": OSV_FRESH_DAYS, "omg": OSV_FRESH_DAYS}  # advisory scanners, the same reason
LOCK_ARCH = {"linux/amd64": "amd64", "linux/arm64": "arm64", "darwin/arm64": "darwin/arm64"}
BUILD_FIELDS = ("repository", "commit", "ref", "workflow", "trigger", "run", "runner", "visibility")
SCANNERS_TOML = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scanners.toml")


def build_of(j):
    """signature.build of one platform's facts, checked: URLs only on github.com, a commit
    that is one; None when the can was signed before cant reported it (or it's unreadable)."""
    b = ((j.get("signature") or {}).get("build"))
    if not isinstance(b, dict):
        return None
    out = {}
    for k in BUILD_FIELDS:
        v = b.get(k)
        if not isinstance(v, str) or not v:
            continue
        if k in ("repository", "workflow", "run"):
            u = safe_url(v)
            if u and urllib.parse.urlsplit(v).hostname == "github.com":
                out[k] = u
        elif k == "commit":
            if re.fullmatch(r"[0-9a-f]{40}", v):
                out[k] = v
        else:
            out[k] = clean(v, 128)
    return out or None


def workflow_page(wf, commit, repository):
    """The page of the workflow file a certificate names (`https://github.com/O/R/PATH@REF`, a
    workflow identity, which GitHub itself doesn't serve): the file at the build's commit when
    it's the build's own repository, else at its ref; None when it doesn't read as one."""
    m = re.fullmatch(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/(\.github/workflows/[A-Za-z0-9_./-]+\.ya?ml)@(refs/(?:heads|tags)/[A-Za-z0-9_./-]+)", wf or "")
    if not m:
        return None
    repo, path, ref = m.groups()
    at = commit if commit and repository == f"https://github.com/{repo}" else ref.split("/", 2)[2]
    return f"https://github.com/{repo}/blob/{at}/{path}"


def recipe_at(recipe_dir, commit):
    """The Canfile as it was at `commit` (git), or None (no git, or the commit isn't here)."""
    if not commit:
        return None
    rel = "Canfile"
    p = subprocess.run(["git", "-C", recipe_dir, "show", f"{commit}:./{rel}"], capture_output=True)
    if p.returncode != 0:
        return None
    try:
        return tomllib.loads(p.stdout.decode())
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None


def pinned(d):
    """{url, sha256} of a lock entry, checked, or None."""
    if not isinstance(d, dict):
        return None
    u, s = safe_url(d.get("url")), d.get("sha256")
    return {"url": u, "sha256": s} if u and isinstance(s, str) and re.fullmatch(r"[0-9a-f]{64}", s) else None


def upstream_of_lock(canfile, platform):
    """What one platform was built from, by the recipe's [lock]: the runtime, the program
    (a release archive, or the top npm or PyPI package), the program's source, and counts of
    Debian packages and pinned sources."""
    lock, build = canfile.get("lock") or {}, canfile.get("build") or {}
    arch = LOCK_ARCH.get(platform)
    out = {}
    rt = pinned((lock.get("runtime") or {}).get(arch))
    if rt:
        out["runtime"] = rt | {"name": clean(build.get("runtime"), 64)}
    src = pinned((lock.get("source") or {}).get(arch))
    if src:
        out["program"] = src
    spec = build.get("npm")
    if isinstance(spec, str) and "@" in spec[1:]:
        name = spec[: spec.rindex("@")]
        e = (lock.get("npm") or {}).get(f"node_modules/{name}") or {}
        u = safe_url(e.get("resolved"))
        if u:
            out["program"] = {"url": u, "name": clean(name, 128), "version": clean(e.get("version"), 64),
                              "integrity": clean(e.get("integrity"), 128)}
    spec = build.get("pypi")
    if isinstance(spec, str) and "==" in spec:
        name = spec.split("==", 1)[0]
        pkgs = (lock.get("pypi") or {}).get(arch) or {}
        e = next((v for k, v in pkgs.items() if k.lower().replace("_", "-") == name.lower().replace("_", "-")), {})
        p = pinned(e)
        if p:
            out["program"] = p | {"name": clean(name, 128), "version": clean(e.get("version"), 64)}
    ps = pinned(lock.get("program_source"))
    if ps:
        out["program_source"] = ps
    libs = (lock.get("libs") or {}).get(arch) or {}
    if libs:
        out["debian"] = len(libs)
    if lock.get("sources"):
        out["sources"] = len(lock["sources"])
    return out


def report_results(r):
    """A report's results in a table cell: `none`, the counts by level, and for a scan that
    didn't cover everything, `incomplete, so not clean (REASON)` first: never just "none"."""
    res = "none" if r["results"] == 0 else ", ".join(f"{n} {md(k)}" for k, n in sorted(r["levels"].items())) or str(r["results"])
    if r.get("incomplete"):
        res = f"incomplete, so not clean ({md(r['incomplete'][0], 200)}); found: {res}"
    return res


def scanners_config(path=SCANNERS_TOML):
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def expected_scans(name, preset, platform, config):
    """[(scanner, runs here)] the cans CI runs on this can (ci/scanners.toml), in its order."""
    want = list(config.get("default", [])) + list((config.get("runtime") or {}).get(preset or "", []))
    want += list((config.get("recipes") or {}).get(name, []))
    os_ = platform.split("/")[0]
    seen, out = set(), []
    for s in want:
        if isinstance(s, str) and s not in seen:
            seen.add(s)
            out.append((s, os_ in (config.get("platforms") or {}).get(s, [os_])))
    return out


def scan_rows(name, preset, platform, reports, generated, config):
    """One row per scanner for one platform: state scanned, incomplete, outdated, none or
    unavailable. `reports` are the signed ones (catalog shape). A failed scan leaves no signed
    report, so it reads as none; an incomplete one is never "scanned"."""
    by = {r["label"]: r for r in reports}
    rows = []
    for s, here in expected_scans(name, preset, platform, config):
        r = by.pop(s, None)
        if r:
            age = days_between(r.get("started"), generated)
            if r.get("incomplete"):
                state = "incomplete"
            elif s in FRESH_DAYS and age is not None and age > FRESH_DAYS[s]:
                state = "outdated"
            else:
                state = "scanned"
            rows.append({"scanner": s, "state": state, "report": r})
        else:
            rows.append({"scanner": s, "state": "none" if here else "unavailable", "report": None})
    rows += [{"scanner": s, "state": "incomplete" if r.get("incomplete") else "scanned", "report": r}
             for s, r in by.items()]
    return rows


def days_between(a, b):
    import datetime

    if not (isinstance(a, str) and isinstance(b, str) and RFC3339.fullmatch(a) and RFC3339.fullmatch(b)):
        return None
    t = lambda s: datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    return (t(b) - t(a)).total_seconds() / 86400


def supply_facts(name, recipe_dir, canfile, facts):
    """Page-only facts for the supply-chain tab, per platform: build, the recipe it was built
    from (and whether that's the recipe at the build commit), upstream, signature time."""
    out = {}
    for platform in sorted(facts):
        j = facts[platform]
        b = build_of(j)
        at = recipe_at(recipe_dir, b.get("commit")) if b else None
        logged = (j.get("signature") or {}).get("logged")
        out[platform] = {
            "build": b,
            "recipe_at_build": at is not None,
            "upstream": upstream_of_lock(at or canfile, platform),
            "logged": logged if isinstance(logged, int) and logged > 0 else None,
        }
    return out


def utc_of(seconds):
    import datetime

    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def supply_chain_page(e, page, generated, config=None):
    config = scanners_config() if config is None else config
    name, v0 = e["name"], e["versions"][0]
    supply = page.get("supply") or {}
    preset = page.get("preset")
    out = [front(f"{name} supply chain",
                 f"{name}: where the sandboxed can came from, how it was built and signed, its SBOM, attestations and scans.",
                 hide=("navigation", "toc"))]
    out += can_head(e, "supply-chain", "../")
    out += ["Where this can came from and what vouches for it, per platform. These are facts to check, "
            "not a verdict: a signature says who built it, a scan what that scanner found.", ""]

    def link(u, text=None):
        return f"[{md(text or u)}]({u})" if u else "unknown"

    def short(d):
        return f"`{d[:19]}…`" if isinstance(d, str) else "unknown"

    out += ["## Upstream", ""]
    home = e.get("homepage")
    if home:
        out += [f"Project: {link(home)}", ""]
    out += ["| Platform | Runtime | Program | Program's source | Debian packages |", "|---|---|---|---|---|"]
    for p in v0["platforms"]:
        u = (supply.get(p["platform"]) or {}).get("upstream") or {}
        rt = u.get("runtime")
        prog = u.get("program")
        ps = u.get("program_source")
        prog_text = "unknown"
        if prog:
            label = f"{prog['name']} {prog['version']}" if prog.get("name") else urllib.parse.unquote(prog["url"].rsplit("/", 1)[-1])
            prog_text = link(prog["url"], label) + (f" sha256 {short(prog['sha256'])}" if prog.get("sha256") else "")
        out.append(
            f"| {md(platform_name(p['platform']))} | {link(rt['url'], rt.get('name') or 'runtime') if rt else '—'} | {prog_text} | "
            f"{link(ps['url'], 'archive') if ps else '—'} | {u.get('debian', 0) or '—'} |"
        )
    srcs = max(((supply.get(p["platform"]) or {}).get("upstream") or {}).get("sources", 0) for p in v0["platforms"]) if v0["platforms"] else 0
    note = ("Every URL and digest is pinned in the recipe's lock; `cant build` checks each download against it.")
    if srcs:
        note += f" The sources of {srcs} Debian source package{'s' if srcs != 1 else ''} are pinned too: `cant pull --sources {NAMESPACE}/{name}:{e['latest']}` fetches them."
    out += ["", note, ""]

    out += ["## Recipe and build", "",
            "From the signing certificate (Sigstore, GitHub's OIDC token): the repository, commit and workflow run that built "
            "each platform. `cant inspect` shows the same on your machine.", "",
            "| Platform | Recipe | Workflow | Run | Trigger | Runner |", "|---|---|---|---|---|---|"]
    for p in v0["platforms"]:
        s = supply.get(p["platform"]) or {}
        b = s.get("build")
        if not b:
            out.append(f"| {md(platform_name(p['platform']))} | unknown | unknown | unknown | unknown | unknown |")
            continue
        commit = b.get("commit")
        recipe = (f"[{commit[:12]}]({REPO}/blob/{commit}/recipes/{name}/Canfile)" if commit and b.get("repository") == REPO
                  else (f"`{commit[:12]}`" if commit else "unknown"))
        wf = b.get("workflow")
        wf_name = urllib.parse.unquote(wf.split("/.github/workflows/", 1)[-1]) if wf else None
        wf_page = workflow_page(wf, commit, b.get("repository"))
        wf_text = (link(wf_page, wf_name) if wf_page else md(wf_name)) if wf else "unknown"
        m = re.search(r"/actions/runs/(\d+)", b.get("run") or "")
        run = link(b["run"], f"run {m.group(1)}" if m else "run") if b.get("run") else "unknown"
        runner = md(b.get("runner") or "unknown") + (f", {md(b['visibility'])} repository" if b.get("visibility") else "")
        out.append(f"| {md(platform_name(p['platform']))} | {recipe} | {wf_text} | {run} | {md(b.get('trigger') or 'unknown')} | {runner} |")
    if any(not (supply.get(p["platform"]) or {}).get("build") for p in v0["platforms"]):
        out += ["", "Unknown: signed before `cant` reported the certificate's build claims (0.0.54)."]
    if any((supply.get(p["platform"]) or {}).get("build") and not (supply.get(p["platform"]) or {}).get("recipe_at_build")
           for p in v0["platforms"]):
        out += ["", "Where the build commit isn't in this site's history, the upstream table shows the recipe as it is now."]
    out += [""]

    out += ["## References and digests", "",
            code("sh", f"cant pull {NAMESPACE}/{name}@{v0['index']}"), "",
            f"pins {md(e['latest'])} on every platform (the image index). Each platform's own manifest:", "",
            "| Platform | Manifest | Download |", "|---|---|---|"]
    for p in v0["platforms"]:
        out.append(f"| {md(platform_name(p['platform']))} | `{p['manifest']}` | {md(human_size(p['size'])) if 'size' in p else '—'} |")
    out += ["", "[All versions and tags](../tags/).", ""]

    out += ["## Signature", "",
            f"Keyless (Sigstore), by `{e['signer']['identity']}`, issued by `{e['signer']['issuer']}`."]
    logged = sorted({s["logged"] for s in supply.values() if s.get("logged")})
    if logged:
        out += [f"Recorded in Sigstore's transparency log (Rekor) {md(utc_of(logged[-1])[:10])}."]
    out += ["", f"`cant pull` checks the signature, the certificate and the log's proof on your machine, and refuses a can "
            f"under `{NAMESPACE}/*` signed by anyone else.", ""]

    out += ["## SBOM", "", "| Platform | Files | Size | Packages | With a known license | Built |", "|---|---|---|---|---|---|"]
    for p in v0["platforms"]:
        sb = (page.get("sboms") or {}).get(p["platform"]) or {}
        if not sb:
            out.append(f"| {md(platform_name(p['platform']))} | unknown | unknown | unknown | unknown | {md((p.get('built') or 'unknown')[:10])} |")
            continue
        out.append(f"| {md(platform_name(p['platform']))} | {sb.get('files', 0):,} | {md(human_size(sb.get('bytes', 0)))} | "
                   f"{sb.get('packages', 0)} | {sb.get('licensed', 0)} | {md((p.get('built') or 'unknown')[:10])} |")
    if e.get("copyleft"):
        out += ["", "Copyleft: " + ", ".join(md(c) for c in e["copyleft"]) + ". Their sources are pinned with the can."]
    out += ["", f"The SBOM (CycloneDX) is in the can: `cant pull`, then `cant inspect {NAMESPACE}/{name}:{e['latest']}` lists "
            f"its contents and licenses. [Inspecting a can]({DOCS}reference/inspect-json/).", ""]

    out += ["## Attestations", "",
            f"Signed by the same workflow and pulled with the can: one scan report per scanner and platform, "
            f"type `{REPORT_TYPE}`. This site's catalog (`index.json`) is attested too, type `{CATALOG_TYPE}`, "
            f"which `cant search` and `cant info` check.", ""]

    out += ["## Scans", "",
            "| Platform | Scanner | State | Results | Scanned |", "|---|---|---|---|---|"]
    words = {"scanned": "scanned", "outdated": f"outdated (over {OSV_FRESH_DAYS} days old: newer advisories aren't in it)",
             "incomplete": "incomplete: not everything could be checked, so not clean",
             "none": "no signed report", "unavailable": "doesn't run on this platform"}
    for p in v0["platforms"]:
        for r in scan_rows(name, preset, p["platform"], p.get("reports", []), generated, config):
            rep = r["report"]
            results = "—"
            if rep:
                levels = ", ".join(f"{n} {md(k)}" for k, n in sorted(rep.get("levels", {}).items()))
                results = (f"{rep['results']} ({levels})" if levels else str(rep["results"])) if rep["results"] else "none"
            state = words[r["state"]]
            if r["state"] == "incomplete":
                state += f" ({rep['incomplete'][0]})"
            out.append(f"| {md(platform_name(p['platform']))} | {md(rep['tool'] if rep else r['scanner'])} | {md(state)} | "
                       f"{results} | {md(rep['started'][:10]) if rep and rep.get('started') else '—'} |")
    out += ["", "A scan lists what that scanner found when it ran; none found is not a promise there's nothing.", ""]
    out += ["---", "", f'<p class="hub-build">Generated {h(generated)} from the registry and the verified cans.</p>', ""]
    return "\n".join(out)


def tags_page(e, generated):
    """Every published version of a can, newest first: its tags, platforms, digests and sizes,
    and the command that runs exactly it."""
    name = e["name"]
    tags_of = {}
    for tag, v in e.get("tags", {}).items():
        tags_of.setdefault(v, []).append(tag)
    out = [front(f"{name} versions and tags", f"{name}: every version and tag of the sandboxed can, with its digest and download size per platform.", hide=("navigation", "toc"))]
    out += can_head(e, "tags", "../")
    out += [
        f"{len(e['versions'])} version{'s' if len(e['versions']) != 1 else ''}, newest first. "
        "A version's digest pins every platform at once, and `cant pull` takes this machine's build.",
        "",
    ]
    for v in e["versions"]:
        version = v["version"]
        chips = " ".join(f'<span class="hub-badge hub-tag">{h(t)}</span>' for t in sorted(tags_of.get(version, []), key=lambda t: (t != "latest", t)))
        released = v.get("released")
        out += [
            '<section class="hub-version-box" markdown>',
            "",
            f'<h2 id="v-{h(version)}">{h(version)} {chips}</h2>',
            "",
            code("sh", f"canx {name}:{version}"),
            "",
            "| Platform | Digest | Download |",
            "|---|---|---|",
        ]
        for p in v["platforms"]:
            size = human_size(p["size"]) if "size" in p else "—"
            out.append(f"| {md(platform_name(p['platform']))} | `{p['manifest']}` | {md(size)} |")
        if not v["platforms"]:
            out.append("| — | — | — |")
        out += ["", f"Index `{v['index']}`" + (f" · released {md(released[:10])}" if released else ""), "", "</section>", ""]
    out += ["---", "", f'<p class="hub-build">Generated {h(generated)} from the registry and the verified cans.</p>', ""]
    return "\n".join(out)


def category_page(c, group):
    title = category_title(c)
    return "\n".join(
        [
            front(f"{title}", f"{title} on Can Hub: signed, sandboxed cans you can run with canx."),
            f"# {title}",
            "",
            '<ul class="hub-list">',
            *[card(e, f"../../{e['name']}/") for e in group],
            "</ul>",
            "",
            "[All cans](../../)",
            "",
        ]
    )


def feed(cat, limit=50):
    """An Atom feed (RFC 4287) of releases: each can version with a release date, newest first.
    Built with ElementTree, so every value is XML-escaped."""
    import xml.etree.ElementTree as ET

    atom = "http://www.w3.org/2005/Atom"
    ET.register_namespace("", atom)

    def el(parent, tag, text=None, **attrs):
        x = ET.SubElement(parent, f"{{{atom}}}{tag}", attrs)
        if text is not None:
            x.text = text
        return x

    entries = sorted(
        ((utc(v["released"]), e, v) for e in cat["cans"] for v in e["versions"] if RFC3339.fullmatch(v.get("released", ""))),
        key=lambda t: (t[0], t[1]["name"]), reverse=True,
    )[:limit]
    root = ET.Element(f"{{{atom}}}feed")
    el(root, "title", "Can Hub releases")
    el(root, "subtitle", "New versions of signed, sandboxed cans: MCP servers, AI models and CLI tools.")
    el(root, "id", f"{SITE}feed.xml")
    el(root, "link", href=f"{SITE}feed.xml", rel="self")
    el(root, "link", href=SITE)
    el(root, "updated", entries[0][0] if entries else cat["generated"])
    el(el(root, "author"), "name", "Cantainer")
    for when_, e, v in entries:
        name, version = e["name"], v["version"]
        entry = el(root, "entry")
        el(entry, "title", f"{name} {version}")
        el(entry, "id", f"{SITE}{name}/tags/#v-{urllib.parse.quote(version)}")
        el(entry, "link", href=f"{SITE}{name}/tags/#v-{urllib.parse.quote(version)}")
        el(entry, "updated", when_)
        el(entry, "summary", f"{clean(e['description'], 300)} Run it with: canx {name}:{version}")
    return ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"


# ---- Topic pages ----------------------------------------------------------------------------
#
# hub/topics/SLUG.md: a page about one question people search for ("MCP without Docker"),
# written by hand, with TOML front matter between +++ lines and markers that hub.py fills from
# the catalog, so the cans, counts and examples on it are never typed in:
#   <!-- hub:cans -->     cards of the cans the filter selects
#   <!-- hub:table -->    what each of them may access, as a table
#   <!-- hub:count -->    how many there are (hub_check.py counts again)
#   <!-- hub:example -->  approving and running one of them (the first featured one it selects)
#   <!-- hub:install -->  installing Cantainer
# The filter is a list of names from TOPIC_FILTERS, all of which must hold.

TOPIC_FILTERS = {
    "all": lambda e: True,
    "mcp": lambda e: e.get("category") == "mcp-server",
    "network-none": lambda e: network_of(e["rights"]) == "none",
    "env-none": lambda e: not [v for v in e["rights"].get("env", []) if v not in BASIC_ENV],
    "platform:darwin/arm64": lambda e: any(p["platform"] == "darwin/arm64" for p in e["versions"][0]["platforms"]),
    "category:ai-model": lambda e: e.get("category") == "ai-model",
    "category:security": lambda e: e.get("category") == "security",
}
TOPIC_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+){1,7}")
RESERVED = {"category", "assets", "stylesheets", "search", "topics"}
MARKER = re.compile(r"<!-- hub:([a-z]+) -->")


def selected(topic, cans):
    return [e for e in cans if all(TOPIC_FILTERS[f](e) for f in topic["filter"])]


def read_topics(directory, cans=()):
    """The topic pages' sources, in the order of their `order` field. Refuses an unknown
    filter or marker, a slug that isn't a word list or clashes with a can or the site's own
    folders, and a related topic that doesn't exist."""
    if not directory or not os.path.isdir(directory):
        return []
    names = {e["name"] for e in cans}
    topics = []
    for f in sorted(os.listdir(directory)):
        if not f.endswith(".md"):
            continue
        with open(os.path.join(directory, f), encoding="utf-8") as fh:
            text = fh.read()
        m = re.match(r"\+\+\+\n(.*?)\n\+\+\+\n(.*)\Z", text, re.S)
        if not m:
            raise Refused(f"topics/{f}: no +++ front matter")
        meta = tomllib.loads(m.group(1))
        slug = f[:-3]
        where = f"topics/{f}"
        if not TOPIC_SLUG.fullmatch(slug) or slug in names or slug in RESERVED:
            raise Refused(f"{where}: {slug!r} can't be a topic's address")
        for k in ("title", "description", "filter", "order"):
            if k not in meta:
                raise Refused(f"{where}: no {k}")
        if not 25 <= len(meta["description"]) <= 160 or len(meta["title"]) > TITLE_MAX:
            raise Refused(f"{where}: title over {TITLE_MAX} characters or description outside 25-160")
        unknown = [x for x in meta["filter"] if x not in TOPIC_FILTERS]
        if unknown or not meta["filter"]:
            raise Refused(f"{where}: unknown filter {unknown}")
        for mk in MARKER.findall(m.group(2)):
            if mk not in ("cans", "table", "count", "example", "install"):
                raise Refused(f"{where}: unknown marker hub:{mk}")
        topics.append({"slug": slug, "title": meta["title"], "description": meta["description"],
                       "filter": list(meta["filter"]), "order": int(meta["order"]), "docs": meta.get("docs"),
                       "related": list(meta.get("related", [])), "body": m.group(2), "path": os.path.join(directory, f)})
    slugs = {t["slug"] for t in topics}
    for t in topics:
        for r in t["related"]:
            if r not in slugs:
                raise Refused(f"topics/{t['slug']}.md: related {r!r} isn't a topic")
    return sorted(topics, key=lambda t: (t["order"], t["slug"]))


INSTALL = [
    "```sh",
    "curl -fsSL https://cantainer.github.io/packages/install.sh | sh   # or: brew install cantainer/tap/cantainer",
    "```",
    "",
    f"npm, PyPI, APT, DNF and the static binary are in [Install]({DOCS}getting-started/install/); "
    f"on a Mac, see [Cantainer on a Mac]({DOCS}getting-started/macos/).",
]


def claude_command(name, env, version=None, operand=None):
    ref = f"{name}:{version}" if version else name
    tail = f" {OPERANDS[operand]}" if operand in OPERANDS else ""
    return f"claude mcp add --transport stdio {name}" + "".join(f" -e {v}=..." for v in env) + f" -- canx {ref}{tail}"


def easy(e, page):
    """A can that runs as it is: no variables from you, no paths or URLs to name, and no hosts
    to allow first. The example on a topic page is one of these when there is one, so its two
    lines work as written."""
    rows = {r["kind"]: r for r in access(e["rights"], page.get("args"))}
    return (rows["variables"]["state"] == "none" and not any((page.get("args") or {}).values())
            and not rows["network"]["items"][:1] == ["hosts you allow when you run it (cant run --allow-host)"])


def example(topic, cans, pages, featured):
    chosen = selected(topic, cans)
    if not chosen:
        return ["*No can matches yet.*"]
    by = {e["name"]: e for e in chosen}
    order = [by[n] for n in featured if n in by] + [e for e in chosen if e["name"] not in featured]
    # Easy to run, and showing a narrow label if one can: no network or named hosts first.
    runnable = [x for x in order if easy(x, pages[x["name"]])]
    e = next((x for x in runnable if network_of(x["rights"]) != "any"), (runnable or order)[0])
    name, env = e["name"], pages[e["name"]]["env"]
    lines = [f"# see what {name} may do, and approve it once", f"cant approve {name}"]
    if pages[name]["mcp"]:
        lines += ["# add it to Claude Code (other clients: its page)", claude_command(name, env)]
    else:
        lines += [f"# run it", f"canx {name}"]
    return [f"With [{h(name)}](../{h(name)}/), {md(e['description'], 300)}:", "", code("sh", "\n".join(lines))]


def access_table(chosen, pages, up):
    out = ["| Can | Network | Files | Receives |", "|---|---|---|---|"]
    for e in chosen:
        a = {r["kind"]: r for r in access(e["rights"], pages[e["name"]].get("args"))}
        files = "; ".join(md(a[k]["text"]) for k in ("files read", "files written") if a[k]["state"] != "none") or "none of yours"
        env = ", ".join(f"`{v}`" if re.fullmatch(r"[A-Z0-9_*]{1,64}", v) else md(v) for v in a["variables"]["items"]) or "none"
        out.append(f"| [{h(e['name'])}]({up}{h(e['name'])}/) | {md(a['network']['text'])} | {files} | {env} |")
    return out


def topic_jsonld(t, chosen):
    url = f"{CANONICAL}{t['slug']}/"
    return {
        "@context": "https://schema.org",
        "@graph": [
            {"@type": "CollectionPage", "name": t["title"], "description": t["description"], "url": url,
             "isPartOf": {"@type": "WebSite", "name": "Can Hub", "url": CANONICAL},
             "mainEntity": {"@type": "ItemList", "numberOfItems": len(chosen), "itemListElement": [
                 {"@type": "ListItem", "position": i + 1, "url": f"{CANONICAL}{e['name']}/", "name": e["name"]}
                 for i, e in enumerate(chosen)]}},
            {"@type": "BreadcrumbList", "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "Can Hub", "item": CANONICAL},
                {"@type": "ListItem", "position": 2, "name": t["title"], "item": url}]},
        ],
    }


def topic_count(topic, n):
    return count("filter:" + "+".join(topic["filter"]), n, "can", "cans")


def topic_page(t, cat, pages, featured, topics):
    cans = sorted(cat["cans"], key=lambda e: e["name"])
    chosen = selected(t, cans)
    fill = {
        "cans": lambda: ['<ul class="hub-list">', *[card(e, f"../{e['name']}/") for e in chosen], "</ul>"],
        "table": lambda: access_table(chosen, pages, "../"),
        "count": lambda: [topic_count(t, len(chosen))],
        "example": lambda: example(t, cans, pages, featured),
        "install": lambda: INSTALL,
    }
    body = MARKER.sub(lambda m: "\n".join(fill[m.group(1)]()), t["body"])
    by_slug = {x["slug"]: x for x in topics}
    tail = ["", "## Related", ""]
    tail += [f"- [{by_slug[r]['title']}](../{r}/)" for r in t["related"]]
    if t.get("docs"):
        tail.append(f"- [In the documentation]({DOCS}{t['docs']})")
    tail += ["- [All cans](../)", ""]
    return "\n".join([front(t["title"], t["description"], hide=("navigation",), jsonld=topic_jsonld(t, chosen)),
                      body.rstrip(), *tail])


def llms(cat, topics=()):
    lines = [
        "# Can Hub",
        "",
        "> Signed, sandboxed cans: programs that run with only the files, network and programs "
        "their label grants, enforced by Cantainer. Run one with `canx NAME`.",
        "",
        f"Catalog (JSON, spec/catalog-format.md): {SITE}index.json",
        f"Documentation: {DOCS}",
        "",
        "## Cans",
        "",
    ]
    for e in cat["cans"]:
        desc = clean(e["description"], 300).replace("\n", " ")
        lines.append(f"- [{e['name']}]({SITE}{e['name']}/): {desc}")
    if topics:
        lines += ["", "## Topics", ""]
        lines += [f"- [{t['title']}]({SITE}{t['slug']}/): {t['description']}" for t in topics]
    return "\n".join(lines) + "\n"


def llms_full(cat):
    """Every can's facts in one file for agents: what it does, its label, how to run it."""
    lines = [
        "# Can Hub: every can",
        "",
        "> Signed, sandboxed cans. Each runs with only what its label grants, enforced by "
        "Cantainer; `cant pull` checks the signature, and you approve the label once.",
        "",
    ]
    for e in cat["cans"]:
        lines += [
            f"## {e['name']}",
            "",
            clean(e["description"], 300).replace("\n", " "),
            "",
            f"- Page: {SITE}{e['name']}/",
            f"- Run: canx {e['name']}",
            f"- Reference: {NAMESPACE}/{e['name']}:{e['latest']}@{e['versions'][0]['index']}",
            f"- Platforms: {', '.join(p['platform'] for p in e['versions'][0]['platforms'])}",
            "- Label:",
            *[f"  - {clean(l['text'], 256)}" for l in e["label"]],
            "",
        ]
    return "\n".join(lines)


def git_date(path):
    """The RFC 3339 UTC time of the last commit that changed `path`, or None outside git."""
    log = subprocess.run(["git", "-C", os.path.dirname(os.path.abspath(path)), "log", "-1", "--format=%cI", "--",
                          os.path.basename(path)], capture_output=True, text=True)
    when = log.stdout.strip()
    return utc(when) if log.returncode == 0 and RFC3339.fullmatch(when) else None


def last_changes(cat, src, topics=(), community=(), quarantined=()):
    """{site path: when it last changed}, for the sitemap's lastmod: a can's pages change
    with a release or a newer signed report, a list with its newest can, a hand-written page
    with its last commit. Never the time of the build."""
    def newest(e):
        r = released_of(e) or ""
        dates = [utc(r)] if RFC3339.fullmatch(r) else []
        dates += [utc(r["started"]) for p in e["versions"][0]["platforms"] for r in p.get("reports", [])
                  if RFC3339.fullmatch(r.get("started", ""))]
        return max(dates) if dates else None

    out = {}
    for e in cat["cans"]:
        d = newest(e)
        if d:
            out[f"{e['name']}/"] = out[f"{e['name']}/tags/"] = out[f"{e['name']}/supply-chain/"] = d
    # A quarantined can's pages changed when it was quarantined (or released after).
    for e, q in quarantined:
        d = max(x for x in (newest(e), f"{q['since']}T00:00:00Z") if x)
        out[f"{e['name']}/"] = out[f"{e['name']}/tags/"] = out[f"{e['name']}/supply-chain/"] = d
    all_dates = [d for d in out.values()]
    if all_dates:
        out[""] = max(all_dates)
    for c, group in grouped(cat["cans"]):
        ds = [newest(e) for e in group if newest(e)]
        if ds:
            out[f"category/{c if c in CATEGORIES else 'other'}/"] = max(ds)
    # A community can changes when its publisher builds it again (its SBOM's time) or a newer
    # signed report comes; its list with the newest of them.
    def built(c):
        ds = [utc(x) for p in c["versions"][0]["platforms"]
              for x in [p.get("built", "")] + [r.get("started", "") for r in p.get("reports", [])] if RFC3339.fullmatch(x)]
        return max(ds) if ds else None
    cds = []
    for c in community:
        d = built(c) or out.get("")
        if d:
            out[community_link(c)] = d
            cds.append(d)
    if cds or "" in out:
        out[f"{COMMUNITY_DIR}/"] = max(cds) if cds else out[""]
    for t in topics:
        ds = [d for d in [newest(e) for e in selected(t, cat["cans"])] + [git_date(t["path"])] if d]
        if ds or "" in out:
            out[f"{t['slug']}/"] = max(ds) if ds else out[""]
    for root, _, files in os.walk(src):
        for f in files:
            if not f.endswith(".md"):
                continue
            rel = os.path.relpath(os.path.join(root, f), src).replace(os.sep, "/")
            page = "" if rel == "index.md" else rel[: -len("index.md")] if rel.endswith("/index.md") else rel[:-3] + "/"
            log = subprocess.run(["git", "-C", src, "log", "-1", "--format=%cI", "--", rel], capture_output=True, text=True)
            when = log.stdout.strip()
            if log.returncode == 0 and RFC3339.fullmatch(when):
                out[page] = utc(when)
            elif "" in out:
                out.setdefault(page, out[""])  # outside git: the newest can, never the build
    return out


def sitemap(site, lastmod_file):
    """Adds <lastmod> to the sitemap Zensical wrote, from `generate --lastmod`."""
    import xml.etree.ElementTree as ET

    ns = "http://www.sitemaps.org/schemas/sitemap/0.9"
    ET.register_namespace("", ns)
    with open(lastmod_file, encoding="utf-8") as f:
        dates = json.load(f)
    path = os.path.join(site, "sitemap.xml")
    tree = ET.parse(path)
    missing = []
    for url in tree.getroot().findall(f"{{{ns}}}url"):
        loc = url.find(f"{{{ns}}}loc").text or ""
        page = loc[len(SITE):] if loc.startswith(SITE) else None
        for old in url.findall(f"{{{ns}}}lastmod"):
            url.remove(old)
        if page in dates:
            ET.SubElement(url, f"{{{ns}}}lastmod").text = dates[page]
        else:
            missing.append(loc)
    if missing:
        raise Refused("sitemap: no date for " + ", ".join(missing[:5]))
    tree.write(path, encoding="UTF-8", xml_declaration=True)


def generate(args):
    opts = parse(args, ["--facts", "--src", "--out", "--commit"], ["--recipes", "--generated", "--lastmod", "--featured", "--topics", "--community", "--quarantine"], ["--skip-unpublished"])
    recipes = opts.get("--recipes", "recipes")
    generated = opts.get("--generated") or __import__("datetime").datetime.now(
        __import__("datetime").timezone.utc
    ).strftime("%Y-%m-%dT%H:%M:%SZ")
    cat, pages, missing = catalog(recipes, opts["--facts"], opts["--commit"], generated, "--skip-unpublished" in opts)
    cat, quarantined = quarantined_of(cat, read_quarantine(opts.get("--quarantine"), recipes))
    home = home_of(cat, opts.get("--featured"), opts["--facts"], recipes)
    topics = read_topics(opts.get("--topics"), cat["cans"])
    sources = community_sources(opts.get("--community"))
    community = community_cans(sources, opts["--facts"])
    write_site(cat, pages, opts["--src"], opts["--out"], home, topics, sources, community, quarantined)
    if opts.get("--lastmod"):
        with open(opts["--lastmod"], "w", encoding="utf-8") as f:
            json.dump(last_changes(cat, opts["--src"], topics, community, quarantined), f, indent=1, sort_keys=True)
    for name in missing:
        print(f"hub: {name} isn't published yet; left out", file=sys.stderr)
    for e, _ in quarantined:
        print(f"hub: {e['name']} {e['latest']} is quarantined; off the index, its page kept", file=sys.stderr)
    print(f"hub: {len(cat['cans'])} cans and {len(community)} community cans written to {opts['--out']}")


def write_site(cat, pages, src, out, home=None, topics=(), sources=(), community=(), quarantined=()):
    if os.path.exists(out):
        shutil.rmtree(out)
    shutil.copytree(src, out)

    def write(rel, text):
        path = os.path.join(out, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    write("index.md", hub_page(cat, home, topics, community))
    write(f"{COMMUNITY_DIR}/index.md", community_index(sources, community, cat["generated"]))
    write("community.json", json.dumps(community_json(community), indent=1, ensure_ascii=False) + "\n")
    for c in community:
        write(f"{community_link(c)}index.md", community_page(c, cat["generated"]))
    write("feed.xml", feed(cat))
    write("index.json", json.dumps(cat, indent=1, ensure_ascii=False) + "\n")
    write("llms.txt", llms(cat, topics))
    featured = (home or {}).get("featured", [])
    for t in topics:
        write(f"{t['slug']}/index.md", topic_page(t, cat, pages, featured, topics))
    write("llms-full.txt", llms_full(cat))
    write("badge.svg", hub_badge())
    for e, q in quarantined:
        write(f"{e['name']}/index.md", can_page(e, pages[e["name"]], cat["generated"], q))
        write(f"{e['name']}/tags/index.md", tags_page(e, cat["generated"]))
        write(f"{e['name']}/supply-chain/index.md", supply_chain_page(e, pages[e["name"]], cat["generated"]))
    for e in cat["cans"]:
        write(f"{e['name']}/index.md", can_page(e, pages[e["name"]], cat["generated"]))
        write(f"{e['name']}/tags/index.md", tags_page(e, cat["generated"]))
        write(f"{e['name']}/supply-chain/index.md", supply_chain_page(e, pages[e["name"]], cat["generated"]))
        write(f"{e['name']}/badge.svg", version_badge(e))
        write(f"{e['name']}/badge-network.svg", network_badge(e))
        write(f"{e['name']}/shields.json", json.dumps(shields_json(e)) + "\n")
    for c, group in grouped(cat["cans"]):
        slug = c if c in CATEGORIES else "other"
        write(f"category/{slug}/index.md", category_page(c, group))


def parse(args, required, optional, flags):
    opts, i = {}, 0
    while i < len(args):
        a = args[i]
        if a in flags:
            opts[a] = True
            i += 1
        elif a in required + optional and i + 1 < len(args):
            opts[a] = args[i + 1]
            i += 2
        else:
            sys.exit(f"hub: unexpected argument {a!r}")
    for r in required:
        if r not in opts:
            sys.exit(f"hub: {r} is required")
    return opts


# ---- Self-test --------------------------------------------------------------------------------

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures", "hub")
HOSTILE = [
    "<script>alert(1)</script>",
    "<img src=x onerror=alert(1)>",
    "[x](javascript:alert(1))",
    "{: onclick=alert(1) }",
    "\x1b[31mred\x1b[0m",
    "\x1b]8;;https://evil.example\x07link\x1b]8;;\x07",
    "![i](https://evil.example/i.png)",
    "| a | b |",
    "<!-- c -->",
]


def self_test():
    # A reserved name is refused before anything else is read.
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "Canfile"), "w") as f:
            f.write('name = "search"\nversion = "1.0.0"\n')
        try:
            entry("search", d, d, "c")
        except Refused as e:
            assert "reserves for its commands" in str(e), e
        else:
            raise AssertionError("a reserved name was accepted")
    # Release dates come from git; the fixtures' are fixed here, so pages don't depend on the
    # checkout's history.
    def FIXED(recipe_dir):
        if recipe_dir.endswith("memory"):
            return {"2.2.3": "2026-12-15T10:00:00Z", "2.2.1": "2026-11-20T08:30:00+02:00"}
        return {}

    def NONE(recipe_dir):
        return {}

    # releases_of on a real repository: the earliest commit per version; an edit that keeps
    # the version (the second commit) is no release; outside git, nothing.
    with tempfile.TemporaryDirectory() as repo:
        def commit(text, date):
            with open(os.path.join(repo, "Canfile"), "w") as f:
                f.write(text)
            env = dict(os.environ, GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
            for args in (["add", "Canfile"], ["commit", "-qm", "x"]):
                subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                "-c", "commit.gpgsign=false", *args], check=True, env=env, capture_output=True)
        subprocess.run(["git", "init", "-q", repo], check=True)
        commit('name = "x"\nversion = "1.0"\n', "2026-01-01T00:00:00Z")
        commit('name = "x"\nversion = "1.0"\ndescription = "d"\n', "2026-02-01T00:00:00Z")
        commit('name = "x"\nversion = "1.1"\ndescription = "d"\n', "2026-03-01T00:00:00Z")
        got = releases_of(repo)
        assert sorted(got) == ["1.0", "1.1"] and got["1.0"].startswith("2026-01-01") and got["1.1"].startswith("2026-03-01"), got
    with tempfile.TemporaryDirectory() as notgit:
        assert releases_of(notgit) == {}

    # Text helpers.
    assert clean("a\x1b[31mb\x1b[0mc\x07\x00d") == "abcd"
    assert clean("x" * 10, 5) == "xxxx…"
    for s in HOSTILE:
        m = md(s)
        for bad in ("<", ">", "[", "](", "{:", "\x1b", "javascript:", "!["):
            assert bad not in m, (s, m)
        assert "<" not in h(s) and '"' not in h(s + '"')
    assert span("create_entities") == "`create_entities`" and span("a`b") == "a&#96;b"
    # One pass: an apostrophe is &#39;, not a reference whose `#` was escaped again.
    assert md("Brave's & \"x\" <y>") == "Brave&#39;s &#38; &#34;x&#34; &#60;y&#62;", md("Brave's & \"x\" <y>")
    assert safe_url("https://example.com/a b") is None
    assert safe_url("http://example.com") is None
    assert safe_url("javascript:alert(1)") is None
    assert safe_url("https://u:p@example.com") is None
    assert safe_url("https://example.com/x)y") == "https://example.com/x%29y"
    assert safe_url('https://example.com/"><x') == "https://example.com/%22%3E%3Cx"
    assert upstream_of({"npm": "@scope/pkg@1.2.3"})[0] == {"type": "npm", "name": "@scope/pkg", "version": "1.2.3"}
    assert upstream_of({"pypi": "mcp-server-time==2026.11.27"})[1] == "https://pypi.org/project/mcp-server-time/"
    assert upstream_of({"url": "https://github.com/o/r/releases/download/v1/x.tgz"})[1] == "https://github.com/o/r"

    # The fixtures: three good cans.
    recipes, facts = os.path.join(FIXTURES, "recipes"), os.path.join(FIXTURES, "facts")
    cat, pages, missing = catalog(recipes, facts, "7ea945c", "2026-12-16T12:00:00Z", skip_unpublished=True, released=FIXED)
    assert [c["name"] for c in cat["cans"]] == ["memory", "model", "websearch"], cat["cans"]
    assert missing == ["unpublished"], missing
    mem = cat["cans"][0]
    assert mem["category"] == "mcp-server" and mem["keywords"] == ["memory", "knowledge-graph"]
    assert mem["upstream"] == {"type": "npm", "name": "@modelcontextprotocol/server-memory", "version": "2.2.3"}
    assert [p["platform"] for p in mem["versions"][0]["platforms"]] == ["linux/amd64", "linux/arm64"]
    assert mem["versions"][1:] == [
        {
            "version": "2.2.1",
            "index": "sha256:" + "1" * 64,
            "platforms": [
                {"platform": "linux/amd64", "manifest": "sha256:" + "2" * 64, "size": 30455986},
                {"platform": "linux/arm64", "manifest": "sha256:" + "3" * 64, "size": 28950001},
            ],
            "released": "2026-11-20T08:30:00+02:00",
        }
    ], mem["versions"][1:]
    assert mem["versions"][0]["released"] == "2026-12-15T10:00:00Z"
    # The registry's size reaches the latest version's platforms when the manifests match.
    assert [p.get("size") for p in mem["versions"][0]["platforms"]] == [30464557, 28959607]
    assert mem["sbom"]["licenses"] == {"MIT": 88, "ISC": 6}
    assert mem["versions"][0]["platforms"][0]["reports"][0]["label"] == "gitleaks"
    assert len(mem["versions"][0]["platforms"][1]["reports"]) == 0, "unsigned reports are left out"
    search = cat["cans"][2]
    assert network_of(search["rights"]) == "hosts" and pages["websearch"]["env"] == ["SEARCH_API_KEY"]
    assert "homepage" not in cat["cans"][1] or cat["cans"][1]["homepage"].startswith("https://")

    # What a can may access: the same summary from a Canfile (the README) as from its published
    # can (the pages), for every fixture.
    for e in cat["cans"]:
        with open(os.path.join(recipes, e["name"], "Canfile"), "rb") as f:
            cf = tomllib.load(f)
        assert access(rights_of_canfile(cf), args_of_canfile(cf)) == access(e["rights"], args_of_canfile(cf)), e["name"]
    rows = {r["kind"]: r for r in access(mem["rights"], {})}
    assert [r["kind"] for r in access({})] == ["files read", "files written", "network", "variables", "programs"]
    assert rows["files written"] == {"kind": "files written", "state": "scoped", "text": "reads and writes ~/.local/share/mcp-memory",
                                     "items": ["~/.local/share/mcp-memory"]}, rows
    assert rows["network"]["state"] == "none" and rows["variables"]["state"] == "none", rows  # HOME is basic
    assert access({})[0]["state"] == "unknown", "argument kinds not known is not none"
    gh = {r["kind"]: r for r in access({"network": {"hosts": {"hosts": ["api.github.com:443", "x.example:8443"], "from_env": ["GITHUB_HOST"]}},
                                        "env": ["GITHUB_TOKEN"], "write": ["$CWD"], "exec": ["git"]}, {"url": True})}
    assert gh["network"]["items"] == ["api.github.com", "x.example:8443", "the host in $GITHUB_HOST",
                                      "the hosts of URLs you name on its command line"], gh
    assert gh["files written"]["state"] == "broad" and gh["programs"]["text"] == "may run git"
    # The split form { host, port, default } (0.0.56), as the can's rights write it.
    split = {"capabilities": {"network": {"allow": [], "allow_env": ["URI", {"host": "DB_HOST", "port": "DB_PORT", "default": 3306}]}}}
    assert env_hosts(split["capabilities"]["network"]) == ["URI", "DB_HOST:DB_PORT"]
    assert rights_of_canfile(split)["network"] == {"hosts": {"from_env": ["DB_HOST:DB_PORT", "URI"]}}
    assert label_differences(split, {"network": {"hosts": {"from_env": ["DB_HOST:DB_PORT", "URI"]}}}) == []
    assert label_differences(split, {"network": {"hosts": {"from_env": ["URI"]}}}) != []
    sp = {r["kind"]: r for r in access(rights_of_canfile(split), {})}["network"]
    assert sp["items"] == ["the host in $DB_HOST (its port in $DB_PORT)", "the host in $URI"], sp
    assert {r["kind"]: r for r in access({"network": "any"}, {})}["network"]["state"] == "broad"
    empty = {r["kind"]: r for r in access({"network": {"hosts": {}}}, {})}["network"]
    assert empty["items"] == ["hosts you allow when you run it (cant run --allow-host)"]
    assert empty["text"] == "only hosts you allow when you run it (cant run --allow-host)"
    assert args_of_canfile({"args": {"operands": "rw", "options": {"-u": "url"}}}) == {"read": False, "write": True, "url": True}
    assert platforms_of_canfile({"build": {"darwin": {}}})[-1] == "darwin/arm64" and len(platforms_of_canfile({})) == 2
    # [about] title and [about.env]: checked, catalog-shaped, sorted; only variables it passes.
    cf = {"env": {"pass": ["GITHUB_TOKEN", "GRAFANA_*"]},
          "about": {"title": "GitHub MCP Server", "env": {
              "GRAFANA_URL": {"description": "Your Grafana"},
              "GITHUB_TOKEN": {"required": True, "description": "A token"}}}}
    a = about_of(cf)
    assert a["title"] == "GitHub MCP Server" and a["variables"] == [
        {"name": "GITHUB_TOKEN", "required": True, "description": "A token"},
        {"name": "GRAFANA_URL", "required": False, "description": "Your Grafana"}], a
    assert about_of({})["title"] is None and about_of({})["variables"] == []
    for bad in ({"about": {"title": " padded"}}, {"about": {"title": "x" * 61}}, {"about": {"title": "a\x07b"}},
                {"about": {"env": {"OTHER": {}}}, "env": {"pass": ["GITHUB_TOKEN"]}},
                {"about": {"env": {"GITHUB_TOKEN": {"secret": True}}}, "env": {"pass": ["GITHUB_TOKEN"]}},
                {"about": {"env": {"GITHUB_TOKEN": {"required": "yes"}}}, "env": {"pass": ["GITHUB_TOKEN"]}},
                {"about": {"env": {"GITHUB_TOKEN": {"description": ""}}}, "env": {"pass": ["GITHUB_TOKEN"]}}):
        try:
            about_of(bad)
            raise AssertionError(f"accepted {bad}")
        except Refused:
            pass
    wf, c = "https://github.com/cantainer/cans/.github/workflows/build.yml@refs/heads/main", "a" * 40
    assert workflow_page(wf, c, "https://github.com/cantainer/cans") == \
        f"https://github.com/cantainer/cans/blob/{c}/.github/workflows/build.yml"
    # A reusable workflow from another repository: at its own ref, not the caller's commit.
    assert workflow_page("https://github.com/o/r/.github/workflows/w.yaml@refs/tags/v1", c,
                         "https://github.com/cantainer/cans") == "https://github.com/o/r/blob/v1/.github/workflows/w.yaml"
    assert workflow_page(wf, None, None) == "https://github.com/cantainer/cans/blob/main/.github/workflows/build.yml"
    for bad in ("https://github.com/cantainer/cans/.github/workflows/build.yml", "https://evil.example/o/r/.github/workflows/w.yml@refs/heads/main",
                "https://github.com/o/r/.github/workflows/w.yml@refs/heads/main)<script>", None, ""):
        assert workflow_page(bad, c, "https://github.com/o/r") is None, bad
    vl = "\n".join(variables_list({"variables": a["variables"] + [{"name": "X_Y", "description": "a | b"}]}))
    assert "| `GITHUB_TOKEN` | required | A token |" in vl and "| `X_Y` | optional | a &#124; b |" in vl, vl
    assert variables_list({}) == []
    base = {"catalog_version": 1, "cans": [{"name": "x", "description": "d", "latest": "1", "versions": [{"version": "1"}]}]}
    check_catalog(base)
    for extra in ({"title": "y" * 61}, {"variables": [{"name": "B"}, {"name": "A"}]},
                  {"variables": [{"name": "A"}, {"name": "A"}]}, {"variables": [{"name": "a"}]},
                  {"variables": [{"name": "A", "required": 1}]}):
        bad = json.loads(json.dumps(base))
        bad["cans"][0].update(extra)
        try:
            check_catalog(bad)
            raise AssertionError(f"accepted {extra}")
        except Refused:
            pass
    assert args_of_canfile({"args": {"operands": "none", "options": {"--repository": "rw"}}})["write"]
    # Supply chain: build claims checked, hostile values dropped or escaped, every scan state.
    good = {"repository": "https://github.com/cantainer/cans", "commit": "a" * 40, "ref": "refs/heads/main",
            "workflow": "https://github.com/cantainer/cans/.github/workflows/build.yml@refs/heads/main",
            "trigger": "push", "run": "https://github.com/cantainer/cans/actions/runs/9/attempts/1",
            "runner": "github-hosted", "visibility": "public"}
    assert build_of({"signature": {"build": good}}) == good
    assert build_of({"signature": {}}) is None and build_of({}) is None
    evil = build_of({"signature": {"build": {"run": "https://evil.example/x", "commit": "nothex", "repository": "javascript:x",
                                             "trigger": "push<script>", "workflow": "http://github.com/x"}}})
    assert evil == {"trigger": "push<script>"}, evil
    cfg = {"default": ["gitleaks", "osv"], "runtime": {"node": ["guarddog"]}, "platforms": {"guarddog": ["linux"]}}
    assert expected_scans("x", "node", "darwin/arm64", cfg) == [("gitleaks", True), ("osv", True), ("guarddog", False)]
    reps = [{"label": "gitleaks", "tool": "gitleaks 8", "started": "2026-12-01T00:00:00Z", "results": 0, "levels": {}},
            {"label": "osv", "tool": "osv 2", "started": "2026-12-01T00:00:00Z", "results": 1, "levels": {"warning": 1}},
            {"label": "lint", "tool": "cant lint", "started": "2026-12-01T00:00:00Z", "results": 0, "levels": {}}]
    st = {r["scanner"]: r["state"] for r in scan_rows("x", "node", "darwin/arm64", reps, "2026-12-20T00:00:00Z", cfg)}
    assert st == {"gitleaks": "scanned", "osv": "outdated", "guarddog": "unavailable", "lint": "scanned"}, st
    st = {r["scanner"]: r["state"] for r in scan_rows("x", "node", "linux/amd64", reps[:1], "2026-12-02T00:00:00Z", cfg)}
    assert st == {"gitleaks": "scanned", "osv": "none", "guarddog": "none"}, st
    # OMG: incomplete before anything else (never "scanned"), outdated like OSV's.
    cfg_omg = dict(cfg, default=["gitleaks", "osv", "omg"])
    omg = [{"label": "omg", "tool": "OMG Security", "started": "2026-12-19T00:00:00Z", "results": 0, "levels": {},
            "incomplete": ["node 24 can't be looked up"]},
           {"label": "osv", "tool": "osv 2", "started": "2026-12-19T00:00:00Z", "results": 0, "levels": {}}]
    st = {r["scanner"]: r["state"] for r in scan_rows("x", None, "linux/amd64", omg, "2026-12-20T00:00:00Z", cfg_omg)}
    assert st == {"gitleaks": "none", "osv": "scanned", "omg": "incomplete"}, st
    old = [dict(omg[0], incomplete=[], started="2026-12-01T00:00:00Z")]
    st = {r["scanner"]: r["state"] for r in scan_rows("x", None, "linux/amd64", old, "2026-12-20T00:00:00Z", cfg_omg)}
    assert st["omg"] == "outdated", st
    st = {r["scanner"]: r["state"] for r in scan_rows("x", None, "linux/amd64", [dict(omg[0], label="extra")], "2026-12-20T00:00:00Z", cfg_omg)}
    assert st["extra"] == "incomplete", st
    assert days_between("x", "2026-12-02T00:00:00Z") is None
    lock = {"build": {"runtime": "node@24", "npm": "@scope/pkg@1.2.3"},
            "lock": {"runtime": {"amd64": {"url": "https://nodejs.org/n.tar.xz", "sha256": "b" * 64}},
                     "npm": {"node_modules/@scope/pkg": {"version": "1.2.3", "resolved": "https://registry.npmjs.org/p.tgz", "integrity": "sha512-x"}},
                     "libs": {"amd64": {"libc6": {}, "gcc-14-base": {}}}, "sources": {"glibc_2": {}}}}
    up = upstream_of_lock(lock, "linux/amd64")
    assert up["runtime"]["url"] == "https://nodejs.org/n.tar.xz" and up["program"]["name"] == "@scope/pkg", up
    assert up["debian"] == 2 and up["sources"] == 1 and set(upstream_of_lock(lock, "darwin/arm64")) == {"program", "sources"}
    py = {"build": {"pypi": "mcp_server_git==1"}, "lock": {"pypi": {"amd64": {"mcp-server-git": {"version": "1", "url": "https://files.pythonhosted.org/x.whl", "sha256": "c" * 64}}}}}
    assert upstream_of_lock(py, "linux/amd64")["program"]["version"] == "1"
    assert pinned({"url": "https://x.example/a", "sha256": "short"}) is None
    assert recipe_at(tempfile.gettempdir(), None) is None
    # The README's table: written between its markers, checked, refused when stale; a
    # description can't break out of its cell.
    with tempfile.TemporaryDirectory() as tmp:
        rdir = os.path.join(tmp, "recipes")
        shutil.copytree(recipes, rdir)
        path = os.path.join(tmp, "README.md")
        with open(path, "w") as f:
            f.write(f"# x\n\n{README_BEGIN}\nold\n{README_END}\n\nafter\n")
        try:
            readme(rdir, path, check=True)
            raise AssertionError("a stale table passed the check")
        except Refused as e:
            assert "out of date" in str(e)
        readme(rdir, path)
        readme(rdir, path, check=True)
        text = open(path).read()
        assert text.startswith("# x\n\n") and text.endswith(f"{README_END}\n\nafter\n")
        assert "[`memory`](https://cantainer.github.io/cans/memory/)" in text and "`api.search.example`" in text, text
        canfile = os.path.join(rdir, "websearch", "Canfile")
        with open(canfile) as f:
            c = f.read().replace('description = "A search API as MCP tools"', 'description = "a | b <script> [x](y) `c`"')
        with open(canfile, "w") as f:
            f.write(c)
        readme(rdir, path)
        row = next(l for l in open(path) if "/websearch/" in l)
        assert row.count("|") == 7 and "<script>" not in row and "](y)" not in row and "`c`" not in row, row
        with open(path, "w") as f:
            f.write("no markers\n")
        try:
            readme(rdir, path)
            raise AssertionError("a README without markers")
        except Refused:
            pass

    # The home page: featured cans that are published, the recorded approval of the current
    # version only, counts from the catalog; a featured name that isn't a recipe stops it.
    featured = os.path.join(FIXTURES, "featured.toml")
    home = home_of(cat, featured, facts, recipes)
    assert home["featured"] == ["websearch", "memory"], home
    assert home["first_run"]["name"] == "memory" and home["first_run"]["lines"][1] == "  ! read and write ~/.local/share/mcp-memory", home
    assert home_of(cat, None, facts, recipes) == {"featured": [], "first_run": None}
    assert counts(cat["cans"]) == {"cans": 3, "mcp": 1, "offline": 2, "macos": 0}, counts(cat["cans"])
    with tempfile.TemporaryDirectory() as tmp:
        bad = os.path.join(tmp, "featured.toml")
        with open(bad, "w") as f:
            f.write('featured = ["nope"]\n')
        try:
            home_of(cat, bad, facts, recipes)
            raise AssertionError("a featured can that isn't a recipe")
        except Refused as e:
            assert "nope isn't a recipe" in str(e)
        # An approval of another version, or of another can, isn't shown.
        f2 = os.path.join(tmp, "facts")
        os.makedirs(f2)
        with open(os.path.join(f2, "first-run.json"), "w") as f:
            json.dump({"name": "memory", "version": "2.2.1", "output": "old"}, f)
        assert home_of(cat, featured, f2, recipes)["first_run"] is None
        with open(os.path.join(f2, "first-run.json"), "w") as f:
            json.dump({"name": "memory", "version": "2.2.3", "output": "<script>x</script>\n\x1b[31m! red\x1b[0m"}, f)
        page = hub_page(cat, home_of(cat, featured, f2, recipes))
        assert "<script>x" not in page and "\x1b" not in page and "&#60;script&#62;x" in page, page
    page = hub_page(cat, home)
    assert '<strong data-hub-count="cans">3</strong> cans' in page and '<strong data-hub-count="mcp">1</strong> MCP server' in page
    assert page.index("## Featured") < page.index("## All cans") and "cant approve memory" in page
    assert json.loads(re.search(r"^title: (.*)$", page, re.M).group(1)) == HOME_TITLE

    # MCP clients: every format from one spec, each parsing as its language and running the
    # spec's own command; the collect job's check on the page; what the can runs, by name.
    import shlex

    spec = client_spec("qwen.x", "1.0", ["TOKEN"], "rw")
    configs = {c: (lang, text) for c, _, lang, text in client_configs(spec)}
    assert list(configs) == ["Claude Code", "Claude Desktop", "VS Code", "Codex CLI", "Other clients"]
    argv = shlex.split(configs["Claude Code"][1])
    assert argv[argv.index("--") + 1:] == ["canx", "qwen.x:1.0", "/path/to/directory"] and "TOKEN=..." in argv
    for c in ("Claude Desktop", "Other clients"):
        assert json.loads(configs[c][1])["mcpServers"]["qwen.x"] == {"command": "canx", "args": ["qwen.x:1.0", "/path/to/directory"], "env": {"TOKEN": "..."}}
    assert json.loads(configs["VS Code"][1])["mcpServers"]["qwen.x"]["type"] == "stdio"
    codex_cli, toml_text = configs["Codex CLI"][1].split("\n\n# ~/.codex/config.toml\n")
    assert shlex.split(codex_cli)[-3:] == ["canx", "qwen.x:1.0", "/path/to/directory"] and "--env" in codex_cli
    assert tomllib.loads(toml_text)["mcp_servers"]["qwen.x"] == {"command": "canx", "args": ["qwen.x:1.0", "/path/to/directory"], "env": {"TOKEN": "..."}}
    assert client_spec("m", "2", [])["args"] == ["m:2"]
    assert claude_command("fs", [], operand="rw") == "claude mcp add --transport stdio fs -- canx fs /path/to/directory"
    assert pages["memory"]["checks"] == [{"platform": "linux/amd64", "ok": True, "tools": 9, "checked": "2026-12-16T09:50:00Z", "reason": ""}]
    assert check_note(pages["memory"]) == ["Checked 2026&#45;12&#45;16: started from this configuration on Linux x86&#45;64, it answered and listed 9 tools."], check_note(pages["memory"])
    assert check_note(pages["websearch"])[0].startswith("Not checked from this configuration: it exited")
    assert check_note({"checks": []}) == []
    known = also_known_as(mem)
    assert known[0].startswith("[@modelcontextprotocol/server&#45;memory](https://www.npmjs.com/package/@modelcontextprotocol/server-memory) 2&#46;2&#46;3 (npm)"), known
    assert known[1] == "[modelcontextprotocol/servers](https://github.com/modelcontextprotocol/servers) on GitHub", known
    summary = "\n".join(permission_summary(search, pages["websearch"]))
    assert "hub-state-scoped" in summary and "A token it receives" in summary and "Only api&#46;search&#46;example" in summary, summary

    # Topic pages: read and checked, filled from the catalog, in llms.txt; bad sources refused.
    topics = read_topics(os.path.join(HERE, "..", "hub", "topics"), cat["cans"])
    assert [t["order"] for t in topics] == sorted(t["order"] for t in topics) and len(topics) >= 7
    offline = next(t for t in topics if t["slug"] == "offline-mcp-servers")
    assert [e["name"] for e in selected(offline, cat["cans"])] == ["memory", "model"]
    page = topic_page(offline, cat, pages, home["featured"], topics)
    assert "<!-- hub:" not in page and '<strong data-hub-count="filter:network-none">2</strong> cans' in page, page
    assert "cant approve memory" in page and "claude mcp add --transport stdio memory -- canx memory" in page
    assert "| [memory](../memory/) | no network | reads and writes &#126;/&#46;local/share/mcp&#45;memory | none |" in page, page
    ld = json.loads(json.loads(re.search(r"^jsonld: (.*)$", page, re.M).group(1)))
    assert ld["@graph"][0]["@type"] == "CollectionPage" and ld["@graph"][0]["mainEntity"]["numberOfItems"] == 2
    assert all(f"({SITE}{t['slug']}/)" in llms(cat, topics) for t in topics)
    assert "hub-topics" in hub_page(cat, home, topics)
    macos = next(t for t in topics if t["slug"] == "macos-mcp-servers")
    assert selected(macos, cat["cans"]) == [] and "No can matches yet" in topic_page(macos, cat, pages, [], topics)
    with tempfile.TemporaryDirectory() as tmp:
        def refused(name, text, want):
            for f in os.listdir(tmp):
                os.remove(os.path.join(tmp, f))
            with open(os.path.join(tmp, name), "w") as f:
                f.write(text)
            try:
                read_topics(tmp, cat["cans"])
                raise AssertionError(f"{name} accepted")
            except Refused as e:
                assert want in str(e), (want, str(e))
        ok = '+++\ntitle = "T"\ndescription = "%s"\nfilter = ["mcp"]\norder = 1\n+++\nbody\n' % ("d" * 40)
        refused("memory.md", ok, "can't be a topic's address")
        refused("category.md", ok, "can't be a topic's address")
        refused("a-b.md", ok.replace('["mcp"]', '["stars"]'), "unknown filter")
        refused("a-b.md", ok.replace("body", "<!-- hub:secret -->"), "unknown marker")
        refused("a-b.md", ok.replace("d" * 40, "short"), "description outside")
        refused("a-b.md", ok.replace("order = 1", 'order = 1\nrelated = ["nope"]'), "related 'nope'")
        refused("a-b.md", "no front matter", "no +++")
    assert read_topics(None) == [] and read_topics("/nonexistent") == []

    # The Atom feed: valid, newest release first, every value escaped.
    import xml.etree.ElementTree as ET

    atom = "{http://www.w3.org/2005/Atom}"
    root = ET.fromstring(feed(cat).split("\n", 1)[1])
    entries = root.findall(f"{atom}entry")
    assert [e.findtext(f"{atom}title") for e in entries] == ["memory 2.2.3", "memory 2.2.1"], [e.findtext(f"{atom}title") for e in entries]
    assert entries[0].findtext(f"{atom}updated") == "2026-12-15T10:00:00Z" and entries[1].findtext(f"{atom}updated") == "2026-11-20T06:30:00Z"
    assert entries[0].find(f"{atom}link").get("href") == f"{SITE}memory/tags/#v-2.2.3"
    assert root.findtext(f"{atom}updated") == "2026-12-15T10:00:00Z"
    evil_cat = dict(cat, cans=[dict(cat["cans"][0], description="</summary><x>&")])
    assert ET.fromstring(feed(evil_cat).split("\n", 1)[1]).find(f"{atom}entry").findtext(f"{atom}summary").startswith("</summary><x>&")
    assert ET.fromstring(feed(dict(cat, cans=[])).split("\n", 1)[1]).findtext(f"{atom}updated") == cat["generated"]

    # Quarantine (factory/quarantine.toml): off the index and lists, the page kept with a banner.
    fx_recipes = os.path.join(FIXTURES, "recipes")
    with tempfile.TemporaryDirectory() as tmp:
        qf = os.path.join(tmp, "quarantine.toml")

        def quarantine_file(text):
            with open(qf, "w") as f:
                f.write(text)
            return qf
        assert read_quarantine(None, fx_recipes) == {}
        good = ('[[can]]\nname = "memory"\nversions = ["2.2.3"]\nreason = "<b>CVE-1</b> in its parser"\n'
                'since = "2026-12-29"\nadvisories = ["CVE-1"]\ninstead = "websearch"\n')
        q = read_quarantine(quarantine_file(good), fx_recipes)
        assert q["memory"]["instead"] == "websearch"
        for text, want in [
            ('[[can]]\nname = "nope"\nversions = ["1"]\nreason = "r"\nsince = "2026-12-29"\n', "isn't a recipe"),
            (good + good, "listed twice"),
            ('[[can]]\nname = "memory"\nversions = []\nreason = "r"\nsince = "2026-12-29"\n', "versions"),
            ('[[can]]\nname = "memory"\nversions = ["1"]\nreason = ""\nsince = "2026-12-29"\n', "reason"),
            ('[[can]]\nname = "memory"\nversions = ["1"]\nreason = "r"\nsince = "soon"\n', "since"),
            ('[[can]]\nname = "memory"\nversions = ["1"]\nreason = "r"\nsince = "2026-12-29"\nadvisories = "x"\n', "advisories"),
            ('[[can]]\nname = "memory"\nversions = ["1"]\nreason = "r"\nsince = "2026-12-29"\ninstead = "memory"\n', "instead"),
            ('[[can]]\nname = "memory"\nversions = ["1"]\nreason = "r"\nsince = "2026-12-29"\nwhy = 1\n', "unknown keys"),
            ('[[can]]\nname = "../x"\n', "isn't a can name"),
            ('other = 1\n', "unknown keys"),
        ]:
            try:
                read_quarantine(quarantine_file(text), fx_recipes)
                raise AssertionError(f"accepted: {text}")
            except Refused as e:
                assert want in str(e), (want, str(e))
        kept, out = quarantined_of(cat, q)
        assert [e["name"] for e, _ in out] == ["memory"] and "memory" not in [e["name"] for e in kept["cans"]]
        assert quarantined_of(cat, {"memory": dict(q["memory"], versions=["v2.2.1"])})[1] == [], "another version"
        site = os.path.join(tmp, "site")
        src = os.path.join(tmp, "src")
        os.makedirs(src)
        write_site(kept, pages, src, site, quarantined=out)
        page = open(os.path.join(site, "memory", "index.md")).read()
        assert '!!! danger "Quarantined"' in page and "&#60;b&#62;CVE" in page and "<b>" not in page, page
        assert "Use [websearch](../websearch/) instead." in page, page
        assert "## Run it" not in page and "hub-rail" not in page and "canx memory" not in page, page
        assert 'description: "memory 2.2.3 is quarantined on Can Hub' in page, page
        assert "../category/" not in page, "no link to a category page that may not exist"
        assert os.path.isfile(os.path.join(site, "memory", "tags", "index.md"))
        dates = last_changes(kept, src, quarantined=out)
        assert dates["memory/"] == dates["memory/tags/"] == "2026-12-29T00:00:00Z", dates
        assert "memory" not in [e["name"] for e in read_json(os.path.join(site, "index.json"))["cans"]]
        for rel in ("index.md", "llms.txt", "feed.xml"):
            assert "memory/" not in open(os.path.join(site, rel)).read().replace("mcp-memory", ""), rel

    # The site: pages exist, the catalog round-trips, nothing hostile in the output.
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "src")
        os.makedirs(src)
        with open(os.path.join(src, "about.md"), "w") as f:
            f.write("# About\n")
        out = os.path.join(tmp, "out")
        write_site(cat, pages, src, out)
        for rel in ("index.md", "index.json", "llms.txt", "about.md", "memory/index.md",
                    "category/mcp-server/index.md", "category/ai-model/index.md"):
            assert os.path.isfile(os.path.join(out, rel)), rel
        assert read_json(os.path.join(out, "index.json")) == cat
        page = open(os.path.join(out, "websearch", "index.md")).read()
        assert "claude mcp add --transport stdio websearch -e SEARCH_API_KEY=... -- canx websearch:1.0.0" in page
        assert '=== "Claude Desktop"' in page and "Not checked from this configuration" in page
        assert "**network: api.search.example:443**" not in page  # not notable
        assert "- network: api.search.example:443" in page.replace("&#46;", ".").replace("&#58;", ":")
        sc = open(os.path.join(out, "memory", "supply-chain", "index.md")).read()
        assert "[run 1](https://github.com/cantainer/cans/actions/runs/1/attempts/1)" in sc, sc
        # The workflow links to its file at the build's commit; the identity itself is a 404.
        assert ("(https://github.com/cantainer/cans/blob/1234567890abcdef1234567890abcdef12345678/"
                ".github/workflows/build.yml)") in sc, sc
        assert "build.yml@refs/heads/main)" not in sc, sc
        assert "| Linux arm64 | unknown | unknown | unknown | unknown | unknown |" in sc and "CycloneDX" in sc
        assert "| guarddog | no signed report |" in sc and 'aria-current="page">Supply chain' in sc
        assert not re.search(r"\b(safe|score|secure)\b", sc.lower()), "the supply chain never gives a verdict"
        golden = open(os.path.join(FIXTURES, "memory.md")).read()
        got = open(os.path.join(out, "memory", "index.md")).read()
        if os.environ.get("HUB_UPDATE_GOLDEN"):
            with open(os.path.join(FIXTURES, "memory.md"), "w") as f:
                f.write(got)
        else:
            assert got == golden, "memory page differs from ci/fixtures/hub/memory.md (HUB_UPDATE_GOLDEN=1 rewrites it)"

    # Hostile text in a recipe and its facts: escaped everywhere it lands.
    with tempfile.TemporaryDirectory() as tmp:
        r, f_ = os.path.join(tmp, "recipes", "evil"), os.path.join(tmp, "facts", "evil")
        shutil.copytree(os.path.join(recipes, "memory"), r)
        shutil.copytree(os.path.join(facts, "memory"), f_)
        evil = " ".join(HOSTILE) + "x" * 2_000_000
        for p in os.listdir(f_):
            if p.startswith("linux-"):
                j = read_json(os.path.join(f_, p))
                j["name"] = "evil"
                j["description"] = evil
                j["label"] = [{"text": s, "notable": True} for s in HOSTILE]
                j.setdefault("signature", {})["build"] = {k: HOSTILE[i % len(HOSTILE)] for i, k in enumerate(BUILD_FIELDS)} | {
                    "run": "https://github.com/x/y/actions/runs/1/<script>", "workflow": "https://evil.example/w"}
                j["reports"][0:0] = [{"label": HOSTILE[0], "tool": HOSTILE[1], "started": HOSTILE[2],
                                      "summary": {"results": 1, "levels": {HOSTILE[3]: 1}}, "signer": SIGNER}] if j["reports"] else []
                with open(os.path.join(f_, p), "w") as w:
                    json.dump(j, w)
        canfile = open(os.path.join(r, "Canfile")).read().replace('name = "memory"', 'name = "evil"')
        with open(os.path.join(r, "Canfile"), "w") as w:
            w.write(canfile)
        cat2, pages2, _ = catalog(os.path.join(tmp, "recipes"), os.path.join(tmp, "facts"), "7ea945c", "2026-12-16T12:00:00Z", released=NONE)
        assert len(cat2["cans"][0]["description"]) == LIMITS["description"]
        out = os.path.join(tmp, "out")
        os.makedirs(os.path.join(tmp, "src"))
        write_site(cat2, pages2, os.path.join(tmp, "src"), out)
        for rel in ("index.md", "evil/index.md", "evil/supply-chain/index.md", "category/mcp-server/index.md"):
            meta, body = open(os.path.join(out, rel)).read().split("\n---\n", 1)
            # Front matter: JSON strings in YAML, without the characters that make markup.
            assert not re.search(r"[<>&\x00-\x1f]", meta.replace("\n", " ")), (rel, meta)
            # The badges fold-out is ours, built only from the checked name and version: it has
            # img tags of its own, and none of the hostile text.
            box = re.search(r'<details class="hub-badges-box".*?</details>', body, re.S)
            if box:
                assert "evil.example" not in box.group(0) and "onerror" not in box.group(0)
            text = body.replace(box.group(0), "") if box else body
            # Hostile text may stay readable, but never as markup: no tags, comments, links
            # or attribute lists of its own, no escape sequences.
            for bad in ("<script", "<img", "<!--", "](javascript", "](https://evil", "{:",
                        'href="javascript', "\x1b", "\x07"):
                assert bad not in text, (rel, bad)
        # llms.txt is plain text: cleaned of escapes, capped.
        text = open(os.path.join(out, "llms.txt")).read()
        assert "\x1b" not in text and len(text) < 10_000, len(text)
        for name, edit, want in [
            ("label", lambda c: c.replace('fs.ensure_dirs = ["~/.local/share/mcp-memory"]', 'fs.ensure_dirs = ["~/other"]'), "label differs"),
            ("network", lambda c: c.replace("network = false", "network = true"), "network: Canfile any"),
            ("category", lambda c: c.replace('category = "mcp-server"', 'category = "nope"'), "category"),
            ("version", lambda c: c.replace('version = "2.2.3"', 'version = "9"'), "the Canfile evil 9"),
            ("fence", lambda c: c.replace('version = "2.2.3"', 'version = "1\\n```\\n<b>"'), "isn't 1-64"),
        ]:
            with open(os.path.join(r, "Canfile"), "w") as w:
                w.write(edit(canfile))
            try:
                catalog(os.path.join(tmp, "recipes"), os.path.join(tmp, "facts"), "7ea945c", "x", released=NONE)
            except Refused as e:
                assert want in str(e), (name, str(e))
            else:
                raise AssertionError(f"{name}: not refused")
        with open(os.path.join(r, "Canfile"), "w") as w:
            w.write(canfile)
        # A can not signed by the build workflow is refused.
        p = os.path.join(f_, "linux-amd64.json")
        j = read_json(p)
        j["signature"]["signer"] = "https://github.com/someone/else/.github/workflows/x.yml@refs/heads/main"
        with open(p, "w") as w:
            json.dump(j, w)
        try:
            catalog(os.path.join(tmp, "recipes"), os.path.join(tmp, "facts"), "7ea945c", "x", released=NONE)
        except Refused as e:
            assert "not signed by" in str(e), str(e)
        else:
            raise AssertionError("an unsigned can was accepted")
    try:
        catalog(recipes, facts, "7ea945c", "x", released=NONE)
    except Refused as e:
        assert "unpublished: no facts" in str(e), str(e)
    else:
        raise AssertionError("a recipe without facts was accepted")
    # Search engines: titles and descriptions within their limits; JSON-LD that parses back
    # to the facts, hostile text included, with no raw markup characters on the page.
    for e in cat["cans"]:
        assert len(seo_title(e)) <= TITLE_MAX and len(seo_description(e)) <= 160, e["name"]
    mem = next(e for e in cat["cans"] if e["name"] == "memory")
    assert seo_title(mem) == "memory: @modelcontextprotocol/server-memory, sandboxed MCP server", seo_title(mem)
    evil = dict(mem, description="</script><!--<script>alert(1)</script>&amp;")
    head = front("t", "d", jsonld=can_jsonld(evil))
    raw = json.loads(re.search(r"^jsonld: (.*)$", head, re.M).group(1))
    assert not re.search(r"[<>&]", raw), raw
    ld = json.loads(raw)
    assert ld["@graph"][0]["description"] == evil["description"] and ld["@graph"][0]["@type"] == "SoftwareApplication"
    assert [i["name"] for i in ld["@graph"][1]["itemListElement"]] == ["Can Hub", "MCP servers", "memory"]
    assert "jsonld" not in front("t", "d")

    # The sitemap: every page gets its date; a page without one is refused.
    with tempfile.TemporaryDirectory() as tmp:
        site = os.path.join(tmp, "site")
        os.makedirs(site)
        with open(os.path.join(site, "sitemap.xml"), "w") as f:
            f.write('<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                    f"<url><loc>{SITE}</loc></url><url><loc>{SITE}memory/</loc></url></urlset>")
        dates = os.path.join(tmp, "lastmod.json")
        with open(dates, "w") as f:
            json.dump({"": "2026-12-16T00:00:00Z", "memory/": "2026-12-15T10:00:00Z"}, f)
        sitemap(site, dates)
        text = open(os.path.join(site, "sitemap.xml")).read()
        assert text.count("<lastmod>") == 2 and "<lastmod>2026-12-15T10:00:00Z</lastmod>" in text, text
        sitemap(site, dates)  # again: still one date per page
        assert open(os.path.join(site, "sitemap.xml")).read().count("<lastmod>") == 2
        with open(dates, "w") as f:
            json.dump({"": "2026-12-16T00:00:00Z"}, f)
        try:
            sitemap(site, dates)
            raise AssertionError("a page without a date")
        except Refused as e:
            assert "memory/" in str(e)
    changed = last_changes(cat, os.path.join(HERE, "..", "hub", "src"))
    # memory: its newest report (2026-12-16 09:41) is newer than its release (2026-12-15).
    assert changed["memory/"] == changed["memory/tags/"] == "2026-12-16T09:41:00Z", changed
    assert changed[""] == changed["category/mcp-server/"] == "2026-12-16T09:41:00Z", changed
    assert changed["about/"].endswith("Z"), changed
    assert utc("2026-11-20T08:30:00+02:00") == "2026-11-20T06:30:00Z"

    # Badges: valid SVG, accessible, text sized to its box; hostile text escaped; the network
    # badge right for each kind of network; shields.io's format.
    import xml.etree.ElementTree as ET

    svgns = "{http://www.w3.org/2000/svg}"
    for svg, text in [(badge_svg("cantainer", "sandboxed 2.2.3", BADGE_GREEN), "cantainer: sandboxed 2.2.3"),
                      (badge_svg('<script>&"x', "a'b", BADGE_BLUE), '<script>&"x: a\'b'), (hub_badge(), "Cantainer Hub: available")]:
        root = ET.fromstring(svg)
        assert root.get("role") == "img" and root.get("aria-label") == text, (root.attrib, text)
        texts = root.findall(f".//{svgns}text")
        assert len(texts) == 2 and all(t.get("textLength") for t in texts)
        rects = root.findall(f".//{svgns}g/{svgns}rect")
        assert int(rects[0].get("width")) + int(rects[1].get("width")) == int(root.get("width"))
        assert "<script>" not in svg
    assert text_width("sandboxed 2.2.10") > text_width("sandboxed 2.2.3") > text_width("x")
    nets = {e["name"]: ET.fromstring(network_badge(e)).get("aria-label") for e in cat["cans"]}
    assert "network: none" in nets.values() and "network: named hosts" in nets.values(), nets
    assert ET.fromstring(network_badge(dict(mem, rights={"network": "any"}))).get("aria-label") == "network: any host"
    assert shields_json(mem) == {"schemaVersion": 1, "label": "cantainer", "message": "sandboxed 2.2.3", "color": "a3e635"}
    snippet = "\n".join(badge_snippets(mem))
    urls = set(re.findall(r"https://[^\s\")\]<>]+", snippet))
    assert urls <= {f"{SITE}memory/", f"{SITE}memory/badge.svg", f"{SITE}memory/badge-network.svg", DOCS, REPO,
                    "https://img.shields.io/endpoint?url=" + urllib.parse.quote(f"{SITE}memory/shields.json", safe="")}, urls
    up = upstream_section(mem)
    assert "claude mcp add --transport stdio memory -- canx memory" in up and "isn't published by this project" in up
    assert "````" not in up and "canx model" in upstream_section(next(e for e in cat["cans"] if e["name"] == "model"))

    community_self_test()
    print("hub.py: self-test passed")


def community_self_test():
    """14.6b: the sources file's rules, a community can only from facts its own signer signed,
    hostile catalog text made harmless, and the search data's shape."""
    import tempfile
    fx = os.path.join(FIXTURES, "facts")
    srcs = community_sources(os.path.join(FIXTURES, "community.toml"))
    assert [x["name"] for x in srcs] == ["acme"] and srcs[0]["issuer"] == ISSUER, srcs
    cans = community_cans(srcs, fx)
    assert [(c["source"], c["name"]) for c in cans] == [("acme", "notes")], cans  # impostor: another signer
    c = cans[0]
    assert c["signer"]["identity"] == srcs[0]["identity"] and c["namespace"] == "ghcr.io/acme"
    assert c["keywords"] == ["notes", "markdown"] and "homepage" not in c, c  # "Bad Word", javascript: dropped
    assert c["rights"] == {"write": ["$CWD/notes"], "env": ["LC_*"]}, c["rights"]
    page = community_page(c, "2026-12-24T00:00:00Z")
    for bad in ("<img", "<script", "javascript:"):
        assert bad not in page.split("---", 2)[2], bad
    assert "cant source add acme https://acme.example/index.json" in page and 'match    = "ghcr.io/acme/*"' in page
    assert "canx acme/notes:0.3.1" in page and "Signed by cantainer/cans" not in page
    lst = community_index(srcs, cans, "2026-12-24T00:00:00Z")
    assert 'data-can="acme/notes"' in lst and "hub-community" in lst and "Acme &#60;script&#62;" in lst, lst
    j = community_json(cans)
    assert j["community_version"] == 1 and j["cans"][0]["name"] == "acme/notes" and "signer" not in j["cans"][0], j
    home = hub_page({"cans": [], "publisher": {}, "generated": "x"}, None, (), cans)
    assert 'data-can="acme/notes"' in home and 'href="community/acme/notes/"' in home
    with tempfile.TemporaryDirectory() as tmp:
        conf = os.path.join(tmp, "c.toml")
        good = ('[[source]]\nname = "acme"\ncatalog = "https://a.example/i.json"\nnamespace = "ghcr.io/acme"\n'
                'identity = "https://github.com/acme/c/.github/workflows/p.yml@refs/heads/main"\n')
        for text in (good.replace('"acme"', '"cantainer"'), good.replace("ghcr.io/acme", "ghcr.io/cantainer/acme"),
                     good.replace('catalog = "https', 'catalog = "http'), good + 'x = "1"\n',
                     good.replace("ghcr.io/acme", "ghcr.io/ac me"), good.replace("acme", "zz") + good):
            with open(conf, "w") as f:
                f.write(text)
            try:
                community_sources(conf)
            except Refused:
                pass
            else:
                raise AssertionError(text)
        # Facts of another index than the catalog's, or no facts: left out, never a failure.
        d = os.path.join(tmp, "community", "acme", "notes")
        os.makedirs(d)
        j = read_json(os.path.join(fx, "community", "acme", "notes", "linux-amd64.json"))
        j["pin"]["index"] = "sha256:" + "9" * 64
        with open(os.path.join(d, "linux-amd64.json"), "w") as f:
            json.dump(j, f)
        shutil.copy(os.path.join(fx, "community", "acme", "index.json"), os.path.join(tmp, "community", "acme"))
        assert community_cans(srcs, tmp) == [] and community_cans(srcs, os.path.join(tmp, "none")) == []


def main():
    args = sys.argv[1:]
    if args == ["--self-test"]:
        self_test()
    elif args[:1] == ["generate"]:
        try:
            generate(args[1:])
        except Refused as e:
            sys.exit(f"hub: {e}")
    elif args[:1] == ["client-spec"]:
        opts = parse(args[1:-1], ["--recipes"], [], [])
        name = args[-1]
        if not NAME.fullmatch(name):
            sys.exit(f"hub: {name!r} isn't a can name")
        with open(os.path.join(opts["--recipes"], name, "Canfile"), "rb") as f:
            cf = tomllib.load(f)
        env = [v for v in (cf.get("env") or {}).get("pass", []) if isinstance(v, str) and ENV_VAR.fullmatch(v)]
        operand = (cf.get("args") or {}).get("operands")
        spec = client_spec(name, str(cf.get("version", "")), env, operand)
        test = cf.get("test") or {}
        spec["mcp"] = bool(test.get("mcp"))
        spec["test_args"] = [a for a in test.get("args", []) if isinstance(a, str)]
        print(json.dumps(spec))
    elif args[:1] == ["readme"]:
        opts = parse(args[1:-1], ["--recipes"], [], ["--check"])
        try:
            readme(opts["--recipes"], args[-1], "--check" in opts)
        except Refused as e:
            sys.exit(f"hub: {e}")
    elif args[:1] == ["sitemap"] and len(args) == 3:
        try:
            sitemap(args[1], args[2])
        except Refused as e:
            sys.exit(f"hub: {e}")
    else:
        sys.exit(__doc__.split("\n\n")[1])


if __name__ == "__main__":
    main()
