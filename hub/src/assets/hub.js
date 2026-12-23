// Can Hub's search, filters and order (cantainer design/CAN-HUB-SITE.md). The page already
// lists every can, rendered by ci/hub.py; this script only shows, hides and reorders those
// entries. It reads index.json (and community.json, other publishers' cans named SOURCE/NAME,
// which stay after Cantainer's in every order) from this site for the fields it filters on, never writes
// catalog text into the page (only counts and fixed words), and keeps the filters in the URL
// (?q=memory&category=mcp-server&network=none).
"use strict";

(function () {
  // "Released 3 days ago" on every page with dates (lists and can pages); the verb is the
  // generator's (data-verb), a fixed word.
  const now = Date.now();
  document.querySelectorAll("time[datetime]").forEach(function (t) {
    const when = Date.parse(t.getAttribute("datetime"));
    if (Number.isNaN(when)) {
      return;
    }
    const days = Math.floor((now - when) / 86400000);
    let text;
    if (days < 1) {
      text = "today";
    } else if (days < 2) {
      text = "yesterday";
    } else if (days < 60) {
      text = days + " days ago";
    } else if (days < 730) {
      text = Math.floor(days / 30) + " months ago";
    } else {
      text = Math.floor(days / 365) + " years ago";
    }
    t.textContent = (t.dataset.verb || "Released") + " " + text;
    t.title = t.getAttribute("datetime");
  });

  const form = document.querySelector("form.hub-search");
  if (!form) {
    return; // not the search page
  }
  const list = form.querySelector("ul.hub-list");
  const items = Array.from(list.querySelectorAll("li.hub-can[data-can]"));
  const empty = form.querySelector(".hub-empty");
  const count = form.querySelector(".hub-count");
  const single = ["q", "network", "writes", "sort"];
  const multi = ["category", "platform"];

  function networkOf(rights) {
    const n = rights && rights.network;
    if (n === undefined || n === null) {
      return "none";
    }
    return n === "any" ? "any" : "hosts";
  }

  function facts(entry, community) {
    const latest = (entry.versions || [])[0] || {};
    return {
      community: Boolean(community),
      name: entry.name.toLowerCase(),
      keywords: (entry.keywords || []).join(" ").toLowerCase(),
      // What people also call it, and what it may reach: its npm or PyPI package, its upstream
      // repository, its hosts ("github", "api.notion.com").
      also: [
        entry.upstream && entry.upstream.type !== "url" ? entry.upstream.name : "",
        entry.homepage || "",
        ((entry.rights && entry.rights.network && entry.rights.network.hosts && entry.rights.network.hosts.hosts) || []).join(" "),
      ].join(" ").toLowerCase(),
      description: (entry.description || "").toLowerCase(),
      category: entry.category || "",
      network: networkOf(entry.rights),
      writes: entry.rights && entry.rights.write && entry.rights.write.length ? "yes" : "no",
      platforms: (latest.platforms || []).map(function (p) {
        return p.platform;
      }),
      released: latest.released ? Date.parse(latest.released) || 0 : 0,
    };
  }

  // How well a can matches the words: its name counts most, then keywords, then its upstream
  // names and hosts, then description.
  function score(f, words) {
    let total = 0;
    for (const w of words) {
      let s = 0;
      if (f.name === w) {
        s = 100;
      } else if (f.name.startsWith(w)) {
        s = 60;
      } else if (f.name.includes(w)) {
        s = 40;
      } else if (f.keywords.includes(w)) {
        s = 20;
      } else if (f.also.includes(w)) {
        s = 15;
      } else if (f.description.includes(w)) {
        s = 10;
      } else {
        return 0; // every word must match
      }
      total += s;
    }
    return total;
  }

  function wanted() {
    const want = {};
    single.forEach(function (k) {
      const el = form.elements[k];
      want[k] = el ? (el.value || "").trim().toLowerCase() : "";
    });
    multi.forEach(function (k) {
      want[k] = Array.from(form.querySelectorAll('input[name="' + k + '"]:checked')).map(function (i) {
        return i.value;
      });
    });
    return want;
  }

  function apply(byName) {
    const want = wanted();
    const words = want.q ? want.q.split(/\s+/) : [];
    const shown = [];
    items.forEach(function (li) {
      const f = byName.get(li.dataset.can);
      let ok = Boolean(f);
      let s = 1;
      if (ok && words.length) {
        s = score(f, words);
        ok = s > 0;
      }
      if (ok && want.category.length) {
        ok = want.category.includes(f.category);
      }
      if (ok && want.platform.length) {
        ok = want.platform.some(function (p) {
          return f.platforms.includes(p);
        });
      }
      if (ok && want.network) {
        ok = f.network === want.network;
      }
      if (ok && want.writes) {
        ok = f.writes === want.writes;
      }
      li.hidden = !ok;
      if (ok) {
        shown.push({ li: li, f: f, s: s });
      }
    });
    shown.sort(function (a, b) {
      if (a.f.community !== b.f.community) {
        return a.f.community ? 1 : -1; // Cantainer's cans first
      }
      if (want.sort === "released" && a.f.released !== b.f.released) {
        return b.f.released - a.f.released; // unknown dates last
      }
      if (want.sort === "" && a.s !== b.s) {
        return b.s - a.s;
      }
      return a.f.name < b.f.name ? -1 : a.f.name > b.f.name ? 1 : 0;
    });
    shown.forEach(function (x) {
      list.appendChild(x.li); // moves it: the order of the shown entries
    });
    count.textContent = shown.length + (shown.length === 1 ? " can" : " cans");
    empty.hidden = shown.length !== 0;

    const params = new URLSearchParams();
    single.forEach(function (k) {
      if (want[k]) {
        params.set(k, form.elements[k].value.trim());
      }
    });
    multi.forEach(function (k) {
      want[k].forEach(function (v) {
        params.append(k, v);
      });
    });
    const query = params.toString();
    history.replaceState(null, "", query ? "?" + query : location.pathname);
  }

  const base = document.baseURI || location.href;
  // Community cans are searchable when community.json loads; without it they stay listed,
  // just not matched by the filters.
  const community = fetch(new URL("community.json", base))
    .then(function (r) {
      return r.ok ? r.json() : null;
    })
    .catch(function () {
      return null;
    });
  fetch(new URL("index.json", base))
    .then(function (r) {
      if (!r.ok) {
        throw new Error("index.json: HTTP " + r.status);
      }
      return Promise.all([r.json(), community]);
    })
    .then(function (both) {
      const catalog = both[0];
      const others = both[1];
      if (!catalog || catalog.catalog_version !== 1 || !Array.isArray(catalog.cans)) {
        throw new Error("index.json: not a version 1 catalog");
      }
      const byName = new Map();
      catalog.cans.forEach(function (entry) {
        byName.set(entry.name, facts(entry, false));
      });
      if (others && others.community_version === 1 && Array.isArray(others.cans)) {
        others.cans.forEach(function (entry) {
          if (typeof entry.name === "string" && entry.name.includes("/")) {
            byName.set(entry.name, facts(entry, true));
          }
        });
      }
      const params = new URLSearchParams(location.search);
      if (params.get("sort") === "updated") {
        params.set("sort", "released"); // links made before 2026-12-20
      }
      single.forEach(function (k) {
        const v = params.get(k);
        const el = form.elements[k];
        if (v === null || !el) {
          return;
        }
        if (el instanceof RadioNodeList) {
          Array.from(el).forEach(function (r) {
            r.checked = r.value === v;
          });
        } else {
          el.value = v;
        }
      });
      multi.forEach(function (k) {
        const vs = params.getAll(k);
        form.querySelectorAll('input[name="' + k + '"]').forEach(function (i) {
          i.checked = vs.includes(i.value);
        });
      });
      form.addEventListener("submit", function (e) {
        e.preventDefault();
      });
      form.addEventListener("input", function () {
        apply(byName);
      });
      form.addEventListener("change", function () {
        apply(byName);
      });
      document.querySelectorAll(".hub-js").forEach(function (el) {
        el.hidden = false;
      });
      document.querySelectorAll(".hub-nojs").forEach(function (el) {
        el.hidden = true;
      });
      apply(byName);
    })
    .catch(function (e) {
      // The full list stays; searching just isn't offered.
      console.warn("Can Hub search is unavailable:", e.message);
    });
})();
