# Contributing a can

A can here is one recipe, `recipes/NAME/Canfile`, in a pull request. CI builds it, tests it,
scans it and shows what it may do; once a maintainer merges it, it's built again on `main`,
signed, published to `ghcr.io/cantainer/NAME` and listed on
[Can Hub](https://cantainer.github.io/cans/). You can also
[ask for a can](https://github.com/cantainer/cans/issues/new?template=request-a-can.yml)
without writing one.

Publishing cans of your own, in your own registry and catalog, is a different path:
[Publishing cans](https://cantainer.github.io/cantainer/latest/guides/publishing-cans/). Such a
catalog can be listed in Can Hub's [Community](https://cantainer.github.io/cans/community/)
section: see [Listing your catalog](#listing-your-catalog).

## What makes a good can

A recipe is accepted when:

- **The upstream is real and maintained**: a published npm or PyPI package, or a release with
  checksums, from the project itself. The can's `version` is upstream's.
- **Its license is clear.** Every package the lock pins has a license `ci/licenses.py` knows,
  or a reviewed exception; a `binary` recipe names its `spdx` and `source_url`. Copyleft parts
  carry their sources (`cant push` refuses them otherwise).
- **The label is the narrowest that works**: only the files, hosts and variables the program
  needs, each with a comment saying why. No `network = true` where an allow list will do.
- **It proves it starts**: a `[test]`, and for an MCP server `[[test.call]]`s of tools that
  work without an account, so CI (and `cant lint`) see real work.
- **Its name is upstream's**, or close to it; not a word `canx` reserves for its commands
  (`help`, `info`, `list`, `run`, `search`, `source`, `update`, `x`) and not one letter from
  another can's name.
- **`[about]`** gives Can Hub a category, keywords and the upstream homepage.

## Step by step

1. [Install Cantainer](https://cantainer.github.io/cantainer/latest/getting-started/install/)
   (Linux, or a Mac with Apple silicon).
2. Copy the closest recipe and change it. One of each kind:
   - an npm package: [server-memory](recipes/server-memory/Canfile);
   - a PyPI package: [mcp-server-fetch](recipes/mcp-server-fetch/Canfile);
   - a release archive of a Go program: [github-mcp-server](recipes/github-mcp-server/Canfile);
   - a release with libraries and a large file beside it: [qwen3-0.6b](recipes/qwen3-0.6b/Canfile).

   The fields are in the [Canfile reference](https://cantainer.github.io/cantainer/latest/reference/canfile/);
   the README's [Adding a can](README.md) says what each part is for.
3. `cant build --lock recipes/NAME/Canfile`, then `cant build recipes/NAME/Canfile -o NAME.can`
   and `cant run ./NAME.can …` to check it works. `cant lint ./NAME.can …` lists what the
   sandbox refused and what the label grants that the run never used.
4. Update the README's table: `python3 -I ci/hub.py readme --recipes recipes README.md`. A pull
   request that changes only `recipes/NAME/` and that table builds only the recipes it touches.
5. Commit the Canfile with its lock (and the table), and open the pull request. The template
   asks the questions a reviewer will.

## What CI checks on your pull request

Pull requests run with read-only permissions and no secrets: nothing is pushed or signed until
the recipe is merged. For each recipe the change touches, on Linux x86-64 and arm64 (and on
macOS for a recipe with `[build.darwin]`):

| Check | Fails when |
|---|---|
| Build from the lock | the lock is stale or a pinned file changed |
| Licenses (`ci/licenses.py`) | a package has no known license and no exception (in `recipes/NAME/license-exceptions.toml`: `package`, `license`, `reason`, `reviewed`) |
| Name (`ci/recipes.py --check-names`) | a new recipe takes a reserved word or a lookalike name |
| README table | it isn't what the recipes say |
| `[test]`, and under `cant lint` | the test fails (lint's findings are report-only) |
| Scans (gitleaks, osv, GuardDog; `ci/gate.py`) | a blocking finding isn't in `recipes/NAME/accepted.toml` |
| Through `canx`, from a registry | the can doesn't run as users will run it |
| **Rights** (`ci/rights.py`) | the can may do something the published one may not, and `recipes/NAME/accepted-rights.toml` doesn't say why |

Each job's summary shows the details: the label, the scan findings and, under **Rights**, a
table of what changed against `ghcr.io/cantainer/NAME:latest` (for a new recipe, every right
it asks for).

### When a can needs a new right

A right added on purpose is fine; it has to be visible. Name it, with the reason, in
`recipes/NAME/accepted-rights.toml`:

```toml
[[accepted]]
right = "network.hosts"
value = "api.example.com:443"
reason = "The server's own API; every tool calls it."
```

`right` is one of `read`, `write`, `exec`, `cants`, `env`, `unix_sockets`, `chmod_by_path`,
`network` (`value = "any"`), `network.hosts` and `network.from_env`; `value` is the path,
host, variable or program, as the summary's table shows it. Once the can is published with
that right, the entry matches nothing and the check calls it stale: remove it then.

A scanner finding that doesn't apply goes in `recipes/NAME/accepted.toml` the same way (see
[ci/gate.py](ci/gate.py)).

## Listing your catalog

Can Hub's [Community](https://cantainer.github.io/cans/community/) section lists other
publishers' signed catalogs, apart from Cantainer's own cans: your cans keep your name
(`SOURCE/NAME`), your signer and your registry, and a "community" badge, never Cantainer's.

1. Publish a signed catalog: build, push and sign your cans in CI, then `cant catalog build`,
   attest it and serve it ([Publishing cans](https://cantainer.github.io/cantainer/latest/guides/publishing-cans/);
   [arieradle/cans-template](https://github.com/arieradle/cans-template) does all of it in one
   workflow).
2. Check it as Can Hub will: `cant catalog check URL --identity IDENTITY --pull`.
3. Open a pull request adding one `[[source]]` table to [hub/community.toml](hub/community.toml)
   (its header lists the fields and rules), sorted by name.

The `community` check adds your catalog as a user's `cant source add` would and runs
`cant catalog check --pull`: the catalog's signature by your identity, its cans in your
namespace only, none named like one of Cantainer's, and each can pulled with your signer and
compared with what the catalog says. The job summary shows what would be listed. A maintainer
merges; the hub's next deploy pulls each can again and builds its page. A catalog that later
stops checking out is left out of that deploy until it does.

## After the merge

`main` builds the recipe again, signs the can keyless (Sigstore, this repository's
`build.yml`), pushes it, pulls it back and runs it without a token, scans it and attests the
reports, then regenerates Can Hub. Every Tuesday [bump-base](.github/workflows/bump-base.yml)
moves the recipes to that day's Debian snapshot; a new upstream version is a pull request
changing `version` and the lock.

Work here is tracked in the [Cantainer project](https://github.com/orgs/cantainer/projects/1).
A pull request that adds a requested can names the issue it closes.

## The Can Factory

`factory.yml` proposes a pull request of `factory/queue.json` every day (the branch
`factory/queue`): what it found in the MCP Registry and the backlog, and the outcome of planning
the next five with `cant import`. Review it like any pull request: the report in its body lists
each state and each reason code with its packages. Merging records the outcomes; it builds and
publishes nothing. To grant a package what it can't say about itself (rights, a license, how an
MCP server starts), add an `[[override]]` to `factory/overrides.toml` in its own pull request,
with `reviewed_in` naming it. See [factory/README.md](factory/README.md).

### Reviewing a factory PR

For a new package that plans ready, the factory opens a recipe pull request (branch
`factory/recipe/NAME`; with updates, at most five open at once): `recipes/NAME/Canfile`, drafted
and locked by `cant factory draft`, and its README row. Before it opens one, it builds the draft,
checks its licenses and starts it (`factory/precheck.py`); a draft that fails is held in the
queue (`precheck_failed`) and gets no pull request. Its checks are the ones every recipe passes (build
on each platform, the test, scanners, the rights diff, licenses); the factory reads them back
into the queue on its next run as a level: `built`, `startup_tested` (every check green, but the
test calls no tool) or `qualified`. Nothing is published until a person merges it. Before you do:

- **Make the test show the program working.** A draft's `[test]` starts an MCP server and lists
  its tools; add at least one `[[test.call]]` that does something real, with no real
  credentials (a disposable service in CI, as `ci/db-test.py` does, or a tool that needs none).
  A pull request without one never becomes `qualified`. A call must give the same answer from
  a CI runner as from your machine: a service that challenges datacenter addresses (DuckDuckGo
  answers searches from runners with a bot check, HTTP 202) makes the test fail at random, so
  call something else.
- **Read the license** in the package, not only its metadata.
- **Check the rights.** The pull request's "The label" lists every right the can would have
  and where it comes from. The node and python presets pass `HOME`: like every right a new
  recipe asks for, it needs an entry in `recipes/NAME/accepted-rights.toml` with its reason
  (`ci/rights.py` fails without one; the factory writes none). Beyond that a draft has only
  what an override in `factory/overrides.toml` grants; what it needs (a data directory, a host,
  a variable) goes in an override (its own reviewed pull request) or in this Canfile, never more
  than the program uses. "Network: none" on a server that talks to a service means it needs one.
- **Check the name, the upstream and the words.** The name is the factory's (a scoped npm
  package's scope comes first); the `description` is the package's own: rewrite it for Can Hub
  when it says too little or too much.
- **Every check green**, then merge: `build.yml` signs and publishes it, and Can Hub lists it.

**Updates.** When a package that has a recipe publishes a newer version (by its index, never a
lower one a catalog lists), the factory opens an update pull request (branch
`factory/update/NAME`, title `NAME: OLD -> NEW`): the recipe with only its `version` and pin
moved and its lock made again; your tests, tool calls, rights and `[about]` stay. Its checks are
the recipe's own; a new right shows in the rights diff and fails until `accepted-rights.toml`
names it. Read upstream's release notes, the rights diff and new dependencies before merging.

An update's body has an **Advisories** section: the known advisories (OSV) its new lock fixes
against the recipe's. Updates of cans with an advisory an update may fix, or quarantined
ones, are drafted first.

Close a pull request that shouldn't be a can: the queue records it as `review_required` and
the factory doesn't draft that package again until its plan changes.

### Quarantining a can

The queue pull request's report lists **quarantine candidates**: a published can with a
critical or high advisory that has no fixed version, a latest version deprecated or yanked
upstream, or a recipe no source lists any more. The factory never quarantines anything. To
quarantine a version, add it to `factory/quarantine.toml` in a pull request of its own:

```toml
[[can]]
name = "RECIPE"
versions = ["1.2.3"]
reason = "CVE-2026-1234 (critical) in its HTTP parser; no fixed version upstream"
since = "2026-12-30"
advisories = ["CVE-2026-1234"] # optional
instead = "OTHER-RECIPE"       # optional: a can that does the same
```

Merged, that version leaves Can Hub's catalog and lists (`cant search` no longer shows it),
its page says why and offers no way to run it, and CI doesn't build or publish it again. A
newer version publishes as usual, and the factory drafts that update first. Copies people
already pulled keep running: quarantine isn't a revocation, and `cant` doesn't check it. To
lift it, remove the entry (or merge a version it doesn't list).
