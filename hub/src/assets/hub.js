// Can Hub's search and filters (cantainer design/CAN-HUB-SITE.md). The page already lists
// every can, rendered by ci/hub.py; this script only shows and hides those entries. It reads
// index.json from this site for the fields it filters on, never writes catalog text into the
// page, and keeps the filters in the URL (?q=memory&network=none).
"use strict";

(function () {
  const form = document.querySelector("form.hub-search");
  if (!form) {
    return; // not the hub page
  }
  const items = Array.from(document.querySelectorAll("li.hub-can[data-can]"));
  const groups = Array.from(document.querySelectorAll("section.hub-group"));
  const empty = document.querySelector(".hub-empty");
  const fields = ["q", "category", "network", "writes", "platform"];

  function networkOf(rights) {
    const n = rights && rights.network;
    if (n === undefined || n === null) {
      return "none";
    }
    return n === "any" ? "any" : "hosts";
  }

  function facts(entry) {
    const words = [entry.name, entry.description || ""].concat(entry.keywords || []);
    const latest = (entry.versions || [])[0] || {};
    return {
      text: words.join(" ").toLowerCase(),
      category: entry.category || "",
      network: networkOf(entry.rights),
      writes: entry.rights && entry.rights.write && entry.rights.write.length ? "yes" : "no",
      platforms: (latest.platforms || []).map(function (p) {
        return p.platform;
      }),
    };
  }

  function apply(byName) {
    const want = {};
    fields.forEach(function (f) {
      want[f] = (form.elements[f].value || "").trim().toLowerCase();
    });
    let shown = 0;
    items.forEach(function (li) {
      const f = byName.get(li.dataset.can);
      let ok = Boolean(f);
      if (ok && want.q) {
        ok = want.q.split(/\s+/).every(function (w) {
          return f.text.includes(w);
        });
      }
      if (ok && want.category) {
        ok = f.category === want.category;
      }
      if (ok && want.network) {
        ok = f.network === want.network;
      }
      if (ok && want.writes) {
        ok = f.writes === want.writes;
      }
      if (ok && want.platform) {
        ok = f.platforms.includes(want.platform);
      }
      li.hidden = !ok;
      shown += ok ? 1 : 0;
    });
    groups.forEach(function (g) {
      g.hidden = !g.querySelector("li.hub-can:not([hidden])");
    });
    if (empty) {
      empty.hidden = shown !== 0;
    }
    const params = new URLSearchParams();
    fields.forEach(function (f) {
      if (want[f]) {
        params.set(f, form.elements[f].value.trim());
      }
    });
    const query = params.toString();
    history.replaceState(null, "", query ? "?" + query : location.pathname);
  }

  fetch(new URL("index.json", document.baseURI || location.href))
    .then(function (r) {
      if (!r.ok) {
        throw new Error("index.json: HTTP " + r.status);
      }
      return r.json();
    })
    .then(function (catalog) {
      if (!catalog || catalog.catalog_version !== 1 || !Array.isArray(catalog.cans)) {
        throw new Error("index.json: not a version 1 catalog");
      }
      const byName = new Map();
      catalog.cans.forEach(function (entry) {
        byName.set(entry.name, facts(entry));
      });
      const params = new URLSearchParams(location.search);
      fields.forEach(function (f) {
        const v = params.get(f);
        if (v !== null) {
          form.elements[f].value = v;
        }
      });
      form.addEventListener("submit", function (e) {
        e.preventDefault();
      });
      form.addEventListener("input", function () {
        apply(byName);
      });
      form.hidden = false;
      apply(byName);
    })
    .catch(function (e) {
      // The full list stays; searching just isn't offered.
      console.warn("Can Hub search is unavailable:", e.message);
    });
})();
