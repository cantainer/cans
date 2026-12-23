---
title: About Can Hub
description: >-
  How Can Hub works: cans built from public recipes, signed by their build, checked again by
  cant pull, and approved by you before they run.
---

# About Can Hub

Can Hub lists the cans built from the recipes in
[cantainer/cans](https://github.com/cantainer/cans). A **can** is one program packed with its
libraries and a **label**: the files, network and programs it may use. [Cantainer](https://cantainer.github.io/cantainer/latest/)
enforces the label (on Linux with the kernel's Landlock and seccomp, on a Mac with macOS's own
sandbox, Seatbelt), and asks you to approve it before a can runs.

## How trust works

This site helps you find cans. It isn't what makes them safe to run:

- **Signed by their build.** Every can is built from its recipe by this repository's build
  workflow on `main`, and signed there, keyless (Sigstore). `cant` trusts exactly that signer
  for `ghcr.io/cantainer/*`; `cant pull` refuses a can it didn't sign.
- **Checked again on your machine.** What a page says (the label, digests, signer, licenses,
  reports) was read from the published can when the page was generated. `cant pull` checks
  the can itself, and `cant inspect` shows what it found.
- **Approved by you.** `cant approve NAME` (or the first run, on a terminal) shows the label
  and records your approval. An update that asks for more asks again.
- **Short names stay put.** `canx NAME` always means `ghcr.io/cantainer/NAME`, whatever any
  catalog says.

## The catalog

The same facts are in [`index.json`](index.json), in the
[catalog format](https://cantainer.github.io/cantainer/latest/reference/catalog-format/).
Tools and agents can read it; it's regenerated whenever a can is published.

New releases are in an Atom feed, [`feed.xml`](feed.xml), for feed readers.

It's signed by the workflow that generates it: an attestation, with its bundle beside it at
`index.json.sigstore.json`. `cant search` checks it; with cosign:

```sh
cosign verify-blob-attestation --bundle index.json.sigstore.json \
  --type https://cantainer.github.io/cantainer/spec/catalog/v1 \
  --certificate-identity https://github.com/cantainer/cans/.github/workflows/hub.yml@refs/heads/main \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com index.json
```

A valid signature says who generated the file, not that what it says is true: `cant pull`
checks each can itself.

## Download counts

A can's count is how often its package was downloaded, as GitHub's package page shows it,
read once a day ([`ci/hub_downloads.py`](https://github.com/cantainer/cans/blob/main/ci/hub_downloads.py))
and kept in [`hub/downloads.json`](https://github.com/cantainer/cans/blob/main/hub/downloads.json).
The site shows the count from its last update, with the day it was read.

The counts include this repository's own CI, which pulls every can to test and scan it, so
they are a hint of use, not a measure. A count says nothing about whether a can is safe:
the label, its signature and your approval do. They're GitHub's figures, not part of the
catalog.

## Adding a can

Open a pull request in [cantainer/cans](https://github.com/cantainer/cans) with a
`recipes/NAME/Canfile` ([the Canfile reference](https://cantainer.github.io/cantainer/latest/reference/canfile/)).
CI builds it, tests it and shows its label; once merged, it's built, signed, published and
listed here.

## Badges

Show that your project runs as a can: each can's page has badges for its README (the version,
and whether it has network), under **Add a badge to your README**. For a project that links to
the hub in general:

![Cantainer Hub: available](badge.svg)

```markdown
[![Cantainer Hub](https://cantainer.github.io/cans/badge.svg)](https://cantainer.github.io/cans/)
```

Badges are made here, from the same facts as the pages, and say nothing else: they aren't a
review of the program.
