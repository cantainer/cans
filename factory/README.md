# The Can Factory

The factory finds MCP servers to package as cans, plans them with `cant import`, and records
the outcome here. It is run by [`factory.yml`](../.github/workflows/factory.yml); how it works is
cantainer/cantainer's design/CAN-FACTORY-OPS.md.

| File | |
|---|---|
| `queue.json` | The queue: one item per package (`npm://…`, `pypi://…`, `github://…`), its sources, priority, state and last plan. Written by `cant factory`; changed only by the factory's pull request (branch `factory/queue`). Don't edit it by hand. |
| `backlog.json` | The 150-server backlog, a copy of cantainer/cantainer's `design/research/Can-Hub-MCP-Backlog-150.json` (2026-12-24). A list of candidates: nothing in it is tested or license-cleared. |
| `overrides.toml` | Reviewed overrides: what a package can't say about itself (rights, a license read by a person, how an MCP server starts). Changed only in reviewed pull requests, each naming the one that reviewed it. |
| `check.py` | The workflow-injection test: no `${{ }}` in a `run:` script of the factory's workflows. |
| `precheck.py` | The checks before a draft becomes a pull request: it builds, its licenses are reviewed, it starts; an update's advisories section. |
| `quarantine.toml` | Quarantined versions, a maintainer's decision by pull request ([CONTRIBUTING.md](../CONTRIBUTING.md#quarantining-a-can)). |
| `metrics.json` | A row a day: counts by state, level and ecosystem, blockers, review waits, update lead times, advisories, quarantine. Written by `cant factory metrics`, with the queue. |

**What comes into the queue:** what the backlog lists or a recipe here packages, and from the
MCP Registry only servers whose namespace is their publisher's own (`io.github.OWNER/…` with
the repository under github.com/OWNER), at most 500 new on each full read (Sundays). The rest
are counted in the report as held.

**Recipe pull requests:** each run drafts the next new packages that plan ready as recipes
(`cant factory draft`: written, locked, no install scripts run) and opens a pull request for
each (branch `factory/recipe/NAME`), at most five open at once. Their checks are `build.yml`'s,
read back into the queue as a level (`built`, `startup_tested`, `qualified`). The factory never
signs or publishes: a person reviews and merges (CONTRIBUTING.md, "Reviewing a factory PR"). A
script never widens a can's rights; a person does, in an override or a Canfile, in review.
Updates of existing recipes come later (cantainer/cantainer Phase 15.9).
