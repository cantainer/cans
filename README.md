# cans

Cans built by [Cantainer](https://github.com/cantainer/cantainer): from its built-in cants, and
from **recipes** (`recipes/<name>/Canfile`), published at `ghcr.io/cantainer/<name>:<version>`.

A **can** is a redistributable cant: one executable, its libraries (libc and the ELF loader
included), its manifest (what the program may do) and an SBOM, as an OCI artifact. See
[design/CANS.md](https://github.com/cantainer/cantainer/blob/main/design/CANS.md) and the
[format spec](https://github.com/cantainer/cantainer/blob/main/spec/can-format.md).

```sh
canx server-memory                # = cant run ghcr.io/cantainer/server-memory:latest
```

**Browse them on [Can Hub](https://cantainer.github.io/cans/)**: search and filter by
category, network, files and platform; each can has a page with its label in plain words, the
commands to run it, every version and tag with its digests, its licenses and its signed scan
reports. Tools and agents read the same facts from the catalog,
[`index.json`](https://cantainer.github.io/cans/index.json) ([how it's made](#can-hub)).

**Status: experimental.** The recipes' cans are public: anyone can pull them, no token needed.
Their licenses and the sources of their copyleft parts are in each can's SBOM (see
[Licenses and sources](#licenses-and-sources)). Every can is signed by digest, keyless
(cosign, Sigstore), by [the build workflow](.github/workflows/build.yml) on `main`:
`https://github.com/cantainer/cans/.github/workflows/build.yml@refs/heads/main`. `cant` (0.0.24
or later) trusts exactly that signer for `ghcr.io/cantainer/*`, and `cant pull` refuses a can it
didn't sign. From 0.0.25, `cant run` and `canx` pull a can on first use (checking that
signature) and run it only once you approved what its manifest asks for: asked on the terminal,
or ahead of time with `cant approve REF`.

Every recipe's can holds three builds: Linux on amd64 and arm64, and macOS on Apple silicon
(`darwin/arm64`, macOS 14 or later; experimental, like `cant` on macOS). `cant` picks the one
for the machine it runs on. The darwin builds need `cant` 0.0.45 or later on every machine:
earlier versions refuse a can whose platforms were packed differently ("every platform must
declare the same rights"), Linux too.

| Can | Built from |
|---|---|
| `grep` | GNU grep on the workflow's Ubuntu runner; packed by hand in 2026-11, **private** and not refreshed (no recipe can build it yet) |
| `git` | git on the workflow's Ubuntu runner; packed by hand in 2026-11, **private** and not refreshed |
| [`server-memory`](https://cantainer.github.io/cans/server-memory/) | [recipes/server-memory/Canfile](recipes/server-memory/Canfile): the MCP memory server on Node 24. No network; its own data directory only. Built for every platform by [the build workflow](.github/workflows/build.yml). |
| [`server-filesystem`](https://cantainer.github.io/cans/server-filesystem/) | [recipes/server-filesystem/Canfile](recipes/server-filesystem/Canfile): the MCP filesystem server on Node 24. No network and no files of its own: only the directories named on its command line (`--read-only-dir` ones read-only). Built the same way. |
| [`server-sequential-thinking`](https://cantainer.github.io/cans/server-sequential-thinking/) | [recipes/server-sequential-thinking/Canfile](recipes/server-sequential-thinking/Canfile): the MCP sequential-thinking server on Node 24. No network, no files: it thinks in memory. |
| [`github-mcp-server`](https://cantainer.github.io/cans/github-mcp-server/) | [recipes/github-mcp-server/Canfile](recipes/github-mcp-server/Canfile): GitHub's MCP server (Go, static). The network (unrestricted: Landlock limits ports, not hosts) and your token, no files. |
| [`mcp-server-fetch`](https://cantainer.github.io/cans/mcp-server-fetch/) | [recipes/mcp-server-fetch/Canfile](recipes/mcp-server-fetch/Canfile): the MCP fetch server on CPython 3.12 (python preset). The network, no files. |
| [`context7`](https://cantainer.github.io/cans/context7/) | [recipes/context7/Canfile](recipes/context7/Canfile): Context7's MCP server (current library docs for coding agents) on Node 24. The network, no files; `CONTEXT7_API_KEY` optional. |
| [`brave-search-mcp-server`](https://cantainer.github.io/cans/brave-search-mcp-server/) | [recipes/brave-search-mcp-server/Canfile](recipes/brave-search-mcp-server/Canfile): Brave Search's MCP server on Node 24. The network and `BRAVE_API_KEY`, no files. |
| [`firecrawl-mcp`](https://cantainer.github.io/cans/firecrawl-mcp/) | [recipes/firecrawl-mcp/Canfile](recipes/firecrawl-mcp/Canfile): Firecrawl's MCP server (web scraping) on Node 24. The network and `FIRECRAWL_API_KEY`, no files. |
| [`exa-mcp-server`](https://cantainer.github.io/cans/exa-mcp-server/) | [recipes/exa-mcp-server/Canfile](recipes/exa-mcp-server/Canfile): Exa's MCP server (web search) on Node 24. The network and `EXA_API_KEY`, no files. |
| [`notion-mcp-server`](https://cantainer.github.io/cans/notion-mcp-server/) | [recipes/notion-mcp-server/Canfile](recipes/notion-mcp-server/Canfile): Notion's MCP server on Node 24. The network and `NOTION_TOKEN`, no files. |
| [`supabase-mcp-server`](https://cantainer.github.io/cans/supabase-mcp-server/) | [recipes/supabase-mcp-server/Canfile](recipes/supabase-mcp-server/Canfile): Supabase's MCP server on Node 24. The network and `SUPABASE_ACCESS_TOKEN`, no files; `--project-ref=REF` and `--read-only` work as usual. |
| [`kubernetes-mcp-server`](https://cantainer.github.io/cans/kubernetes-mcp-server/) | [recipes/kubernetes-mcp-server/Canfile](recipes/kubernetes-mcp-server/Canfile): the Kubernetes MCP server (Go, static). The network and `~/.kube/config` read-only, granted only with `cant run --grant ~/.kube/config`; no other files. Kubeconfigs that use a credential plugin (`exec:`) don't work. |
| [`qwen3-0.6b`](https://cantainer.github.io/cans/qwen3-0.6b/) | [recipes/qwen3-0.6b/Canfile](recipes/qwen3-0.6b/Canfile): Qwen3 0.6B (Q8_0, Apache-2.0) on llama.cpp's own CPU build (`llama-completion`, MIT), every CPU variant, the best picked at run time, Docker included. No network, no environment; files only when named after `-f` (a prompt) or `-m` (another model). `canx qwen3-0.6b -p "The capital of France is" -n 16`. Checked against the same llama.cpp build natively ([test.py](recipes/qwen3-0.6b/test.py)). |
| [`mcp-grafana`](https://cantainer.github.io/cans/mcp-grafana/) | [recipes/mcp-grafana/Canfile](recipes/mcp-grafana/Canfile): Grafana's MCP server (Go, static). The network and your Grafana token (`GRAFANA_*`), no files. |
| [`terraform-mcp-server`](https://cantainer.github.io/cans/terraform-mcp-server/) | [recipes/terraform-mcp-server/Canfile](recipes/terraform-mcp-server/Canfile): HashiCorp's Terraform MCP server (Go, static). The network and `TFE_TOKEN`, no files. |
| [`mcp-remote`](https://cantainer.github.io/cans/mcp-remote/) | [recipes/mcp-remote/Canfile](recipes/mcp-remote/Canfile): a stdio bridge to a hosted MCP server, on Node 24. The network and its own token cache (`~/.local/state/mcp-remote`), none of your files. |
| [`mcp-server-time`](https://cantainer.github.io/cans/mcp-server-time/) | [recipes/mcp-server-time/Canfile](recipes/mcp-server-time/Canfile): the MCP time server on CPython 3.12. No network, no files; time-zone data comes in the can. |
| [`gitleaks`](https://cantainer.github.io/cans/gitleaks/) | [recipes/gitleaks/Canfile](recipes/gitleaks/Canfile): gitleaks (Go, static, MIT): finds secrets (keys, tokens, passwords) in files and git history. No network; only the files named on its command line. A scanner for `cant scan` ([Scanners](#scanners)). |
| [`guarddog`](https://cantainer.github.io/cans/guarddog/) | [recipes/guarddog/Canfile](recipes/guarddog/Canfile): Datadog's GuardDog (Apache-2.0) on CPython 3.12: finds malicious code in npm, PyPI and Go packages. No network (its typosquatting lists stay empty); only the directory named on its command line and its own cache. A scanner for `cant scan`. |

## Recipes

A **Canfile** is a can's recipe: where its program comes from, pinned by hash, and what it may
do. It is one TOML file; the part below the `# --- generated by` line is the lock, written by
`cant build --lock`. The format is
[the Canfile reference](https://cantainer.github.io/cantainer/latest/reference/canfile/)
(experimental, `canfile_version = 0`). It needs `cant` 0.0.45 or later (`[build.darwin]` and
`[about]`). Linux builds are made on Linux: locks pin the system libraries from a Debian
snapshot, so a recipe builds to the same can on any distribution. The darwin build is made from
upstream's macOS files, on Linux or (`cant` 0.0.49) on a Mac, to the same digest either way; on
a Mac, `cant build` makes the darwin build, and `cant build --lock` locks every platform.

```sh
cant build --explain recipes/server-memory/Canfile   # the can, its sources, the full label
cant build --lock recipes/server-memory/Canfile      # resolve, download, pin (rewrites the lock)
cant build recipes/server-memory/Canfile             # build for this machine: server-memory.can
cant run ./server-memory.can                         # an MCP server on stdio
cant build --platform darwin/arm64 recipes/server-memory/Canfile -o server-memory-darwin.can
```

A build downloads only the pinned files, checks every hash, runs npm (for Node recipes) inside a
cant with no network, strips the binaries and packs. A Canfile committed here builds to the same
can digest every time.

**Adding a can** is one directory with one `Canfile` in a pull request:

1. Write the top part: `name`, `version` (upstream's), `description`, `[build]` (a `runtime`
   preset, `node@VERSION` or `binary`, and a source, `npm` or `url`), the label
   (`[capabilities]`, `[args]`, `[env]`: as little as the program needs), and a `[test]`
   (for an MCP server, `[[test.call]]`s of tools that work without an account, so the test,
   and `cant lint` on it, covers real work). Add `[build.darwin]` for a macOS build: empty
   for `node@` and `python@` recipes, upstream's darwin archive (`url = ...`) for `binary`
   ones. Add `[about]` for Can Hub: a `category` (`mcp-server`, `developer-tools`,
   `security`, `data`, `web`, `ai-model`, `cloud` or `productivity`), up to ten `keywords`
   and the upstream `homepage`; it's never part of the label. CI then also builds it and runs the `[test]` on a macOS runner (one job for every
   darwin recipe of a run). GitHub's macOS runners are scarce: when none picks the job up, the
   Linux-only cans are published right away, and
   [retry-macos.yml](.github/workflows/retry-macos.yml) re-runs the macOS job after a growing
   wait (up to five attempts), which publishes the cans with their macOS builds under the same
   tags.
2. `cant build --lock`, then `cant build` and `cant run` it to check it works. `cant lint` runs
   it the same way and then lists what the sandbox refused and what the label grants that the
   run never used; CI runs each `[test]` under it too and puts that in the test job's summary.
3. Commit the Canfile with its lock. A reviewer reads the label at the top; a lock change below
   the marker means only the pinned inputs changed.

A `binary` recipe also names the program's license and source: `spdx = "MPL-2.0"` and
`source_url = "https://github.com/OWNER/REPO/archive/refs/tags/v{version}.tar.gz"`.

## Updates and known vulnerabilities

A can's system libraries (`libc6`, `libstdc++6`, …) come from the Debian snapshot its recipe's
`base` names, and stay at that day's versions until it moves. Every Tuesday
[bump-base](.github/workflows/bump-base.yml) moves the recipes to that day's snapshot
([ci/bump-base.py](ci/bump-base.py): only the Debian part of each lock changes, and only where a
package has a newer version) and opens a pull request listing the versions and the known
advisories the move fixes. Once CI is green and it's merged, the changed cans are republished.
Since `cant` 0.0.40 the lock also reads Debian's security archive (`trixie-security`), so
security fixes arrive with the next bump, not at the next point release.

Every build also checks each can's packages against [OSV](https://osv.dev)
([ci/osv.py](ci/osv.py)): Debian packages by source package, npm, PyPI and Go packages by
name and version. The findings are in each test job's summary, and the same lookup runs as
the scanner `osv` below, whose high and critical findings stop a pull request. Advisories in
npm, PyPI or Go packages are fixed by a newer version of the recipe's program.

## Scanners

[`cant scan`](https://cantainer.github.io/cantainer/latest/guides/scan-a-can/) (`cant` 0.0.41)
runs a scanner on a can's exact files, sandboxed like any cant, and keeps its SARIF report with
the can. [scanners/](scanners/) has definitions for the scanner cans above; copy them into
`~/.config/cantainer/scanners/`:

| Definition | What it looks for |
|---|---|
| [gitleaks.toml](scanners/gitleaks.toml) | secrets shipped by mistake, in every file of the can |
| [guarddog.toml](scanners/guarddog.toml) (with [guarddog-to-sarif.jq](scanners/guarddog-to-sarif.jq)) | malicious code in the can's npm packages; GuardDog writes JSON, which the built-in `jq` cant turns into SARIF. Linux only: on macOS GuardDog starts a sandbox of its own, which a cant may not (macOS reports carry gitleaks and osv) |
| [guarddog-pypi.toml](scanners/guarddog-pypi.toml) | the same for PyPI packages |
| [osv.toml](scanners/osv.toml) | known vulnerabilities from OSV, through [ci/osv.py](ci/osv.py) as the cant `cans-osv` (the runner's python3, the SBOM, and only api.osv.dev); CI-only, set up by [ci/scan-setup.sh](ci/scan-setup.sh) |

```sh
cant scan server-memory gitleaks
```

[ci/scanners.toml](ci/scanners.toml) says which scanners CI runs on each can: gitleaks and osv
on every can, GuardDog on node and python cans. On every pull request the test job runs them
on the can as built, and [ci/gate.py](ci/gate.py) stops the PR on a finding that blocks
(gitleaks: any; others: SARIF level error, or a security-severity of 7.0 or more) unless the
recipe's `accepted.toml` names it with a reason:

```toml
# recipes/NAME/accepted.toml
[[accepted]]
scanner = "osv"
rule = "GHSA-xxxx-xxxx-xxxx"
match = "some-package"   # optional: text in the finding's message or location
reason = "Why it's acceptable, and until when."
```

GuardDog's other findings (heuristics that also fire on ordinary code) are in the summary and
the signed report, for a person to read. A scan that can't finish fails the job.

After a push to main, the build workflow scans every published can again, on each platform
(macOS on a macOS runner), attests each report with cosign, keyless, as this workflow (`cant` 0.0.42,
cantainer spec/can-format.md §7.1), and uploads them to code scanning (the Security tab).
`cant pull` keeps reports signed by the can's own signer, so after a pull
`cant inspect ghcr.io/cantainer/NAME` shows them:

```
reports:  gitleaks: no results (gitleaks 8.30.1, …; signed by https://github.com/cantainer/cans/.github/workflows/build.yml@refs/heads/main)
```

## Can Hub

[Can Hub](https://cantainer.github.io/cans/) is this repository's GitHub Pages site, built by
[hub.yml](.github/workflows/hub.yml) from the published cans, never from what a recipe claims:

1. **Collect**, on Linux amd64, Linux arm64 and macOS: [ci/hub_collect.py](ci/hub_collect.py)
   pulls each recipe's published version as anyone would (no token; `cant pull` checks the
   signature) and keeps `cant inspect --json` of it, plus every version's platforms, digests
   and download sizes from the registry.
2. **Build**: [ci/hub.py](ci/hub.py) writes `index.json` (the
   [catalog format](https://cantainer.github.io/cantainer/latest/reference/catalog-format/)) and
   the pages from those facts; a recipe gives only words (`[about]`, its test's tool names). A
   can whose published label differs from its recipe's, or that this repository's build
   workflow didn't sign, stops the deploy. Zensical builds the site;
   [ci/hub_csp.py](ci/hub_csp.py) adds its Content-Security-Policy and
   [ci/hub_check.py](ci/hub_check.py) checks links, descriptions and escaping.
3. **Sign and deploy**: `index.json` is signed with cosign, keyless, by `hub.yml` on main
   (`index.json.sigstore.json` beside it), and the site goes to Pages.

It runs after the build workflow publishes cans, when the hub changes on main, every Monday and
by hand; pull requests build it from [fixtures](ci/fixtures/hub/) and never deploy. When no
macOS runner is free nothing is deployed and the site stays as it was. A valid signature on
`index.json` says who generated it, not that it's true: `cant pull` checks each can itself.

## Contributing and tracking

Work on these recipes and their CI is managed with Cantainer's, in the GitHub project
[Cantainer](https://github.com/orgs/cantainer/projects/1): every piece of work is an issue here
or in [cantainer/cantainer](https://github.com/cantainer/cantainer) (phases there carry the
`phase` label). Open an issue for a can you'd like, or a pull request with its Canfile that
names the issue it closes.

## Licenses and sources

The programs inside each can keep their own licenses. Each can's SBOM lists every package with
its license (`cant inspect` names the copyleft ones) and points to the sources: Debian source
packages on snapshot.debian.org, copyleft Go modules on proxy.golang.org, what CPython was
built from, and binary programs' own sources, each pinned by SHA-256 in the recipe's lock.
`cant pull --sources REF` downloads them and checks every hash. Sources are pointed to, not
copied into the cans; ask in an issue if you need a copy from us.

Two checks keep this true:

- **Licenses** ([ci/licenses.py](ci/licenses.py), in [the build workflow](.github/workflows/build.yml)):
  every package a lock pins must name a reviewed license, or have an exception with its reason
  in [ci/license-exceptions.toml](ci/license-exceptions.toml). `cant push` refuses a can with a
  copyleft package and no source pointer.
- **Sources** ([ci/sources.py](ci/sources.py), [weekly](.github/workflows/sources.yml)):
  every source a lock points to must still answer.

Licensed under either of Apache-2.0 or MIT at your option (the recipes and CI here).
