(function () {
  "use strict";

  const THEME_KEY = "jobboards-theme";
  const LIST_SCROLL_KEY = "jobboards-list-scroll-v1";
  const SOURCE_KEYS = ["ecoevojobs", "evoldir"];
  const DAY_MS = 86400000;
  const CURRENT_WINDOW_DAYS = 60;

  const themeToggle = document.getElementById("theme-toggle");
  const lastUpdated = document.getElementById("last-updated");
  const mobileLastUpdated = document.getElementById("mobile-last-updated");
  const narrowMq = window.matchMedia ? window.matchMedia("(max-width: 767px)") : { matches: false };

  let mapCtrl = null;
  let focusedJobId = null;
  let allJobsCache = [];
  let allMapJobsCache = [];
  let mapStats = { mapped: 0, missing: 0, filteredTotal: 0 };
  let geoSummary = null;
  let lastMeta = null;
  let sourceHealth = {};
  let jobsLoadedOnce = false;
  let dateRangeCtrl = null;
  let resultsInFlight = false;
  let pendingReloadOpts = null;
  let reloadTimer = null;
  let focusNewClause = false;
  let listPaintGen = 0;
  let currentView = "list";
  let listScrollY = 0;
  let mapNeedsRefit = true;
  let filtersInitialised = false;
  let initialFocusHandled = false;
  let listScrollRestored = false;
  let primaryTimer = null;
  let draftSearchPhrase = "";
  let searchTokensExpanded = false;
  let searchIsComposing = false;
  let lastDownTarget = null;
  let sheetOrigin = null;

  /* ------------------------------------------------------------------ */
  /* Small helpers                                                       */
  /* ------------------------------------------------------------------ */

  function isNarrow() {
    return !!narrowMq.matches;
  }

  function jobDetailHref(jobId) {
    return JobBoardsJobUrl(jobId);
  }

  function saveListScrollState(jobId) {
    if (window.JobBoardsPage !== "index") return;
    try {
      sessionStorage.setItem(
        LIST_SCROLL_KEY,
        JSON.stringify({
          y: window.scrollY || window.pageYOffset || 0,
          jobId: jobId || null,
          view: currentView,
          resultsUrl: location.pathname + location.search + location.hash,
          ts: Date.now(),
        })
      );
    } catch (_) {}
  }

  function peekListScrollState() {
    try {
      const raw = sessionStorage.getItem(LIST_SCROLL_KEY);
      if (!raw) return null;
      const data = JSON.parse(raw);
      if (!data || typeof data !== "object") return null;
      // Ignore stale entries from unrelated sessions (older than 30 min).
      if (data.ts && Date.now() - data.ts > 30 * 60 * 1000) {
        sessionStorage.removeItem(LIST_SCROLL_KEY);
        return null;
      }
      return data;
    } catch {
      return null;
    }
  }

  function clearListScrollState() {
    try {
      sessionStorage.removeItem(LIST_SCROLL_KEY);
    } catch (_) {}
  }

  function restoreListScrollState(gen) {
    if (listScrollRestored || window.JobBoardsPage !== "index") return;
    const data = peekListScrollState();
    if (!data) {
      listScrollRestored = true;
      return;
    }
    let tries = 0;
    const apply = () => {
      if (gen != null && gen !== listPaintGen) return;
      const list = document.getElementById("jobs-list");
      const hasCards = !!list?.querySelector(".job-card-wrap");
      const emptyDone = list && /No jobs|Failed to load|empty-state/.test(list.textContent || "");
      if (!hasCards && !emptyDone && tries < 40) {
        tries += 1;
        requestAnimationFrame(apply);
        return;
      }
      listScrollRestored = true;
      clearListScrollState();
      if (data.view === "map" || data.view === "list") {
        // Keep the list/map mode the user left from when possible.
        if (isNarrow() && data.view !== currentView) {
          setMobileView(data.view, { force: true });
        }
      }
      if (data.jobId) {
        const wrap = document.querySelector(
          `#jobs-list .job-card-wrap[data-job-id="${CSS.escape(String(data.jobId))}"]`
        );
        if (wrap) {
          wrap.scrollIntoView({ block: "center" });
          return;
        }
      }
      const y = Number(data.y) || 0;
      window.scrollTo(0, y);
      listScrollY = y;
    };
    requestAnimationFrame(() => requestAnimationFrame(apply));
  }

  function wireListScrollMemory() {
    if (window.JobBoardsPage !== "index") return;

    document.addEventListener(
      "click",
      (e) => {
        const link = e.target.closest("a.job-card, a.map-preview-view");
        if (!link) return;
        const wrap = link.closest("[data-job-id]");
        saveListScrollState(wrap?.dataset?.jobId || null);
      },
      true
    );

    window.addEventListener("pagehide", () => {
      // Keep a last-known position if the user leaves via browser chrome.
      if (!listScrollRestored) saveListScrollState(focusedJobId);
    });

    // bfcache restore already has the right scroll — drop the pending hint.
    window.addEventListener("pageshow", (e) => {
      if (e.persisted) {
        try {
          sessionStorage.removeItem(LIST_SCROLL_KEY);
        } catch (_) {}
        listScrollRestored = true;
      }
    });
  }

  function esc(s) {
    if (s == null || s === "") return "";
    const d = document.createElement("div");
    d.textContent = String(s);
    return d.innerHTML;
  }

  function escAttr(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/"/g, "&quot;")
      .replace(/</g, "&lt;");
  }

  function formatLastUpdated(iso) {
    if (!iso) return "—";
    try {
      const d = new Date(iso);
      if (Number.isNaN(d.getTime())) return iso;
      return "Updated " + d.toLocaleString(undefined, {
        month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
      });
    } catch {
      return iso;
    }
  }

  function formatShortDate(ms) {
    try {
      return new Date(ms).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
    } catch {
      return "";
    }
  }

  function setLastUpdatedText(text) {
    if (lastUpdated) lastUpdated.textContent = text;
    if (mobileLastUpdated) mobileLastUpdated.textContent = text;
  }

  function isBlankClause(c) {
    return !String(c.phrase || "").trim() && (!c.source || c.source === "all");
  }

  function getClauses() {
    return window.JobBoardsFilters ? JobBoardsFilters.getClauses() : [];
  }

  /* ------------------------------------------------------------------ */
  /* Source health (derived from jobs + meta.json)                       */
  /* ------------------------------------------------------------------ */

  function computeSourceHealth(meta) {
    const m = meta || {};
    const newest = {};
    for (const job of allJobsCache) {
      const t = Date.parse(job.posted_at || "");
      if (Number.isNaN(t)) continue;
      const srcs = job.sources && job.sources.length ? job.sources : [job.source];
      for (const s of srcs) {
        if (s && (newest[s] == null || t > newest[s])) newest[s] = t;
      }
    }

    const fetchedMs = Date.parse(m.last_fetched_at || m.generated_at || "");
    const refMs = Number.isNaN(fetchedMs) ? Date.now() : fetchedMs;
    const haveJobs = allJobsCache.length > 0;

    const health = {};
    for (const src of SOURCE_KEYS) {
      const n = newest[src];
      let status;
      if (!haveJobs) status = "unknown";
      else if (n == null) status = "nodata";
      else status = refMs - n <= CURRENT_WINDOW_DAYS * DAY_MS ? "current" : "stale";
      health[src] = { status, newest: n == null ? null : n };
    }
    return health;
  }

  const STATUS_LABELS = {
    current: "Current",
    stale: "Stale",
    nodata: "No data",
    unknown: "—",
  };

  function renderSourceHealth(meta) {
    const m = meta || lastMeta || {};
    const rows = {
      ecoevojobs: "status-ecoevo",
      evoldir: "status-evoldir",
    };
    let anyIssue = false;

    for (const src of SOURCE_KEYS) {
      const h = sourceHealth[src] || { status: "unknown", newest: null };
      const el = document.getElementById(rows[src]);
      if (h.status === "stale" || h.status === "nodata") anyIssue = true;
      if (!el) continue;
      el.classList.remove("is-archived", "is-stale", "is-current", "is-error");
      if (h.status === "stale" || h.status === "nodata") el.classList.add("is-stale");
      else if (h.status === "current") el.classList.add("is-current");

      el.textContent = "";
      if (h.status !== "unknown") {
        const dot = document.createElement("span");
        const ok = h.status === "current";
        dot.className = "sources-health-dot " + (ok ? "is-ok" : "is-warn");
        dot.setAttribute("aria-hidden", "true");
        if (ok) dot.style.background = "var(--success, var(--accent))";
        el.appendChild(dot);
        el.appendChild(document.createTextNode(" "));
      }
      el.appendChild(document.createTextNode(STATUS_LABELS[h.status] || "—"));
      el.title = h.newest ? `Newest posting: ${formatShortDate(h.newest)}` : "";
    }

    const warn = document.getElementById("sources-warning");
    if (warn) {
      warn.textContent = "";
      warn.hidden = true;
    }

    for (const id of ["sources-health-dot", "mobile-sources-health-dot"]) {
      const dot = document.getElementById(id);
      if (!dot) continue;
      dot.hidden = !anyIssue;
      dot.classList.toggle("is-warn", anyIssue);
      dot.title = anyIssue ? "Some sources have outdated data" : "";
    }

    const updated = document.getElementById("sources-updated");
    if (updated) {
      const iso = m.last_fetched_at || m.generated_at;
      updated.textContent = iso ? formatLastUpdated(iso) : "—";
    }
  }

  function refreshSourceOptionLabels() {
    const list = document.getElementById("clause-list");
    if (list && window.JobBoardsFilters && !list.contains(document.activeElement)) {
      list.dataset.ids = "";
      renderClauseList(getClauses());
    }
  }

  function applySourceHealth(meta) {
    if (meta) lastMeta = meta;
    sourceHealth = computeSourceHealth(lastMeta || {});
    renderSourceHealth(lastMeta);
    refreshSourceOptionLabels();
  }

  /* ------------------------------------------------------------------ */
  /* Popups: sources menu, mobile menu, RSS, dates                       */
  /* ------------------------------------------------------------------ */

  function setSourcesOpen(open) {
    const menu = document.getElementById("sources-menu");
    const toggle = document.getElementById("sources-toggle");
    const panel = document.getElementById("sources-panel");
    if (!toggle || !panel) return;
    panel.hidden = !open;
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
    if (menu) menu.classList.toggle("is-open", open);

    // The desktop menu is display:none on mobile; show the panel as a fixed sheet instead.
    if (menu) {
      const hiddenMenu = open && window.getComputedStyle(menu).display === "none";
      if (hiddenMenu) {
        menu.style.cssText = "display:block;position:fixed;top:64px;left:16px;right:16px;z-index:80;";
        panel.style.cssText = "position:static;width:auto;max-width:none;";
      } else if (!open) {
        menu.style.cssText = "";
        panel.style.cssText = "";
      }
    }
  }

  function isSourcesOpen() {
    const panel = document.getElementById("sources-panel");
    return !!panel && !panel.hidden;
  }

  function setMobileMenuOpen(open) {
    const toggle = document.getElementById("mobile-menu-toggle");
    const menu = document.getElementById("mobile-menu");
    if (!toggle || !menu) return;
    menu.hidden = !open;
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
    toggle.setAttribute("aria-label", open ? "Close menu" : "Open menu");
  }

  function setRssMenuOpen(open) {
    const wrap = document.getElementById("jobs-rss");
    const btn = document.getElementById("jobs-rss-toggle");
    const menu = document.getElementById("jobs-rss-menu");
    if (!wrap || !btn || !menu) return;
    if (open) setShortlistMenuOpen(false);
    wrap.classList.toggle("is-open", open);
    btn.setAttribute("aria-expanded", open ? "true" : "false");
    menu.hidden = !open;
  }

  function setDatesOpen(open) {
    const btn = document.getElementById("dates-toggle");
    const panel = document.getElementById("date-range-panel");
    if (!btn || !panel) return;
    panel.hidden = !open;
    btn.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) {
      // Let the slider re-measure now that it is visible.
      requestAnimationFrame(() => window.dispatchEvent(new Event("resize")));
    }
  }

  function absoluteFeedUrl(path) {
    try {
      return new URL(path, window.location.href).href;
    } catch {
      return path;
    }
  }

  function copyText(text) {
    if (navigator.clipboard?.writeText) return navigator.clipboard.writeText(text);
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
    return Promise.resolve();
  }

  function flashCopyNote(el) {
    if (!el) return;
    const prev = el.textContent;
    el.textContent = "Link copied";
    el.hidden = false;
    setTimeout(() => {
      el.textContent = prev;
    }, 1200);
  }

  function wireRssMenu() {
    const wrap = document.getElementById("jobs-rss");
    const btn = document.getElementById("jobs-rss-toggle");
    if (!wrap || !btn) return;
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      setRssMenuOpen(btn.getAttribute("aria-expanded") !== "true");
    });
    wrap.querySelectorAll("[data-copy-feed]").forEach((btnCopy) => {
      btnCopy.addEventListener("click", (e) => {
        e.preventDefault();
        e.stopPropagation();
        const href = btnCopy.getAttribute("data-copy-feed");
        const abs = absoluteFeedUrl(href);
        copyText(abs).then(() => flashCopyNote(wrap.querySelector(".jobs-rss-copy-note")));
      });
    });
    wrap.querySelectorAll(".jobs-rss-menu a[href]").forEach((a) => {
      a.addEventListener("click", () => setRssMenuOpen(false));
    });
  }

  function setShortlistMenuOpen(open) {
    const wrap = document.getElementById("jobs-shortlist");
    const btn = document.getElementById("jobs-shortlist-toggle");
    const menu = document.getElementById("jobs-shortlist-menu");
    if (!wrap || !btn || !menu) return;
    if (open) setRssMenuOpen(false);
    wrap.classList.toggle("is-open", open);
    btn.setAttribute("aria-expanded", open ? "true" : "false");
    menu.hidden = !open;
    if (open) refreshShortlistMenu();
  }

  function replaceResultsUrl(nextUrl) {
    const base = String(nextUrl || "").split("#")[0];
    const hash =
      sharedPreviewMode && sharedFragment
        ? sharedFragment.startsWith("#")
          ? sharedFragment
          : `#${sharedFragment}`
        : "";
    window.history.replaceState(null, "", base + hash);
  }

  function refreshSharedBanner() {
    const banner = document.getElementById("shared-shortlist-banner");
    if (!banner) return;
    banner.hidden = !sharedPreviewMode;
    if (!sharedPreviewMode) return;
    const countEl = document.getElementById("shared-shortlist-banner-count");
    const missingEl = document.getElementById("shared-shortlist-missing");
    const mergeNote = document.getElementById("shared-shortlist-merge-note");
    const addAll = document.getElementById("shared-shortlist-add-all");
    const n = sharedPreviewJobs.length;
    if (countEl) {
      if (sharedError === "malformed" || sharedError === "oversized" || sharedError === "empty-ids") {
        countEl.textContent = "unavailable";
      } else {
        countEl.textContent = `${n} job${n === 1 ? "" : "s"}`;
      }
    }
    if (missingEl) {
      if (sharedError === "load-failed") {
        missingEl.textContent = "Could not load job data to resolve this share link.";
        missingEl.hidden = false;
      } else if (sharedError === "malformed" || sharedError === "oversized" || sharedError === "empty-ids") {
        missingEl.textContent =
          sharedError === "oversized"
            ? "This shortlist link is too large to open."
            : "This shortlist link appears to be invalid.";
        missingEl.hidden = false;
      } else if (!n && sharedMissingCount) {
        missingEl.textContent = "These shared positions are no longer available.";
        missingEl.hidden = false;
      } else if (sharedMissingCount || sharedInvalidCount) {
        const bits = [];
        if (sharedMissingCount) {
          bits.push(
            `${sharedMissingCount} shared position${sharedMissingCount === 1 ? " is" : "s are"} no longer available`
          );
        }
        if (sharedInvalidCount) {
          bits.push(`${sharedInvalidCount} entr${sharedInvalidCount === 1 ? "y" : "ies"} could not be read`);
        }
        missingEl.textContent = bits.join(" · ") + ".";
        missingEl.hidden = false;
      } else {
        missingEl.hidden = true;
        missingEl.textContent = "";
      }
    }
    if (mergeNote && !mergeNote.dataset.sticky) {
      mergeNote.hidden = true;
    }
    if (addAll) {
      const missingPersonal = sharedPreviewJobs.filter((j) => !window.JobBoardsShortlist?.has(j.id));
      addAll.disabled = missingPersonal.length === 0 || !n;
      addAll.textContent =
        !n
          ? "Add all to shortlist"
          : missingPersonal.length === 0
            ? "All jobs already shortlisted"
            : "Add all to shortlist";
    }
  }

  function refreshShortlistMenu() {
    const countEl = document.getElementById("jobs-shortlist-count");
    const n = window.JobBoardsShortlist?.size() || 0;
    if (countEl) {
      countEl.textContent = n ? String(n) : "";
      countEl.hidden = !n;
    }
    const btn = document.getElementById("jobs-shortlist-toggle");
    if (btn) btn.classList.toggle("has-items", n > 0);
    const matching =
      shortlistMode || sharedPreviewMode ? [] : listJobsForDisplay().map((j) => j.id);
    const missing = matching.filter((id) => !window.JobBoardsShortlist?.has(id));
    const addBtn = document.getElementById("shortlist-add-matches");
    if (addBtn) {
      addBtn.disabled = shortlistMode || sharedPreviewMode || missing.length === 0;
      addBtn.textContent =
        shortlistMode || sharedPreviewMode
          ? "Add matching jobs"
          : missing.length === 0 && matching.length
            ? "All matching jobs added"
            : missing.length
              ? `Add ${missing.length} remaining match${missing.length === 1 ? "" : "es"}`
              : "Add all matching jobs";
    }
    const exportCsv = document.getElementById("shortlist-export-csv");
    const exportIcs = document.getElementById("shortlist-export-ics");
    const clearBtn = document.getElementById("shortlist-clear");
    const viewBtn = document.getElementById("shortlist-view");
    const shareBtn = document.getElementById("shortlist-copy-share");
    if (exportCsv) exportCsv.disabled = n === 0;
    if (clearBtn) clearBtn.disabled = n === 0;
    if (shareBtn) shareBtn.disabled = n === 0;
    if (viewBtn) {
      viewBtn.textContent = shortlistMode ? "Back to results" : "View shortlist";
      viewBtn.disabled = (!shortlistMode && n === 0) || sharedPreviewMode;
    }
    const selected = allJobsCache.filter((j) => window.JobBoardsShortlist?.has(j.id));
    const icsPreview = window.JobBoardsIcs?.buildDeadlineCalendar(selected);
    if (exportIcs) {
      const events = icsPreview?.eventCount || 0;
      exportIcs.disabled = events === 0;
      exportIcs.textContent =
        events > 0
          ? `Export ${events} deadline${events === 1 ? "" : "s"}`
          : n
            ? "No upcoming deadlines"
            : "Export calendar";
    }
    const note = document.getElementById("shortlist-ics-note");
    if (note && icsPreview && n) {
      const bits = [];
      if (icsPreview.skippedNoDeadline) bits.push(`${icsPreview.skippedNoDeadline} with no deadline`);
      if (icsPreview.skippedExpired) bits.push(`${icsPreview.skippedExpired} expired`);
      note.textContent = bits.length ? bits.join(" · ") : "";
      note.hidden = !bits.length;
    } else if (note) {
      note.hidden = true;
    }
    const banner = document.getElementById("shortlist-banner");
    if (banner) {
      banner.hidden = !shortlistMode || sharedPreviewMode;
      const label = document.getElementById("shortlist-banner-count");
      if (label) label.textContent = `${n} job${n === 1 ? "" : "s"}`;
    }
    refreshSharedBanner();
  }

  function enterShortlistMode() {
    if (!window.JobBoardsShortlist?.size()) return;
    if (sharedPreviewMode) exitSharedPreviewMode({ keepPersonalShortlistView: false, skipRestore: true });
    if (!shortlistMode) {
      shortlistSavedUrl = window.location.href.split("#")[0];
    }
    shortlistMode = true;
    setShortlistMenuOpen(false);
    applyDisplay();
    refreshShortlistMenu();
  }

  function exitShortlistMode() {
    shortlistMode = false;
    setShortlistMenuOpen(false);
    if (shortlistSavedUrl) {
      try {
        const u = new URL(shortlistSavedUrl, window.location.href);
        replaceResultsUrl(u.pathname + u.search);
        if (window.JobBoardsFilters) {
          const initial = JobBoardsFilters.parseUrl(u.search);
          if (!initial.some((f) => f.type === "clause")) {
            /* keep parseUrl result */
          }
          JobBoardsFilters.setStack(
            initial.length ? initial : JobBoardsFilters.defaultStack()
          );
        }
      } catch (_) {
        applyDisplay();
      }
      shortlistSavedUrl = null;
    } else {
      applyDisplay();
    }
    refreshShortlistMenu();
  }

  function enterSharedPreviewMode(parseResult) {
    if (shortlistMode) {
      shortlistMode = false;
    }
    if (!sharedPreviewMode) {
      sharedSavedUrl = window.location.href.split("#")[0];
    }
    sharedPreviewMode = true;
    sharedError = parseResult?.error || null;
    sharedInvalidCount = parseResult?.invalid || 0;
    sharedPreviewIds = parseResult?.ids || [];
    sharedFragment = window.JobBoardsShortlist?.shareFragmentForIds(sharedPreviewIds) || "";
    if (jobsLoadedOnce) {
      resolveSharedPreviewJobs();
    }
    setShortlistMenuOpen(false);
    applyDisplay();
    refreshShortlistMenu();
  }

  function resolveSharedPreviewJobs() {
    if (!sharedPreviewMode) return;
    if (sharedError && sharedError !== "missing" && !sharedPreviewIds.length) {
      sharedPreviewJobs = [];
      sharedMissingCount = 0;
      return;
    }
    const resolved = window.JobBoardsShortlist.resolveSharedJobs(sharedPreviewIds, allJobsCache);
    sharedPreviewJobs = resolved.jobs;
    sharedMissingCount = resolved.missingIds.length;
    sharedError = sharedPreviewJobs.length || sharedMissingCount ? null : sharedError;
  }

  function exitSharedPreviewMode(opts = {}) {
    const wasShared = sharedPreviewMode;
    sharedPreviewMode = false;
    sharedPreviewIds = [];
    sharedPreviewJobs = [];
    sharedMissingCount = 0;
    sharedInvalidCount = 0;
    sharedError = null;
    sharedFragment = "";
    const mergeNote = document.getElementById("shared-shortlist-merge-note");
    if (mergeNote) {
      mergeNote.hidden = true;
      delete mergeNote.dataset.sticky;
    }
    setShortlistMenuOpen(false);
    if (!wasShared) {
      refreshShortlistMenu();
      return;
    }
    if (opts.keepPersonalShortlistView) {
      sharedSavedUrl = null;
      replaceResultsUrl(
        window.JobBoardsFilters?.toUrl?.() || JobBoardsPageUrl("index.html")
      );
      enterShortlistMode();
      return;
    }
    if (opts.skipRestore) {
      sharedSavedUrl = null;
      refreshShortlistMenu();
      return;
    }
    if (sharedSavedUrl) {
      try {
        const u = new URL(sharedSavedUrl, window.location.href);
        replaceResultsUrl(u.pathname + u.search);
        if (window.JobBoardsFilters) {
          const initial = JobBoardsFilters.parseUrl(u.search);
          JobBoardsFilters.setStack(
            initial.length ? initial : JobBoardsFilters.defaultStack()
          );
        } else {
          applyDisplay();
        }
      } catch (_) {
        applyDisplay();
      }
      sharedSavedUrl = null;
    } else {
      replaceResultsUrl(window.JobBoardsFilters?.toUrl?.() || JobBoardsPageUrl("index.html"));
      applyDisplay();
    }
    refreshShortlistMenu();
  }

  function showShareFallback(url) {
    window.prompt("Copy this shortlist link:", url);
  }

  async function copyShareLink() {
    const note = document.getElementById("shortlist-share-note");
    const built = window.JobBoardsShortlist?.buildShareUrl(window.JobBoardsShortlist.all());
    if (!built?.ok) {
      if (note) {
        note.textContent =
          built?.error === "oversized"
            ? "Too many jobs to share as a link. Export CSV instead."
            : "Nothing to share.";
        note.hidden = false;
      }
      return;
    }
    if (built.warnLong && note) {
      note.textContent =
        "Link copied. Some apps may truncate very long links — CSV export is safer for large shortlists.";
      note.hidden = false;
    }
    const canNativeShare =
      typeof navigator !== "undefined" &&
      typeof navigator.share === "function" &&
      isNarrow();
    if (canNativeShare) {
      try {
        await navigator.share({
          title: "Eco & Evo Jobs shortlist",
          text: "Shared job shortlist",
          url: built.url,
        });
        if (note && !built.warnLong) {
          note.textContent = "Shared";
          note.hidden = false;
          setTimeout(() => {
            if (note.textContent === "Shared") note.hidden = true;
          }, 1200);
        }
        return;
      } catch (err) {
        if (err && err.name === "AbortError") return;
      }
    }
    try {
      await copyText(built.url);
      if (note) {
        if (!built.warnLong) note.textContent = "Link copied";
        note.hidden = false;
        if (!built.warnLong) {
          setTimeout(() => {
            if (note.textContent === "Link copied") note.hidden = true;
          }, 1200);
        }
      }
    } catch (_) {
      showShareFallback(built.url);
    }
  }

  function mergeSharedIntoShortlist() {
    const ids = sharedPreviewJobs.map((j) => j.id);
    let already = 0;
    const toAdd = [];
    for (const id of ids) {
      if (window.JobBoardsShortlist?.has(id)) already += 1;
      else toAdd.push(id);
    }
    const added = window.JobBoardsShortlist?.addMany(toAdd) || 0;
    const mergeNote = document.getElementById("shared-shortlist-merge-note");
    if (mergeNote) {
      mergeNote.dataset.sticky = "1";
      mergeNote.textContent =
        added === 0 && already
          ? "All jobs already shortlisted"
          : `${added} job${added === 1 ? "" : "s"} added` +
            (already ? ` · ${already} already shortlisted` : "");
      mergeNote.hidden = false;
    }
    refreshShortlistMenu();
    applyDisplay();
  }

  function wireShortlist() {
    const wrap = document.getElementById("jobs-shortlist");
    const btn = document.getElementById("jobs-shortlist-toggle");
    if (!wrap || !btn) return;
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      setShortlistMenuOpen(btn.getAttribute("aria-expanded") !== "true");
    });
    document.getElementById("shortlist-view")?.addEventListener("click", () => {
      if (shortlistMode) exitShortlistMode();
      else enterShortlistMode();
    });
    document.getElementById("shortlist-banner-back")?.addEventListener("click", exitShortlistMode);
    document.getElementById("shared-shortlist-back")?.addEventListener("click", () => {
      exitSharedPreviewMode();
    });
    document.getElementById("shared-shortlist-add-all")?.addEventListener("click", mergeSharedIntoShortlist);
    document.getElementById("shared-shortlist-export-csv")?.addEventListener("click", () => {
      exportJobsCsv(
        sharedPreviewJobs,
        `eco-evo-shared-shortlist-${new Date().toISOString().slice(0, 10)}.csv`
      );
    });
    document.getElementById("shared-shortlist-export-ics")?.addEventListener("click", () => {
      window.JobBoardsIcs?.downloadIcs(
        sharedPreviewJobs,
        `eco-evo-shared-deadlines-${new Date().toISOString().slice(0, 10)}.ics`
      );
    });
    document.getElementById("shortlist-add-matches")?.addEventListener("click", () => {
      const ids = listJobsForDisplay().map((j) => j.id);
      window.JobBoardsShortlist?.addMany(ids);
      refreshShortlistMenu();
      applyDisplay();
    });
    document.getElementById("shortlist-copy-share")?.addEventListener("click", () => {
      copyShareLink();
    });
    document.getElementById("shortlist-export-csv")?.addEventListener("click", () => {
      const jobs = allJobsCache.filter((j) => window.JobBoardsShortlist?.has(j.id));
      exportJobsCsv(jobs, `eco-evo-shortlist-${new Date().toISOString().slice(0, 10)}.csv`);
      setShortlistMenuOpen(false);
    });
    document.getElementById("shortlist-export-ics")?.addEventListener("click", () => {
      const jobs = allJobsCache.filter((j) => window.JobBoardsShortlist?.has(j.id));
      window.JobBoardsIcs?.downloadIcs(jobs);
      setShortlistMenuOpen(false);
    });
    document.getElementById("shortlist-clear")?.addEventListener("click", () => {
      if (!window.JobBoardsShortlist?.size()) return;
      if (!window.confirm("Clear the shortlist?")) return;
      window.JobBoardsShortlist.clear();
      if (shortlistMode) exitShortlistMode();
      else {
        refreshShortlistMenu();
        applyDisplay();
      }
    });
    window.JobBoardsShortlist?.onChange(() => {
      refreshShortlistMenu();
    });
    refreshShortlistMenu();
  }

  function wireSourcesAndMenus() {
    const toggle = document.getElementById("sources-toggle");
    const mobileSources = document.getElementById("mobile-sources-btn");
    const mobileToggle = document.getElementById("mobile-menu-toggle");

    toggle?.addEventListener("click", () => setSourcesOpen(!isSourcesOpen()));

    mobileSources?.addEventListener("click", () => {
      setMobileMenuOpen(false);
      setSourcesOpen(!isSourcesOpen());
    });

    mobileToggle?.addEventListener("click", () => {
      const open = mobileToggle.getAttribute("aria-expanded") !== "true";
      if (open) setSourcesOpen(false);
      setMobileMenuOpen(open);
    });

    document.getElementById("mobile-menu")?.querySelectorAll("a").forEach((a) => {
      a.addEventListener("click", () => setMobileMenuOpen(false));
    });

    document.getElementById("mobile-shortlist-btn")?.addEventListener("click", () => {
      setMobileMenuOpen(false);
      setShortlistMenuOpen(true);
      document.getElementById("jobs-shortlist-toggle")?.focus();
    });
    document.getElementById("mobile-export-csv-btn")?.addEventListener("click", () => {
      setMobileMenuOpen(false);
      exportVisibleJobsCsv();
    });
  }

  function insideAny(e, els) {
    const targets = [e.target, lastDownTarget].filter(Boolean);
    return els.some((el) => el && targets.some((t) => el.contains(t)));
  }

  function wireGlobalDismiss() {
    document.addEventListener(
      "pointerdown",
      (e) => {
        lastDownTarget = e.target;
      },
      true
    );

    document.addEventListener("click", (e) => {
      if (
        isSourcesOpen() &&
        !insideAny(e, [
          document.getElementById("sources-menu"),
          document.getElementById("mobile-sources-btn"),
        ])
      ) {
        setSourcesOpen(false);
      }
      if (!insideAny(e, [document.getElementById("jobs-rss")])) setRssMenuOpen(false);
      if (!insideAny(e, [document.getElementById("jobs-shortlist")])) setShortlistMenuOpen(false);
      const datePanel = document.getElementById("date-range-panel");
      if (
        datePanel &&
        !datePanel.hidden &&
        !insideAny(e, [document.getElementById("dates-control")])
      ) {
        setDatesOpen(false);
      }
      const mobileMenu = document.getElementById("mobile-menu");
      if (
        mobileMenu &&
        !mobileMenu.hidden &&
        !insideAny(e, [mobileMenu, document.getElementById("mobile-menu-toggle")])
      ) {
        setMobileMenuOpen(false);
      }
      lastDownTarget = null;
    });

    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      if (isSourcesOpen()) {
        setSourcesOpen(false);
        document.getElementById("sources-toggle")?.focus();
      }
      setRssMenuOpen(false);
      setDatesOpen(false);
      setMobileMenuOpen(false);
    });
  }

  /* ------------------------------------------------------------------ */
  /* Theme                                                               */
  /* ------------------------------------------------------------------ */

  function currentTheme() {
    return document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark";
  }

  function applyTheme(theme) {
    const resolved = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", resolved);
    try {
      localStorage.setItem(THEME_KEY, resolved);
    } catch (_) {}
    if (themeToggle) {
      const isLight = resolved === "light";
      themeToggle.setAttribute("aria-label", isLight ? "Switch to dark mode" : "Switch to light mode");
      themeToggle.title = isLight ? "Light mode" : "Dark mode";
    }
    if (mapCtrl && typeof mapCtrl.setTheme === "function") mapCtrl.setTheme(resolved);
  }

  function toggleTheme() {
    applyTheme(currentTheme() === "light" ? "dark" : "light");
  }

  /* ------------------------------------------------------------------ */
  /* View prefs / sort                                                   */
  /* ------------------------------------------------------------------ */

  function applyViewPrefsFromUrl() {
    if (!window.JobBoardsFilters) return;
    const prefs = JobBoardsFilters.parseViewPrefs();
    const sortEl = document.getElementById("sort-filter");
    const orderEl = document.getElementById("order-filter");
    if (prefs.sort && sortEl) sortEl.value = prefs.sort;
    if (prefs.order && orderEl) orderEl.value = prefs.order;
    syncViewBar();
  }

  function syncViewBar() {
    const combo = document.getElementById("sort-combo");
    if (!combo) return;
    const sort = document.getElementById("sort-filter")?.value || "posted_at";
    const order = document.getElementById("order-filter")?.value || "desc";
    const wanted = `${sort}:${order}`;
    if ([...combo.options].some((o) => o.value === wanted)) combo.value = wanted;
  }

  function persistViewAndReload() {
    syncViewBar();
    if (window.JobBoardsFilters) JobBoardsFilters.saveSession();
    syncFilterUrl();
    syncNewJobsButton();
    scheduleReloadResults({ resetFit: true });
  }

  function wireViewBar() {
    const combo = document.getElementById("sort-combo");
    if (!combo) return;
    combo.addEventListener("change", () => {
      const [sort, order] = String(combo.value || "").split(":");
      const sortEl = document.getElementById("sort-filter");
      const orderEl = document.getElementById("order-filter");
      if (!sort || !sortEl || !orderEl) return;
      sortEl.value = sort;
      orderEl.value = order === "asc" ? "asc" : "desc";
      persistViewAndReload();
    });
  }

  function syncFilterUrl() {
    if (window.JobBoardsFilters && window.JobBoardsPage === "index") {
      window.history.replaceState(null, "", JobBoardsFilters.toUrl());
    }
  }

  /* ------------------------------------------------------------------ */
  /* Presentation helpers                                                */
  /* ------------------------------------------------------------------ */

  function deadlineClass(days) {
    if (days == null) return "";
    if (days < 0) return "deadline-past";
    if (days <= 7) return "deadline-soon deadline-imminent";
    if (days <= 14) return "deadline-soon";
    return "deadline-ok";
  }

  function deadlineLabel(days) {
    if (days == null) return "";
    if (days < 0) return `${-days}d ago`;
    if (days === 0) return "Today";
    return `${days}d left`;
  }

  function sourceLabel(s) {
    if (s === "ecoevojobs") return "ecoevo";
    if (s === "evoldir") return "evoldir";
    return s;
  }

  function renderBadges(sources) {
    return (sources || [])
      .filter((s) => s && SOURCE_KEYS.includes(s))
      .map((s) => `<span class="badge badge-${escAttr(s)}">${esc(sourceLabel(s))}</span>`)
      .join("");
  }

  function jobMapStatus(job) {
    if (job.map_status) return job.map_status;
    if (job.map_geo) return "mapped";
    if (allMapJobsCache.some((m) => m.id === job.id)) return "mapped";
    return "unresolved";
  }

  function filteredMapBreakdown(jobs) {
    let onMap = 0;
    let unresolved = 0;
    let pending = 0;
    for (const job of jobs) {
      const status = jobMapStatus(job);
      if (status === "mapped") onMap += 1;
      else if (status === "pending") pending += 1;
      else unresolved += 1;
    }
    return { onMap, unresolved, pending, total: jobs.length };
  }

  function describeUnmappedCounts(unresolved, pending) {
    const parts = [];
    if (unresolved) {
      parts.push(
        `${unresolved} listing${unresolved === 1 ? "" : "s"} lack enough geographic information for a reliable pin`
      );
    }
    if (pending) {
      parts.push(
        `${pending} listing${pending === 1 ? "" : "s"} have not been resolved yet and may get coordinates on the next job-data refresh`
      );
    }
    return parts.join(". ");
  }

  function postedLocalParts(job) {
    const raw = job.posted_at;
    if (!raw) return null;
    // Prefer calendar date from ISO date portion to avoid timezone day-shifts.
    const m = String(raw).match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (m) {
      const y = Number(m[1]);
      const mo = Number(m[2]);
      const d = Number(m[3]);
      const dt = new Date(y, mo - 1, d);
      return { y, mo, d, date: dt, key: `${y}-${String(mo).padStart(2, "0")}-${String(d).padStart(2, "0")}` };
    }
    try {
      const dt = new Date(raw);
      if (Number.isNaN(dt.getTime())) return null;
      return {
        y: dt.getFullYear(),
        mo: dt.getMonth() + 1,
        d: dt.getDate(),
        date: dt,
        key: `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`,
      };
    } catch {
      return null;
    }
  }

  function formatGroupHeading(parts) {
    if (!parts?.date) return "Unknown date";
    return parts.date.toLocaleDateString(undefined, {
      weekday: "long",
      month: "short",
      day: "numeric",
    });
  }

  function formatDeadlineShort(job) {
    const raw = job.apply_by || "";
    const m = String(raw).match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (m) {
      const dt = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
      const nowY = new Date().getFullYear();
      const opts = { month: "short", day: "numeric" };
      if (dt.getFullYear() !== nowY) opts.year = "numeric";
      return dt.toLocaleDateString(undefined, opts);
    }
    if (job.apply_display && job.apply_display !== "—") {
      return String(job.apply_display).replace(/\s+\d{1,2}:\d{2}.*$/, "").trim();
    }
    return "";
  }

  const RANK_LABELS = {
    "Asst Prof": "Assistant Professor",
    "Assoc Prof": "Associate Professor",
    "Asst / Assoc Prof": "Assistant / Associate Professor",
    "Assoc / Full Prof": "Associate / Full Professor",
    "Full Prof": "Professor",
    "Asst Teaching Prof": "Assistant Teaching Professor",
    "Asst Lecturer / Asst Teaching Prof": "Assistant Lecturer / Assistant Teaching Professor",
    "Sr Lecturer / Assoc / Full Prof": "Senior Lecturer / Associate / Full Professor",
    "Rank Open": "Rank Open",
    Lecturer: "Lecturer",
    Dean: "Dean",
    Postdoc: "Postdoc",
    "Visiting Asst Prof": "Visiting Assistant Professor",
    "Junior Prof": "Junior Professor",
  };

  const POSITION_TYPE_LABELS = {
    Postdoc: "Postdoc",
    "Tenure Stream": "Tenure-stream",
    "Non-TS Academic": "Non-tenure academic",
    "Fixed Term Academic": "Fixed-term academic",
    "Full Time": "Full-time",
    Faculty: "Faculty",
    Contract: "Contract",
    Government: "Government",
    Museum: "Museum",
    Industry: "Industry",
    NGO: "NGO",
    "Non-Profit Research Organization": "Non-profit research",
    Curator: "Curator",
    Director: "Director",
    "Research Scientist": "Research scientist",
    "Research Assistant": "Research assistant",
    "Research Technician": "Research technician",
  };

  function decodeJobField(raw) {
    if (window.JobBoardsStaticQuery?.decodeField) return JobBoardsStaticQuery.decodeField(raw);
    return String(raw || "")
      .replace(/\\u002F/gi, "/")
      .trim();
  }

  function isLikelyPersonName(raw) {
    const s = decodeJobField(raw);
    if (!s) return false;
    if (RANK_LABELS[s]) return false;
    if (
      /prof|lecturer|postdoc|curator|director|dean|fellow|scientist|instructor|researcher|rank|faculty|technician|assistant|associate|coordinator|manager|officer|analyst|engineer|specialist|ecologist|biologist/i.test(
        s
      )
    ) {
      return false;
    }
    if (/\(Principal Investigator\)|\(Co-investigator\)|\(PI\)/i.test(s)) return true;
    // "Tim Bean" / multi-word proper names without academic keywords
    return /^[A-Z][a-zà-öø-ÿ'’.-]+(\s+[A-Z][a-zà-öø-ÿ'’.-]+){1,4}$/.test(s);
  }

  function humanizeRank(raw) {
    const s = decodeJobField(raw);
    if (!s || isLikelyPersonName(s)) return "";
    return RANK_LABELS[s] || s;
  }

  /** Short position label for the job card bar (never PI names). */
  function cardPositionType(job) {
    const pt = decodeJobField(job.position_type);
    if (pt) {
      if (POSITION_TYPE_LABELS[pt]) return POSITION_TYPE_LABELS[pt];
      if (/^President/i.test(pt) || /Director|VP/i.test(pt)) return "Leadership";
      if (/Group Leader|Principal Investigator/i.test(pt)) return "Group leader / PI";
      return pt;
    }
    const rank = humanizeRank(job.rank_or_pi);
    if (rank) return rank;
    if (job.source_tab === "postdoc") return "Postdoc";
    if (job.source_tab === "faculty") return "Faculty";
    return "";
  }

  function cardRankExtra(job) {
    const pt = decodeJobField(job.position_type);
    const rank = humanizeRank(job.rank_or_pi);
    if (!rank) return "";
    // Faculty listings often have both a stream type and a rank — show rank in the subline.
    if (pt && /tenure|academic|faculty/i.test(pt) && rank.toLowerCase() !== pt.toLowerCase()) {
      return rank;
    }
    return "";
  }

  function humanizePosition(job) {
    return cardPositionType(job) || cardRankExtra(job) || "";
  }

  function sourcePlainLabel(sources) {
    const list = sources || [];
    return list
      .map((s) => {
        if (s === "ecoevojobs") return "ecoevojobs";
        if (s === "evoldir") return "EvolDir";
        return SOURCE_KEYS.includes(s) ? s : "";
      })
      .filter(Boolean)
      .join(" · ");
  }

  function deadlineColumnHtml(job) {
    const days = job.days_until;
    const dc = deadlineClass(days);
    const short = formatDeadlineShort(job);
    const tip = deadlineLabel(days);
    if (short) {
      return `
        <div class="deadline-bar ${dc}" title="${escAttr(tip || "")}">
          <span class="deadline-label">Apply by</span>
          <span class="deadline-date tabular">${esc(short)}</span>
        </div>`;
    }
    if (days != null && days < 0) {
      return `
        <div class="deadline-bar deadline-past">
          <span class="deadline-label">Closed</span>
          <span class="deadline-date">${esc(deadlineLabel(days))}</span>
        </div>`;
    }
    return `
      <div class="deadline-bar">
        <span class="deadline-label">Apply by</span>
        <span class="deadline-date">Not listed</span>
      </div>`;
  }

  function bookmarkIconSvg(filled) {
    if (filled) {
      return `<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path d="M6 4.75A1.75 1.75 0 0 1 7.75 3h8.5A1.75 1.75 0 0 1 18 4.75v15.1L12 16.4 6 19.85V4.75Z" fill="currentColor"/></svg>`;
    }
    return `<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path d="M7.75 3.75h8.5A1 1 0 0 1 17.25 4.75v14.2L12 15.55 6.75 18.95V4.75a1 1 0 0 1 1-1Z" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linejoin="round"/></svg>`;
  }

  let shortlistMode = false;
  let shortlistSavedUrl = null;
  let sharedPreviewMode = false;
  let sharedPreviewIds = [];
  let sharedPreviewJobs = [];
  let sharedMissingCount = 0;
  let sharedInvalidCount = 0;
  let sharedError = null;
  let sharedFragment = "";
  let sharedSavedUrl = null;
  let pendingShareParse = null;

  function renderJobCard(job, opts = {}) {
    const mapStatus = jobMapStatus(job);
    const onMap = mapStatus === "mapped";
    const locateTitle = onMap
      ? "Show on map"
      : mapStatus === "pending"
        ? "Map location not available yet"
        : "No map location — institution couldn't be matched";
    const focused = focusedJobId && focusedJobId === job.id ? " is-map-focused" : "";
    const title = job.subject_area || job.title || job.institution || "Job";
    const typeLabel = cardPositionType(job);
    const rankExtra = cardRankExtra(job);
    const source = sourcePlainLabel(job.sources || (job.source ? [job.source] : []));
    const bookmarked = !!window.JobBoardsShortlist?.has(job.id);
    const inst = job.institution || "";
    const loc = job.location || "";
    const metaLine = [rankExtra, source].filter(Boolean).join(" · ");
    const hasNotes = job.has_notes_thread || (job.notes_thread && job.notes_thread.length > 1);
    const hidePosted = !!opts.hidePosted;
    const instBtn = inst
      ? `<button type="button" class="job-card-institution-btn" data-institution="${escAttr(inst)}" title="Show jobs at this institution">${esc(inst)}</button>`
      : "";
    const locSpan = loc ? `<span class="job-card-location">${esc(loc)}</span>` : "";
    const instLine = inst || loc
      ? `<p class="job-card-institution">${instBtn}${inst && loc ? " · " : ""}${locSpan}</p>`
      : "";
    const updatedLabel = cardUpdatedLabel(job);
    const updatedLine = updatedLabel
      ? `<p class="job-card-updated">Updated ${esc(updatedLabel)}</p>`
      : "";

    return `
      <div class="job-card-wrap${focused}${bookmarked ? " is-shortlisted" : ""}" data-job-id="${escAttr(job.id)}">
        <div class="job-card">
          <a class="job-card-main" href="${escAttr(jobDetailHref(job.id))}">
            <div class="job-card-title-row">
              <h3 class="job-card-title">${esc(title)}</h3>
              ${typeLabel ? `<span class="job-card-type">${esc(typeLabel)}</span>` : ""}
            </div>
            ${metaLine ? `<p class="job-card-sub">${esc(metaLine)}</p>` : ""}
            ${hasNotes ? `<p class="job-card-notes">Notes available</p>` : ""}
            ${!hidePosted && shortPostedFallback(job) ? `<p class="job-card-posted-inline">Posted ${esc(shortPostedFallback(job))}</p>` : ""}
          </a>
          ${instLine}
          ${deadlineColumnHtml(job)}
          ${updatedLine}
        </div>
        <div class="job-card-actions">
          <button type="button" class="job-card-bookmark${bookmarked ? " is-active" : ""}" data-job-id="${escAttr(job.id)}" aria-pressed="${bookmarked ? "true" : "false"}" title="${bookmarked ? "Remove from shortlist" : "Add to shortlist"}" aria-label="${bookmarked ? "Remove from shortlist" : "Add to shortlist"}">
            ${bookmarkIconSvg(bookmarked)}
          </button>
          <button type="button" class="job-card-locate${onMap ? "" : " is-unmapped"}" data-job-id="${escAttr(job.id)}" data-map-status="${escAttr(mapStatus)}" title="${escAttr(locateTitle)}" aria-label="${escAttr(locateTitle)}"${onMap ? "" : " disabled"}>
            <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path d="M12 21s7-6.2 7-11.2A7 7 0 0 0 5 9.8C5 14.8 12 21 12 21Z" fill="none" stroke="currentColor" stroke-width="1.75"/><circle cx="12" cy="9.5" r="2.4" fill="none" stroke="currentColor" stroke-width="1.75"/></svg>
          </button>
        </div>
      </div>`;
  }

  function cardUpdatedLabel(job) {
    const display = String(job?.updated_display || "").trim();
    if (display && display !== "—") return display;
    const iso = job?.updated_at;
    if (!iso) return "";
    try {
      const d = new Date(iso);
      if (Number.isNaN(d.getTime())) return "";
      return d.toLocaleString(undefined, {
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit",
      });
    } catch {
      return "";
    }
  }

  function shortPostedFallback(job) {
    const parts = postedLocalParts(job);
    if (!parts) return "";
    return parts.date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }

  function shouldGroupByPosted() {
    const sort = document.getElementById("sort-filter")?.value || "posted_at";
    return sort === "posted_at";
  }

  function shouldGroupByDeadline() {
    const sort = document.getElementById("sort-filter")?.value || "posted_at";
    return sort === "apply_by";
  }

  function deadlineGroupKey(job) {
    const raw = job.apply_by || "";
    const m = String(raw).match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (m) return `${m[1]}-${m[2]}-${m[3]}`;
    return "none";
  }

  function deadlineGroupHeading(key) {
    if (key === "none") return "Deadline not listed";
    const [y, mo, d] = key.split("-").map(Number);
    const dt = new Date(y, mo - 1, d);
    return dt.toLocaleDateString(undefined, { weekday: "long", month: "short", day: "numeric" });
  }

  function updateStats(stats) {
    const map = {
      total: "stat-total",
      ecoevojobs: "stat-ecoevo",
      evoldir: "stat-evoldir",
      with_deadline: "stat-deadlines",
    };
    for (const [k, id] of Object.entries(map)) {
      const el = document.getElementById(id);
      if (el && stats[k] != null) el.textContent = Number(stats[k]).toLocaleString();
    }
    if (stats.last_fetched_at) setLastUpdatedText(formatLastUpdated(stats.last_fetched_at));
  }

  /* ------------------------------------------------------------------ */
  /* Filtering                                                           */
  /* ------------------------------------------------------------------ */

  function getFilterOpts() {
    const stack = window.JobBoardsFilters?.getStack() || [];
    const clauses = [];
    let dateRange = null;
    for (const f of stack) {
      if (f.type === "clause") {
        const phrase = String(f.phrase || f.value || "").trim();
        const expanded = phrase ? window.JobBoardsSearchSuggest?.expand(phrase) : null;
        clauses.push({
          phrase,
          source: f.source === "ecoevojobs" || f.source === "evoldir"
            ? f.source
            : "all",
          join: f.join === "AND" ? "AND" : "OR",
          variants: expanded && expanded.length ? expanded : phrase ? [phrase] : [],
        });
      }
      if (f.type === "date") {
        dateRange = {
          field: f.field === "apply_by" ? "apply_by" : "posted_at",
          from: f.from || "",
          to: f.to || "",
        };
      }
    }
    const draft = String(draftSearchPhrase || "").trim();
    if (draft) {
      const expanded = window.JobBoardsSearchSuggest?.expand(draft);
      clauses.push({
        phrase: draft,
        source: "all",
        join: "OR",
        variants: expanded && expanded.length ? expanded : [draft],
      });
    }
    const position = stack.find((f) => f.type === "position");
    const location = stack.find((f) => f.type === "location");
    return {
      source: "all",
      sort: document.getElementById("sort-filter")?.value || "posted_at",
      order: document.getElementById("order-filter")?.value || "desc",
      clauses,
      dateRange: dateRange && (dateRange.from || dateRange.to) ? dateRange : null,
      openOnly: stack.some((f) => f.type === "open"),
      recentOnly: stack.some((f) => f.type === "recent"),
      positionType: position?.value || "all",
      locationMode: location?.value || "all",
      institution: stack.find((f) => f.type === "institution")?.value || "",
    };
  }

  function sortJobsOnly(jobs) {
    const sort = document.getElementById("sort-filter")?.value || "posted_at";
    const order = document.getElementById("order-filter")?.value || "desc";
    return JobBoardsStaticQuery.filterJobs(jobs, {
      source: "all",
      sort,
      order,
      clauses: [],
      dateRange: null,
      openOnly: false,
      recentOnly: false,
      positionType: "all",
      locationMode: "all",
      institution: "",
    });
  }

  function getMapJobsForList() {
    if (sharedPreviewMode) {
      const idSet = new Set(sharedPreviewJobs.map((j) => j.id));
      return allMapJobsCache.filter((j) => idSet.has(j.id));
    }
    if (shortlistMode) {
      const idSet = new Set(window.JobBoardsShortlist?.all() || []);
      return allMapJobsCache.filter((j) => idSet.has(j.id));
    }
    const area = window.JobBoardsFilters?.getAreaFilter();
    const visibleIds = new Set(
      JobBoardsStaticQuery.filterJobs(allJobsCache, getFilterOpts()).map((j) => j.id)
    );
    let jobs = allMapJobsCache.filter((j) => visibleIds.has(j.id));
    if (area?.bounds) {
      const b = area.bounds;
      jobs = jobs.filter(
        (j) => b.south <= j.lat && j.lat <= b.north && b.west <= j.lon && j.lon <= b.east
      );
    }
    return jobs;
  }

  function listJobsForDisplay() {
    if (sharedPreviewMode) {
      return sortJobsOnly(sharedPreviewJobs);
    }
    if (shortlistMode) {
      const idSet = new Set(window.JobBoardsShortlist?.all() || []);
      const selected = allJobsCache.filter((j) => idSet.has(j.id));
      return sortJobsOnly(selected);
    }
    let jobs = JobBoardsStaticQuery.filterJobs(allJobsCache, getFilterOpts());
    if (!window.JobBoardsFilters?.getAreaFilter()) return jobs;
    const ids = new Set(getMapJobsForList().map((j) => j.id));
    return jobs.filter((j) => ids.has(j.id));
  }

  function updateResultCount(count, loading) {
    const el = document.getElementById("jobs-result-count");
    if (!el) return;
    if (loading) {
      el.textContent = "Loading…";
      return;
    }
    const n = count || 0;
    el.innerHTML = `<strong class="tabular">${n === 1 ? "1 job" : `${n.toLocaleString()} jobs`}</strong>`;
  }

  function emptyListMessage(hasArea) {
    if (sharedPreviewMode) {
      if (sharedError === "load-failed") {
        return `<p class="empty-state">Could not load jobs for this share link. <button type="button" class="text-action" data-empty-action="exit-shared">Browse current jobs</button></p>`;
      }
      if (sharedError === "malformed" || sharedError === "oversized" || sharedError === "empty-ids") {
        return `<p class="empty-state">This shortlist link appears to be invalid. <button type="button" class="text-action" data-empty-action="exit-shared">Browse current jobs</button></p>`;
      }
      return `<p class="empty-state">These shared positions are no longer available. <button type="button" class="text-action" data-empty-action="exit-shared">Browse current jobs</button></p>`;
    }
    const f = window.JobBoardsFilters;
    const recent = !!f?.isRecentFilterActive();
    const hasPhrase = getClauses().some((c) => String(c.phrase || "").trim());
    const title = hasArea ? "No jobs in this map area" : "No jobs match these filters";
    let hint;
    if (recent) {
      hint = "“New this Week” is on, so only jobs posted in the last 7 days are shown. Try showing older listings or loosening your search.";
    } else if (hasArea) {
      hint = "Try zooming out, or clear the selected map area.";
    } else {
      hint = "Try a broader search term, a different source, or fewer filters.";
    }
    const buttons = [];
    if (recent) buttons.push(`<button type="button" class="control-btn control-btn-primary" data-empty-action="show-older">Show older jobs</button>`);
    if (hasPhrase) buttons.push(`<button type="button" class="control-btn" data-empty-action="clear-search">Clear search</button>`);
    if (hasArea) buttons.push(`<button type="button" class="control-btn" data-empty-action="clear-area">Clear map area</button>`);
    buttons.push(`<button type="button" class="control-btn control-btn-ghost" data-empty-action="reset">Reset filters</button>`);
    return `
      <div class="empty-state-wrap">
        <h2>${title}</h2>
        <p class="empty-state">${hint}</p>
        <div class="empty-state-actions">${buttons.join(" ")}</div>
      </div>`;
  }

  function resetAllFilters() {
    if (!window.JobBoardsFilters) return;
    JobBoardsFilters.clear();
    if (mapCtrl) mapCtrl.clearAreaBounds();
    if (dateRangeCtrl) dateRangeCtrl.resetToFull();
  }

  function handleEmptyAction(action) {
    if (action === "exit-shared") {
      exitSharedPreviewMode();
      return;
    }
    const F = window.JobBoardsFilters;
    if (!F) return;
    if (action === "show-older") {
      if (F.isRecentFilterActive()) F.toggleRecentFilter();
    } else if (action === "clear-search") {
      clearAllSearchTerms();
    } else if (action === "clear-area") {
      const area = F.getAreaFilter();
      if (area) F.remove(area.id);
      if (mapCtrl) mapCtrl.clearAreaBounds();
    } else if (action === "reset") {
      resetAllFilters();
    }
  }

  function updateMapFootnote(highlightJob) {
    const footnote = document.getElementById("map-footnote");
    const detail = document.getElementById("map-footnote-detail");
    if (!footnote) return;

    if (highlightJob) {
      const job = typeof highlightJob === "object"
        ? highlightJob
        : allJobsCache.find((j) => j.id === highlightJob);
      if (job && detail) {
        const status = jobMapStatus(job);
        const place = [job.institution, job.location].filter(Boolean).join(", ");
        if (status === "pending") {
          detail.textContent = `${place} has not been geographically resolved yet.`;
        } else if (status === "unresolved") {
          detail.textContent = `${place} could not be matched to reliable coordinates. The listing remains searchable by institution and location text.`;
        } else {
          detail.textContent = "";
          detail.hidden = true;
          return;
        }
        detail.hidden = false;
        return;
      }
    }

    if (detail && !highlightJob) {
      detail.textContent = "";
      detail.hidden = true;
    }

    const filtered = JobBoardsStaticQuery.filterJobs(allJobsCache, getFilterOpts());
    const { onMap, unresolved, pending, total } = filteredMapBreakdown(filtered);
    const offMap = total - onMap;
    const filterCount = window.JobBoardsFilters?.getStack().length || 0;
    const hasArea = !!window.JobBoardsFilters?.getAreaFilter();
    const listCount = listJobsForDisplay().length;

    if (sharedPreviewMode) {
      const sharedJobs = listJobsForDisplay();
      const sharedBreak = filteredMapBreakdown(sharedJobs);
      footnote.textContent = sharedJobs.length
        ? `${sharedBreak.onMap.toLocaleString()} of ${sharedJobs.length.toLocaleString()} shared listings mapped`
        : "Shared shortlist — no jobs to map";
      if (detail) {
        detail.textContent = "Map shows the shared shortlist preview, not your personal shortlist.";
        detail.hidden = false;
      }
      return;
    }

    if (hasArea) {
      footnote.textContent = listCount
        ? `${listCount} in the selected map area`
          + (total > listCount ? ` (${total - listCount} matching outside this area or unmapped)` : "")
        : total
          ? `${total} matching, none with a map pin in this area`
          : "No jobs match the current filters";
      if (detail && offMap > 0 && !listCount) {
        detail.textContent = describeUnmappedCounts(unresolved, pending);
        detail.hidden = !detail.textContent;
      }
      return;
    }

    if (!total) {
      footnote.textContent = "No jobs match the current filters";
      return;
    }

    const campus = geoSummary && filterCount === 0 ? (geoSummary.jobs_campus_precision || 0) : 0;
    const city = geoSummary && filterCount === 0 ? (geoSummary.jobs_city_precision || 0) : 0;
    if (filterCount === 0 && (campus || city) && onMap === (geoSummary.jobs_on_map || onMap)) {
      const bits = [];
      if (campus) bits.push(`${campus.toLocaleString()} campus`);
      if (city) bits.push(`${city.toLocaleString()} city`);
      footnote.textContent = `${onMap.toLocaleString()} of ${total.toLocaleString()} listings mapped`
        + (bits.length ? ` (${bits.join(", ")})` : "");
    } else {
      footnote.textContent = `${onMap.toLocaleString()} of ${total.toLocaleString()} listings mapped`;
    }

    if (!onMap) {
      if (detail) {
        detail.textContent = describeUnmappedCounts(unresolved, pending);
        detail.hidden = !detail.textContent;
      }
      return;
    }

    if (detail && offMap > 0) {
      detail.textContent = describeUnmappedCounts(unresolved, pending);
      detail.hidden = !detail.textContent;
    } else if (detail && geoSummary && geoSummary.jobs_unmapped > 0 && filterCount === 0) {
      detail.textContent = describeUnmappedCounts(
        geoSummary.jobs_unresolved || 0,
        geoSummary.jobs_pending || 0
      );
      detail.hidden = !detail.textContent;
    }
  }

  function buildGroupedHtml(jobs) {
    const groupPosted = shouldGroupByPosted();
    const groupDeadline = shouldGroupByDeadline();
    if (!groupPosted && !groupDeadline) {
      return jobs.map((j) => renderJobCard(j, { hidePosted: false })).join("");
    }

    let html = "";
    let lastKey = null;
    for (const job of jobs) {
      let key;
      let heading;
      if (groupPosted) {
        const parts = postedLocalParts(job);
        key = parts?.key || "unknown";
        heading = parts ? formatGroupHeading(parts) : "Unknown date";
      } else {
        key = deadlineGroupKey(job);
        heading = deadlineGroupHeading(key);
      }
      if (key !== lastKey) {
        html += `<div class="date-group-heading" role="presentation">${esc(heading)}</div>`;
        lastKey = key;
      }
      html += renderJobCard(job, { hidePosted: groupPosted });
    }
    return html;
  }

  function renderJobsList(list, jobs, gen, onDone) {
    const CHUNK = 40;
    let index = 0;
    list.innerHTML = "";
    const group = shouldGroupByPosted() || shouldGroupByDeadline();
    if (group) {
      // Group headings require sequential paint; chunk whole HTML string.
      const html = buildGroupedHtml(jobs);
      function paint() {
        if (gen !== listPaintGen) return;
        list.innerHTML = html;
        if (typeof onDone === "function") onDone();
      }
      requestAnimationFrame(paint);
      return;
    }
    function paint() {
      if (gen !== listPaintGen) return;
      const end = Math.min(index + CHUNK, jobs.length);
      list.insertAdjacentHTML("beforeend", jobs.slice(index, end).map((j) => renderJobCard(j)).join(""));
      index = end;
      if (index < jobs.length) requestAnimationFrame(paint);
      else if (typeof onDone === "function") onDone();
    }
    requestAnimationFrame(paint);
  }

  function applyDisplay(opts = {}) {
    const list = document.getElementById("jobs-list");
    if (!list) return;
    const gen = ++listPaintGen;

    const listJobs = listJobsForDisplay();
    const hasArea = !!window.JobBoardsFilters?.getAreaFilter();

    if (!listJobs.length) {
      list.innerHTML = emptyListMessage(hasArea);
      restoreListScrollState(gen);
    } else {
      renderJobsList(list, listJobs, gen, () => restoreListScrollState(gen));
    }

    updateResultCount(listJobs.length);
    refreshShortlistMenu();

    if (mapCtrl) {
      const urlFocus = new URLSearchParams(window.location.search).get("focus");
      const focusId = opts.focusId || urlFocus;
      mapCtrl.setMarkers(getMapJobsForList(), {
        focusId: focusId || undefined,
        skipFit: !!(hasArea || focusId),
      });
      if (isNarrow() && currentView === "list") mapNeedsRefit = true;
      if (focusId && focusJobOnMap(focusId, { openPopup: !isNarrow() })) {
        setFocusedCard(focusId);
        if (isNarrow() && !initialFocusHandled) {
          initialFocusHandled = true;
          setMobileView("map");
        }
      } else if (focusedJobId && !mapCtrl.hasJob(focusedJobId)) {
        setFocusedCard(null);
      }
    }

    updateMapFootnote();
  }

  /* ------------------------------------------------------------------ */
  /* Clause rows & filter stack                                          */
  /* ------------------------------------------------------------------ */

  function clauseRowHtml(f, idx, total) {
    const src = f.source || "all";
    const isLast = idx >= total - 1;
    const join = isLast
      ? ""
      : `
        <select class="select select-sm clause-join" data-clause-field="join" aria-label="AND or OR" title="Combines this row with the next one">
          <option value="OR"${f.join !== "AND" ? " selected" : ""}>OR</option>
          <option value="AND"${f.join === "AND" ? " selected" : ""}>AND</option>
        </select>`;
    return `
      <div class="clause-row" data-clause-id="${escAttr(f.id)}">
        <button type="button" class="clause-drag" aria-label="Reorder" title="Drag to reorder">⠿</button>
        <div class="clause-phrase-wrap">
          <input type="text" class="clause-phrase" data-clause-field="phrase" value="${escAttr(f.phrase || "")}" placeholder="Phrase" autocomplete="off" aria-label="Phrase" aria-autocomplete="list" aria-controls="search-suggest">
        </div>
        <select class="select select-sm clause-source" data-clause-field="source" aria-label="Source">
          <option value="all"${src === "all" ? " selected" : ""}>All</option>
          <option value="ecoevojobs"${src === "ecoevojobs" ? " selected" : ""}>ecoevojobs</option>
          <option value="evoldir"${src === "evoldir" ? " selected" : ""}>EvolDir</option>
        </select>${join}
        <span class="clause-move">
          <button type="button" class="clause-move-up" data-clause-id="${escAttr(f.id)}" aria-label="Move up" title="Move up"${idx === 0 ? " disabled" : ""}>↑</button>
          <button type="button" class="clause-move-down" data-clause-id="${escAttr(f.id)}" aria-label="Move down" title="Move down"${isLast ? " disabled" : ""}>↓</button>
        </span>
        <button type="button" class="clause-remove" data-filter-id="${escAttr(f.id)}" aria-label="Remove">×</button>
      </div>`;
  }

  function renderClauseList(clauses) {
    const el = document.getElementById("clause-list");
    if (!el) return;
    const ids = clauses.map((c) => c.id).join(",");
    const active = document.activeElement;
    const editing = el.contains(active);
    if (el.dataset.ids === ids) {
      clauses.forEach((c) => {
        const row = el.querySelector(`[data-clause-id="${c.id}"]`);
        if (!row) return;
        row.querySelectorAll("[data-clause-field]").forEach((input) => {
          if (editing && (input === active || input.contains(active))) return;
          const field = input.dataset.clauseField;
          const next = field === "phrase" ? c.phrase || ""
            : field === "source" ? (c.source || "all")
            : field === "join" ? (c.join === "AND" ? "AND" : "OR")
            : null;
          if (next != null && input.value !== next) input.value = next;
        });
      });
      return;
    }
    const firstPaint = el.dataset.ready !== "1";
    el.dataset.ready = "1";
    el.dataset.ids = ids;
    if (!clauses.length) {
      el.innerHTML = "";
      focusNewClause = false;
      return;
    }
    el.innerHTML = clauses.map((c, i) => clauseRowHtml(c, i, clauses.length)).join("");
    if (!firstPaint && focusNewClause) {
      el.querySelector(".clause-row:last-child .clause-phrase")?.focus();
    }
    focusNewClause = false;
  }

  function renderFilterStack(filters) {
    const el = document.getElementById("filter-stack");
    const clearBtn = document.getElementById("filter-stack-clear");
    const clauses = filters.filter((f) => f.type === "clause");
    const chips = filters.filter((f) => f.type !== "clause" && f.type !== "open" && f.type !== "recent");
    renderClauseList(clauses);
    if (el) {
      el.innerHTML = chips
        .map(
          (f) => `
      <span class="filter-chip filter-chip-${escAttr(f.type)}">
        <span class="filter-chip-value">${esc(f.type === "area" ? "Map area" : f.label)}</span>
        <button type="button" class="filter-chip-remove" data-filter-id="${escAttr(f.id)}" aria-label="Remove">×</button>
      </span>`
        )
        .join("");
    }
    if (clearBtn) {
      const pristine = filters.length === 1 && filters[0].type === "clause" && isBlankClause(filters[0]);
      clearBtn.disabled = pristine;
    }
  }

  function advancedFilterCount(filters) {
    const clauses = filters.filter((f) => f.type === "clause");
    const chips = filters.filter((f) => f.type !== "clause" && f.type !== "open" && f.type !== "recent");
    return Math.max(0, clauses.length - 1) + chips.length;
  }

  function updateFiltersBadge(filters) {
    const badge = document.getElementById("filters-badge");
    const count = advancedFilterCount(filters);
    if (badge) {
      badge.textContent = String(count);
      badge.hidden = count === 0;
    }
    return count;
  }

  function patchClauseFromInput(input) {
    const row = input.closest(".clause-row");
    const field = input.dataset.clauseField;
    if (!row || !field || !window.JobBoardsFilters) return;
    const existing = JobBoardsFilters.getStack().find((f) => f.id === row.dataset.clauseId);
    if (!existing) return;
    const prev = field === "phrase" ? String(existing.phrase || "").trim() : String(existing[field] || "");
    const next = field === "phrase" ? String(input.value || "").trim() : String(input.value || "");
    if (prev === next) return;
    JobBoardsFilters.updateClause(row.dataset.clauseId, { [field]: input.value });
  }

  function moveClauseBy(id, delta) {
    if (!window.JobBoardsFilters) return;
    const clauses = getClauses();
    const idx = clauses.findIndex((c) => c.id === id);
    const target = clauses[idx + delta];
    if (idx < 0 || !target) return;
    JobBoardsFilters.moveClause(id, target.id);
  }

  function wireClauseList() {
    const el = document.getElementById("clause-list");
    if (!el || el.dataset.wired === "1") return;
    el.dataset.wired = "1";
    let dragId = null;
    let phraseTimer = null;

    el.addEventListener("input", (e) => {
      const input = e.target.closest("[data-clause-field]");
      if (!input) return;
      if (input.dataset.clauseField === "phrase") {
        clearTimeout(phraseTimer);
        phraseTimer = setTimeout(() => patchClauseFromInput(input), 180);
      }
    });
    el.addEventListener("change", (e) => {
      const input = e.target.closest("[data-clause-field]");
      if (!input) return;
      if (input.dataset.clauseField === "phrase") clearTimeout(phraseTimer);
      patchClauseFromInput(input);
    });
    el.addEventListener("focusout", (e) => {
      const input = e.target.closest("[data-clause-field='phrase']");
      if (!input) return;
      clearTimeout(phraseTimer);
      patchClauseFromInput(input);
    });
    el.addEventListener("click", (e) => {
      const up = e.target.closest(".clause-move-up");
      if (up) {
        moveClauseBy(up.dataset.clauseId, -1);
        return;
      }
      const down = e.target.closest(".clause-move-down");
      if (down) {
        moveClauseBy(down.dataset.clauseId, 1);
        return;
      }
      const btn = e.target.closest(".clause-remove");
      if (!btn || !window.JobBoardsFilters) return;
      JobBoardsFilters.remove(btn.dataset.filterId);
    });
    el.addEventListener("mousedown", (e) => {
      const handle = e.target.closest(".clause-drag");
      const row = e.target.closest(".clause-row");
      if (handle && row) row.draggable = true;
    });
    window.addEventListener("mouseup", () => {
      if (dragId) return;
      el.querySelectorAll(".clause-row[draggable='true']").forEach((r) => {
        r.draggable = false;
      });
    });
    el.addEventListener("dragstart", (e) => {
      const row = e.target.closest(".clause-row");
      if (!row) return;
      dragId = row.dataset.clauseId;
      row.classList.add("is-dragging");
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", dragId);
    });
    el.addEventListener("dragend", (e) => {
      const row = e.target.closest(".clause-row");
      if (row) {
        row.draggable = false;
        row.classList.remove("is-dragging");
      }
      el.querySelectorAll(".clause-row.is-drag-over").forEach((r) => r.classList.remove("is-drag-over"));
      dragId = null;
    });
    el.addEventListener("dragover", (e) => {
      e.preventDefault();
      const row = e.target.closest(".clause-row");
      el.querySelectorAll(".clause-row").forEach((r) => r.classList.toggle("is-drag-over", r === row));
    });
    el.addEventListener("drop", (e) => {
      e.preventDefault();
      const row = e.target.closest(".clause-row");
      if (row && dragId && window.JobBoardsFilters) {
        JobBoardsFilters.moveClause(dragId, row.dataset.clauseId);
      }
    });

    document.getElementById("clause-add-btn")?.addEventListener("click", addClause);
  }

  function addClause() {
    if (!window.JobBoardsFilters) return;
    openAdvanced();
    const clauses = getClauses();
    const blankExtra = clauses.slice(1).find(isBlankClause);
    if (blankExtra) {
      document
        .querySelector(`#clause-list [data-clause-id="${blankExtra.id}"] .clause-phrase`)
        ?.focus();
      return;
    }
    // JobBoardsFilters.add() reuses a blank clause (the first one is often blank
    // now that the primary search lives in the toolbar), so insert one explicitly.
    const stack = JobBoardsFilters.getStack();
    let lastClause = -1;
    stack.forEach((f, i) => {
      if (f.type === "clause") lastClause = i;
    });
    focusNewClause = true;
    stack.splice(lastClause + 1, 0, { type: "clause", phrase: "", source: "all", join: "OR" });
    JobBoardsFilters.setStack(stack);
  }

  /* ------------------------------------------------------------------ */
  /* Primary search, source filter, progressive disclosure               */
  /* ------------------------------------------------------------------ */

  function phraseClauses() {
    return getClauses().filter((c) => String(c.phrase || "").trim());
  }

  function cancelPrimaryDebounce() {
    clearTimeout(primaryTimer);
    primaryTimer = null;
  }

  function setDraftSearchPhrase(value, { refresh = true } = {}) {
    draftSearchPhrase = String(value || "");
    const input = document.getElementById("primary-search");
    if (input && input.value !== draftSearchPhrase) input.value = draftSearchPhrase;
    syncPrimaryClear();
    if (refresh && jobsLoadedOnce) applyDisplay();
  }

  function clearDraftSearch({ refresh = true } = {}) {
    cancelPrimaryDebounce();
    window.JobBoardsSearchSuggest?.hide?.();
    setDraftSearchPhrase("", { refresh });
  }

  function clearAllSearchTerms() {
    cancelPrimaryDebounce();
    window.JobBoardsSearchSuggest?.hide?.();
    draftSearchPhrase = "";
    const input = document.getElementById("primary-search");
    if (input) input.value = "";
    if (window.JobBoardsFilters?.clearSearchPhrases) {
      JobBoardsFilters.clearSearchPhrases();
    } else {
      applyDisplay();
    }
    syncPrimaryClear();
    renderSearchTokens();
  }

  function commitSearchPhrase(raw) {
    cancelPrimaryDebounce();
    if (!window.JobBoardsFilters) return false;
    const value = String(raw || "").trim();
    if (!value) {
      clearDraftSearch({ refresh: true });
      return false;
    }
    const exists = phraseClauses().some(
      (c) => String(c.phrase || "").trim().toLowerCase() === value.toLowerCase()
    );
    draftSearchPhrase = "";
    const input = document.getElementById("primary-search");
    if (input) input.value = "";
    syncPrimaryClear();
    if (exists) {
      window.JobBoardsSearchSuggest?.hide?.();
      renderSearchTokens();
      if (jobsLoadedOnce) applyDisplay();
      return false;
    }
    const mode = JobBoardsFilters.getPhraseClauseJoinMode?.() || "OR";
    const join = mode === "AND" ? "AND" : "OR";
    const committed = phraseClauses();
    if (committed.length) {
      JobBoardsFilters.setAllClauseJoins?.(join);
    }
    JobBoardsFilters.add({ type: "clause", phrase: value, source: "all", join });
    window.JobBoardsSearchSuggest?.hide?.();
    return true;
  }

  function removeSearchToken(id) {
    cancelPrimaryDebounce();
    if (!window.JobBoardsFilters || !id) return;
    JobBoardsFilters.remove(id);
  }

  function editSearchToken(id) {
    const clause = getClauses().find((c) => c.id === id);
    if (!clause) return;
    const phrase = String(clause.phrase || "").trim();
    cancelPrimaryDebounce();
    JobBoardsFilters.remove(id);
    setDraftSearchPhrase(phrase, { refresh: true });
    const input = document.getElementById("primary-search");
    input?.focus();
    input?.setSelectionRange?.(phrase.length, phrase.length);
  }

  function renderSearchTokens() {
    const host = document.getElementById("search-tokens");
    const modeEl = document.getElementById("search-match-mode");
    const wrap = document.getElementById("primary-search-wrap");
    if (!host) return;
    const phrases = phraseClauses();
    const maxVisible = isNarrow() ? 2 : 4;
    const hiddenCount = searchTokensExpanded ? 0 : Math.max(0, phrases.length - maxVisible);
    const visible = searchTokensExpanded ? phrases : phrases.slice(0, maxVisible);
    host.innerHTML = visible
      .map(
        (c) => `
      <span class="search-token" data-clause-id="${escAttr(c.id)}">
        <button type="button" class="search-token-label" data-edit-token="${escAttr(c.id)}" title="Edit search term">${esc(c.phrase)}</button>
        <button type="button" class="search-token-remove" data-remove-token="${escAttr(c.id)}" aria-label="Remove ${escAttr(c.phrase)}">×</button>
      </span>`
      )
      .join("");
    if (hiddenCount > 0) {
      host.insertAdjacentHTML(
        "beforeend",
        `<button type="button" class="search-token-more" id="search-token-more">+${hiddenCount} more</button>`
      );
    } else if (searchTokensExpanded && phrases.length > maxVisible) {
      host.insertAdjacentHTML(
        "beforeend",
        `<button type="button" class="search-token-more" id="search-token-more">Show less</button>`
      );
    }
    if (wrap) wrap.classList.toggle("has-tokens", phrases.length > 0);
    if (modeEl) {
      const show = phrases.length >= 2;
      modeEl.hidden = !show;
      if (show) {
        const mode = JobBoardsFilters.getPhraseClauseJoinMode?.() || "OR";
        modeEl.querySelectorAll("[data-join]").forEach((btn) => {
          const on = mode !== "mixed" && btn.dataset.join === mode;
          btn.classList.toggle("is-active", on);
          btn.setAttribute("aria-pressed", on ? "true" : "false");
        });
        if (mode === "mixed") {
          modeEl.querySelectorAll("[data-join]").forEach((btn) => {
            btn.classList.remove("is-active");
            btn.setAttribute("aria-pressed", "false");
          });
        }
      }
    }
    syncPrimaryClear();
  }

  function syncPrimaryClear() {
    const input = document.getElementById("primary-search");
    const clear = document.getElementById("primary-search-clear");
    if (!clear) return;
    const hasDraft = !!(input && input.value.trim());
    const hasTokens = phraseClauses().length > 0;
    clear.hidden = !(hasDraft || hasTokens);
  }

  function scheduleDraftFilter() {
    cancelPrimaryDebounce();
    primaryTimer = setTimeout(() => {
      if (searchIsComposing) return;
      const input = document.getElementById("primary-search");
      setDraftSearchPhrase(input?.value || "", { refresh: true });
    }, 180);
  }

  function wirePrimarySearch() {
    const input = document.getElementById("primary-search");
    const clear = document.getElementById("primary-search-clear");
    const tokens = document.getElementById("search-tokens");
    const modeEl = document.getElementById("search-match-mode");
    if (!input) return;

    window.JobBoardsCommitPrimarySearch = commitSearchPhrase;

    input.addEventListener("compositionstart", () => {
      searchIsComposing = true;
    });
    input.addEventListener("compositionend", () => {
      searchIsComposing = false;
      scheduleDraftFilter();
    });
    input.addEventListener("input", () => {
      syncPrimaryClear();
      if (searchIsComposing) return;
      scheduleDraftFilter();
    });
    // Native type=search clear control (when shown by the browser).
    input.addEventListener("search", () => {
      if (searchIsComposing) return;
      cancelPrimaryDebounce();
      setDraftSearchPhrase(input.value, { refresh: true });
      window.JobBoardsSearchSuggest?.hide?.();
    });
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        if (window.JobBoardsSearchSuggest?.consumeEnter?.(e)) return;
        e.preventDefault();
        commitSearchPhrase(input.value);
        input.focus();
        return;
      }
      if (e.key === "Backspace" && !input.value && !searchIsComposing) {
        const phrases = phraseClauses();
        if (!phrases.length) return;
        e.preventDefault();
        removeSearchToken(phrases[phrases.length - 1].id);
      }
    });

    // mousedown + preventDefault avoids blur/commit races before click.
    clear?.addEventListener("mousedown", (e) => e.preventDefault());
    clear?.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      clearAllSearchTerms();
      input.focus();
    });

    tokens?.addEventListener("click", (e) => {
      const more = e.target.closest("#search-token-more");
      if (more) {
        searchTokensExpanded = !searchTokensExpanded;
        renderSearchTokens();
        return;
      }
      const remove = e.target.closest("[data-remove-token]");
      if (remove) {
        e.preventDefault();
        e.stopPropagation();
        removeSearchToken(remove.getAttribute("data-remove-token"));
        return;
      }
      const edit = e.target.closest("[data-edit-token]");
      if (edit) {
        e.preventDefault();
        editSearchToken(edit.getAttribute("data-edit-token"));
      }
    });

    modeEl?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-join]");
      if (!btn || !window.JobBoardsFilters?.setAllClauseJoins) return;
      JobBoardsFilters.setAllClauseJoins(btn.dataset.join);
    });
  }

  function wireSourceFilter() {
    const sel = document.getElementById("source-filter");
    if (!sel) return;
    sel.addEventListener("change", () => {
      if (!window.JobBoardsFilters) return;
      const value = SOURCE_KEYS.includes(sel.value) ? sel.value : "all";
      const first = getClauses()[0];
      if (first) JobBoardsFilters.updateClause(first.id, { source: value });
      else JobBoardsFilters.add({ type: "clause", phrase: "", source: value });
    });
  }

  function wirePositionFilter() {
    const sel = document.getElementById("position-filter");
    if (!sel) return;
    sel.addEventListener("change", () => {
      if (!window.JobBoardsFilters?.setPositionFilter) return;
      JobBoardsFilters.setPositionFilter(sel.value || "all");
    });
  }

  function wireLocationFilter() {
    const sel = document.getElementById("location-filter");
    if (!sel) return;
    sel.addEventListener("change", () => {
      if (!window.JobBoardsFilters?.setLocationFilter) return;
      JobBoardsFilters.setLocationFilter(sel.value || "all");
    });
  }

  function syncPrimaryControls(filters) {
    const clauses = filters.filter((f) => f.type === "clause");
    const first = clauses[0];
    const input = document.getElementById("primary-search");
    // Primary input shows uncommitted draft only — never overwrite from the first clause.
    if (input && document.activeElement !== input) {
      if (input.value !== draftSearchPhrase) input.value = draftSearchPhrase;
    }
    renderSearchTokens();
    syncPrimaryClear();
    const sel = document.getElementById("source-filter");
    if (sel) {
      const src = first && SOURCE_KEYS.includes(first.source) ? first.source : "all";
      if (sel.value !== src) sel.value = src;
    }
    const posSel = document.getElementById("position-filter");
    if (posSel) {
      const pos = filters.find((f) => f.type === "position");
      const want = pos?.value || "all";
      if (posSel.value !== want) posSel.value = want;
    }
    const locSel = document.getElementById("location-filter");
    if (locSel) {
      const loc = filters.find((f) => f.type === "location");
      const want = loc?.value || "all";
      if (locSel.value !== want) locSel.value = want;
    }
  }

  function setAdvancedOpen(open) {
    const adv = document.getElementById("query-advanced");
    const btn = document.getElementById("filters-toggle");
    if (adv) adv.hidden = !open;
    if (btn) {
      btn.setAttribute("aria-expanded", open ? "true" : "false");
      btn.classList.toggle("is-active", open);
    }
  }

  function openAdvanced() {
    const sheet = document.getElementById("filters-sheet");
    if (isNarrow() && sheet && typeof sheet.showModal === "function") {
      openFiltersSheet();
    } else {
      setAdvancedOpen(true);
    }
  }

  function openFiltersSheet() {
    const sheet = document.getElementById("filters-sheet");
    const body = document.getElementById("filters-sheet-body");
    const adv = document.getElementById("query-advanced");
    if (!sheet || !body || !adv || typeof sheet.showModal !== "function") return;
    if (sheet.open) return;
    sheetOrigin = { parent: adv.parentNode, next: adv.nextSibling };
    const hint = body.querySelector(".filters-sheet-hint");
    if (hint) hint.hidden = true;
    body.appendChild(adv);
    adv.hidden = false;
    document.getElementById("filters-toggle")?.setAttribute("aria-expanded", "true");
    sheet.showModal();
  }

  function restoreAdvancedFromSheet() {
    const adv = document.getElementById("query-advanced");
    const body = document.getElementById("filters-sheet-body");
    if (adv && sheetOrigin?.parent) {
      sheetOrigin.parent.insertBefore(adv, sheetOrigin.next || null);
    }
    sheetOrigin = null;
    const hint = body?.querySelector(".filters-sheet-hint");
    if (hint) hint.hidden = false;
    setAdvancedOpen(false);
  }

  function wireFiltersUi() {
    const toggle = document.getElementById("filters-toggle");
    const adv = document.getElementById("query-advanced");
    const sheet = document.getElementById("filters-sheet");

    toggle?.addEventListener("click", () => {
      if (isNarrow() && sheet && typeof sheet.showModal === "function") {
        if (sheet.open) sheet.close();
        else openFiltersSheet();
        return;
      }
      setAdvancedOpen(adv ? adv.hidden : true);
    });

    if (sheet) {
      sheet.addEventListener("close", restoreAdvancedFromSheet);
      document.getElementById("filters-sheet-close")?.addEventListener("click", () => sheet.close());
      document.getElementById("filters-sheet-apply")?.addEventListener("click", () => sheet.close());
      document.getElementById("filters-sheet-reset")?.addEventListener("click", resetAllFilters);
      sheet.addEventListener("click", (e) => {
        if (e.target === sheet) sheet.close();
      });
    }

    const datesBtn = document.getElementById("dates-toggle");
    const datePanel = document.getElementById("date-range-panel");
    datesBtn?.addEventListener("click", () => {
      if (!datePanel) return;
      setDatesOpen(datePanel.hidden);
    });
  }

  /* ------------------------------------------------------------------ */
  /* Map, focus, mobile view switch                                      */
  /* ------------------------------------------------------------------ */

  function restoreMapAreaFromFilters() {
    if (!mapCtrl || !window.JobBoardsFilters) return;
    const area = JobBoardsFilters.getAreaFilter();
    if (area?.bounds) mapCtrl.setAreaBounds(area.bounds);
    else mapCtrl.clearAreaBounds();
  }

  function setMobileView(view, opts = {}) {
    const next = view === "map" ? "map" : "list";
    const body = document.body;
    const changed = next !== currentView;
    if (changed && next === "map") listScrollY = window.scrollY || 0;
    currentView = next;
    body.classList.toggle("view-map", next === "map");
    body.classList.toggle("view-list", next === "list");

    const listBtn = document.getElementById("view-list-btn");
    const mapBtn = document.getElementById("view-map-btn");
    [[listBtn, "list"], [mapBtn, "map"]].forEach(([btn, name]) => {
      if (!btn) return;
      const on = name === next;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", on ? "true" : "false");
    });

    if (!changed && !opts.force) return;

    if (next === "map") {
      window.scrollTo(0, 0);
      requestAnimationFrame(() => {
        if (!mapCtrl) return;
        mapCtrl.invalidateSize();
        const hasArea = !!window.JobBoardsFilters?.getAreaFilter();
        const focusId =
          opts.focusId ||
          focusedJobId ||
          new URLSearchParams(window.location.search).get("focus") ||
          undefined;
        // Re-paint markers after the panel becomes visible so clusters get a real size.
        setTimeout(() => {
          if (!mapCtrl) return;
          mapCtrl.invalidateSize();
          if (typeof mapCtrl.resetFit === "function" && !hasArea && !focusId) {
            mapCtrl.resetFit();
          }
          mapCtrl.setMarkers(getMapJobsForList(), {
            focusId: focusId || undefined,
            skipFit: !!(hasArea || focusId),
          });
          if (focusId) focusJobOnMap(focusId, { openPopup: true });
          mapNeedsRefit = false;
        }, 160);
      });
    } else {
      requestAnimationFrame(() => {
        window.scrollTo(0, listScrollY);
        if (opts.scrollToJobId) {
          const wrap = document.querySelector(
            `#jobs-list .job-card-wrap[data-job-id="${CSS.escape(opts.scrollToJobId)}"]`
          );
          wrap?.scrollIntoView({ block: "center" });
        }
      });
    }
  }

  function wireViewSwitch() {
    document.body.classList.add(currentView === "map" ? "view-map" : "view-list");
    document.getElementById("view-list-btn")?.addEventListener("click", () => setMobileView("list"));
    document.getElementById("view-map-btn")?.addEventListener("click", () => setMobileView("map"));
    document.getElementById("map-mobile-preview")?.addEventListener("click", (e) => {
      const showList = e.target.closest(".map-preview-list");
      if (showList) {
        const id = showList.dataset.jobId;
        setMobileView("list", { scrollToJobId: id });
        return;
      }
      if (e.target.closest(".map-preview-close")) setFocusedCard(null);
    });
  }

  function updateMapPreview() {
    const box = document.getElementById("map-mobile-preview");
    if (!box) return;
    const job = focusedJobId ? allJobsCache.find((j) => j.id === focusedJobId) : null;
    if (!job) {
      box.hidden = true;
      box.innerHTML = "";
      return;
    }
    box.innerHTML = `
      <div class="job-card-wrap map-preview-card" data-job-id="${escAttr(job.id)}">
        <div class="job-card">${jobCardMainHtml(job)}</div>
        <div class="map-preview-actions">
          <a class="control-btn control-btn-primary map-preview-view" href="${escAttr(jobDetailHref(job.id))}">View job</a>
          <button type="button" class="control-btn control-btn-ghost map-preview-list" data-job-id="${escAttr(job.id)}">Show in list</button>
          <button type="button" class="control-btn control-btn-ghost map-preview-close" aria-label="Dismiss">×</button>
        </div>
      </div>`;
    box.hidden = false;
  }

  function setFocusedCard(jobId) {
    focusedJobId = jobId || null;
    document.querySelectorAll("#jobs-list .job-card-wrap").forEach((wrap) => {
      wrap.classList.toggle("is-map-focused", !!jobId && wrap.dataset.jobId === jobId);
    });
    updateMapPreview();
  }

  function focusJobOnMap(jobId, opts = {}) {
    if (!mapCtrl || !jobId) return false;
    if (mapCtrl.hasJob(jobId)) {
      mapCtrl.focusJob(jobId, opts.zoom || 12, opts.openPopup !== false);
      setFocusedCard(jobId);
      return true;
    }
    return false;
  }

  function wireJobsListMapEvents() {
    const list = document.getElementById("jobs-list");
    if (!list || list.dataset.mapWired === "1") return;
    list.dataset.mapWired = "1";

    list.addEventListener("click", (e) => {
      const action = e.target.closest("[data-empty-action]");
      if (action) {
        e.preventDefault();
        handleEmptyAction(action.dataset.emptyAction);
        return;
      }
      const instBtn = e.target.closest(".job-card-institution-btn");
      if (instBtn) {
        e.preventDefault();
        e.stopPropagation();
        const name = instBtn.getAttribute("data-institution");
        if (name && window.JobBoardsFilters?.setInstitutionFilter) {
          if (sharedPreviewMode) exitSharedPreviewMode({ skipRestore: true });
          if (shortlistMode) exitShortlistMode();
          JobBoardsFilters.setInstitutionFilter(name);
        }
        return;
      }
      const bookmark = e.target.closest(".job-card-bookmark");
      if (bookmark) {
        e.preventDefault();
        e.stopPropagation();
        const jobId = bookmark.dataset.jobId;
        window.JobBoardsShortlist?.toggle(jobId);
        if (shortlistMode && !window.JobBoardsShortlist?.size()) exitShortlistMode();
        else applyDisplay();
        return;
      }
      const btn = e.target.closest(".job-card-locate");
      if (!btn) return;
      e.preventDefault();
      e.stopPropagation();
      const jobId = btn.dataset.jobId;
      if (isNarrow() && mapCtrl && mapCtrl.hasJob(jobId)) {
        setMobileView("map");
        setFocusedCard(jobId);
        setTimeout(() => focusJobOnMap(jobId, { openPopup: false }), 180);
        return;
      }
      if (!focusJobOnMap(jobId)) {
        const job = allJobsCache.find((j) => j.id === jobId);
        if (job) updateMapFootnote(job);
      }
    });

    list.addEventListener("mouseover", (e) => {
      const wrap = e.target.closest(".job-card-wrap");
      if (!wrap || !mapCtrl) return;
      const jobId = wrap.dataset.jobId;
      if (jobId && mapCtrl.hasJob(jobId)) mapCtrl.highlightJob(jobId);
    });
  }

  function onAreaSelected(bounds) {
    if (!window.JobBoardsFilters) return;
    if (!bounds) {
      const area = JobBoardsFilters.getAreaFilter();
      if (area) JobBoardsFilters.remove(area.id);
      return;
    }
    JobBoardsFilters.add({
      type: "area",
      bounds: {
        south: bounds.getSouth(),
        west: bounds.getWest(),
        north: bounds.getNorth(),
        east: bounds.getEast(),
      },
    });
  }

  function syncSquareMapSize(opts) {
    if (!mapCtrl) return;
    if (typeof mapCtrl.invalidateSize === "function") mapCtrl.invalidateSize();
    if (opts?.refit && typeof mapCtrl.fitAll === "function") {
      setTimeout(() => mapCtrl.fitAll(8), 60);
    }
  }

  function initMapPanelFit() {
    // Square map area is CSS-driven; just keep Leaflet sized and fitted.
    syncSquareMapSize({ refit: true });
    window.addEventListener("resize", () => syncSquareMapSize({ refit: true }), { passive: true });
    setTimeout(() => syncSquareMapSize({ refit: true }), 400);
  }

  function initIndexMap() {
    const el = document.getElementById("job-map");
    if (el && window.JobBoardsMap && window.L) {
      mapCtrl = JobBoardsMap.create(el, {
        areaSelect: true,
        fullscreenTarget: el.closest(".map-panel"),
      });
      if (mapCtrl) {
        mapCtrl.onAreaSelected(onAreaSelected);
        if (typeof mapCtrl.setTheme === "function") mapCtrl.setTheme(currentTheme());
      }
    }
    initMapPanelFit();
    document.getElementById("filter-stack")?.addEventListener("click", (e) => {
      const btn = e.target.closest(".filter-chip-remove");
      if (!btn || !window.JobBoardsFilters) return;
      const filterId = btn.dataset.filterId;
      const removed = JobBoardsFilters.getStack().find((f) => f.id === filterId);
      JobBoardsFilters.remove(filterId);
      if (removed?.type === "date" && dateRangeCtrl) dateRangeCtrl.resetToFull();
    });
    document.getElementById("filter-stack-clear")?.addEventListener("click", resetAllFilters);
    const openToggle = document.getElementById("open-jobs-toggle");
    const recentToggle = document.getElementById("new-jobs-btn");
    openToggle?.addEventListener("change", () => {
      if (!window.JobBoardsFilters) return;
      const want = !!openToggle.checked;
      if (JobBoardsFilters.isOpenFilterActive() !== want) JobBoardsFilters.toggleOpenFilter();
    });
    recentToggle?.addEventListener("change", () => {
      if (!window.JobBoardsFilters) return;
      const want = !!recentToggle.checked;
      if (JobBoardsFilters.isRecentFilterActive() !== want) JobBoardsFilters.toggleRecentFilter();
    });
    // Also support legacy button clicks if markup differs
    if (openToggle && openToggle.type !== "checkbox") {
      openToggle.addEventListener("click", () => JobBoardsFilters?.toggleOpenFilter());
    }
    if (recentToggle && recentToggle.type !== "checkbox") {
      recentToggle.addEventListener("click", () => JobBoardsFilters?.toggleRecentFilter());
    }
    wireJobsListMapEvents();
    restoreMapAreaFromFilters();
  }

  function syncNewJobsButton() {
    const btn = document.getElementById("new-jobs-btn");
    if (!btn || !window.JobBoardsFilters) return;
    const active = JobBoardsFilters.isRecentFilterActive();
    if (btn.type === "checkbox") {
      btn.checked = active;
    } else {
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    }
  }

  /* ------------------------------------------------------------------ */
  /* Data loading                                                        */
  /* ------------------------------------------------------------------ */

  function scheduleReloadResults(opts = {}) {
    pendingReloadOpts = { ...(pendingReloadOpts || {}), ...opts };
    clearTimeout(reloadTimer);
    const delay = opts.immediate ? 0 : 180;
    reloadTimer = setTimeout(() => {
      const next = pendingReloadOpts;
      pendingReloadOpts = null;
      reloadResults(next || {});
    }, delay);
  }

  async function loadStaticDatasets() {
    const [jobsRes, mapRes, metaRes] = await Promise.all([
      fetch(JobBoardsDataUrl("jobs.json"), { cache: "no-store" }),
      fetch(JobBoardsDataUrl("map-jobs.json"), { cache: "no-store" }),
      fetch(JobBoardsDataUrl("meta.json"), { cache: "no-store" }),
    ]);
    if (!jobsRes.ok) throw new Error("jobs fetch failed");
    const jobsData = await jobsRes.json();
    const mapData = mapRes.ok ? await mapRes.json() : { jobs: [], mapped: 0, missing: 0 };
    const meta = metaRes.ok ? await metaRes.json() : {};
    updateStats(jobsData.stats || meta.stats || {});
    if (meta.last_fetched_at || jobsData.stats?.last_fetched_at) {
      setLastUpdatedText(formatLastUpdated(meta.last_fetched_at || jobsData.stats.last_fetched_at));
    }
    const note = document.getElementById("static-site-note");
    if (note && meta.generated_at) {
      note.textContent = formatLastUpdated(meta.generated_at);
    }
    allJobsCache = jobsData.jobs || [];
    allMapJobsCache = mapData.jobs || [];
    geoSummary = mapData.geo_summary || meta.map_summary || null;
    mapStats = {
      mapped: mapData.mapped || allMapJobsCache.length,
      missing: mapData.missing || 0,
      filteredTotal: allJobsCache.length,
    };
    jobsLoadedOnce = true;
    applySourceHealth(meta);
  }

  async function reloadResults(opts = {}) {
    const list = document.getElementById("jobs-list");
    const footnote = document.getElementById("map-footnote");
    if (!list || window.JobBoardsPage !== "index") return;

    if (resultsInFlight) {
      pendingReloadOpts = { ...(pendingReloadOpts || {}), ...opts };
      return;
    }

    const quiet = opts.quiet === true;
    const hasArea = !!window.JobBoardsFilters?.getAreaFilter();

    if (!quiet) {
      if (!jobsLoadedOnce) {
        if (!list.querySelector(".job-card")) {
          list.innerHTML = '<p class="empty-state">Loading jobs…</p>';
        }
        updateResultCount(null, true);
      } else {
        updateResultCount(listJobsForDisplay().length);
      }
    }

    if (opts.resetFit && mapCtrl && !hasArea) mapCtrl.resetFit();

    resultsInFlight = true;
    try {
      if (!jobsLoadedOnce) await loadStaticDatasets();
      if (pendingShareParse) {
        const parsed = pendingShareParse;
        pendingShareParse = null;
        if (parsed.ok || parsed.error === "malformed" || parsed.error === "oversized" || parsed.error === "empty-ids") {
          enterSharedPreviewMode(parsed);
        }
      } else if (sharedPreviewMode) {
        resolveSharedPreviewJobs();
      }
      applyDisplay({ focusId: opts.focusId });
    } catch {
      listPaintGen += 1;
      if (pendingShareParse || sharedPreviewMode) {
        sharedError = "load-failed";
        sharedPreviewMode = true;
        sharedPreviewJobs = [];
        refreshSharedBanner();
        list.innerHTML = emptyListMessage(false);
      } else {
        list.innerHTML = '<p class="empty-state">Failed to load jobs.</p>';
      }
      if (footnote) footnote.textContent = "Failed to load map data.";
      updateResultCount(0);
    } finally {
      resultsInFlight = false;
      if (pendingReloadOpts) {
        const next = pendingReloadOpts;
        pendingReloadOpts = null;
        scheduleReloadResults(next);
      }
    }
  }

  function onFiltersChanged(filters) {
    renderFilterStack(filters);
    syncPrimaryControls(filters);
    const advCount = updateFiltersBadge(filters);
    if (!filtersInitialised) {
      filtersInitialised = true;
      if (advCount > 0 && !isNarrow()) setAdvancedOpen(true);
    }
    const openToggle = document.getElementById("open-jobs-toggle");
    if (openToggle && window.JobBoardsFilters) {
      const active = JobBoardsFilters.isOpenFilterActive();
      if (openToggle.type === "checkbox") openToggle.checked = active;
      else {
        openToggle.classList.toggle("is-active", active);
        openToggle.setAttribute("aria-pressed", active ? "true" : "false");
      }
    }
    syncNewJobsButton();
    if (window.JobBoardsFilters) {
      const nextUrl = JobBoardsFilters.toUrl();
      replaceResultsUrl(nextUrl);
      try {
        const storeUrl =
          sharedPreviewMode && sharedFragment
            ? `${String(nextUrl).split("#")[0]}${sharedFragment.startsWith("#") ? sharedFragment : `#${sharedFragment}`}`
            : String(nextUrl).split("#")[0];
        sessionStorage.setItem("jobboards-last-results-url", storeUrl);
      } catch (_) {}
    }
    restoreMapAreaFromFilters();
    if (dateRangeCtrl) {
      const dateFilter = filters.find((f) => f.type === "date");
      dateRangeCtrl.setFromFilter(dateFilter || null);
    }
    syncViewBar();
    if (window.JobBoardsPage !== "index") return;
    if (jobsLoadedOnce) applyDisplay();
    scheduleReloadResults({
      resetFit: !JobBoardsFilters?.getAreaFilter(),
      immediate: !jobsLoadedOnce,
    });
  }

  /* ------------------------------------------------------------------ */
  /* CSV export                                                          */
  /* ------------------------------------------------------------------ */

  function csvEscape(value) {
    const s = value == null ? "" : String(value);
    if (/[",\r\n]/.test(s)) return `"${s.replace(/"/g, '""')}"`;
    return s;
  }

  function exportJobsCsv(jobs, filename) {
    if (!jobs.length) {
      window.alert("No jobs to export.");
      return;
    }
    const headers = [
      "Title",
      "Institution",
      "Location",
      "Position",
      "Sources",
      "Posted",
      "Apply by",
      "Days until deadline",
      "URL",
      "Detail URL",
    ];
    const rows = jobs.map((job) => [
      formulaSafe(job.subject_area || job.title || ""),
      formulaSafe(job.institution || ""),
      formulaSafe(job.location || ""),
      formulaSafe(job.rank_or_pi || job.position_type || ""),
      formulaSafe((job.sources || [job.source]).filter(Boolean).join("; ")),
      job.posted_at || job.posted_display || "",
      job.apply_by || job.apply_display || "",
      job.days_until != null ? job.days_until : "",
      job.url || "",
      typeof JobBoardsJobUrl === "function" ? JobBoardsJobUrl(job.id) : "",
    ]);
    const csv = [headers, ...rows].map((row) => row.map(csvEscape).join(",")).join("\r\n");
    const blob = new Blob(["\uFEFF", csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename || `eco-evo-jobs-${new Date().toISOString().slice(0, 10)}.csv`;
    link.click();
    URL.revokeObjectURL(url);
  }

  function formulaSafe(value) {
    const s = value == null ? "" : String(value);
    return /^[=+\-@]/.test(s) ? `'${s}` : s;
  }

  function exportVisibleJobsCsv() {
    exportJobsCsv(
      listJobsForDisplay(),
      `eco-evo-jobs-${new Date().toISOString().slice(0, 10)}.csv`
    );
  }

  /* ------------------------------------------------------------------ */
  /* Boot                                                                */
  /* ------------------------------------------------------------------ */

  if (themeToggle) {
    applyTheme(currentTheme());
    themeToggle.addEventListener("click", toggleTheme);
  }

  document.addEventListener("DOMContentLoaded", () => {
    wireSourcesAndMenus();
    wireGlobalDismiss();

    if (window.JobBoardsFilters) {
      const origToUrl = JobBoardsFilters.toUrl.bind(JobBoardsFilters);
      JobBoardsFilters.toUrl = function () {
        const raw = origToUrl();
        const qs = raw.startsWith("/?") ? raw.slice(2) : raw.replace(/^\//, "");
        return qs ? JobBoardsPageUrl(`index.html?${qs}`) : JobBoardsPageUrl("index.html");
      };
    }

    if (window.JobBoardsPage === "index") {
      // Capture share fragment before filter init replaceState can drop it.
      if (window.JobBoardsShortlist?.parseShareFragment) {
        const parsed = JobBoardsShortlist.parseShareFragment(window.location.hash);
        if (parsed.ok || ["malformed", "oversized", "empty-ids"].includes(parsed.error)) {
          pendingShareParse = parsed;
          sharedFragment = parsed.ok
            ? JobBoardsShortlist.shareFragmentForIds(parsed.ids)
            : window.location.hash;
          sharedPreviewMode = true;
          sharedError = parsed.ok ? null : parsed.error;
          sharedInvalidCount = parsed.invalid || 0;
          sharedPreviewIds = parsed.ids || [];
        }
      }
      wireListScrollMemory();
      initIndexMap();
      wireClauseList();
      wirePrimarySearch();
      wireSourceFilter();
      wirePositionFilter();
      wireLocationFilter();
      wireFiltersUi();
      wireViewSwitch();
      if (window.JobBoardsDateRange) {
        dateRangeCtrl = JobBoardsDateRange.create(document.getElementById("date-range-panel"));
      }
      wireViewBar();
      wireRssMenu();
      wireShortlist();
      if (window.JobBoardsFilters) {
        applyViewPrefsFromUrl();
        const initial =
          window.JobBoardsInitialFilters?.length
            ? window.JobBoardsInitialFilters
            : JobBoardsFilters.parseUrlOrDefaults();
        JobBoardsFilters.onChange(onFiltersChanged);
        JobBoardsFilters.init(initial);
      } else {
        reloadResults();
      }
      document.getElementById("export-csv-btn")?.addEventListener("click", exportVisibleJobsCsv);
      document.querySelector(".brand")?.addEventListener("click", () => {
        if (sharedPreviewMode) exitSharedPreviewMode({ skipRestore: true });
      });
    }

    if (window.JobBoardsPage !== "index") {
      fetch(JobBoardsDataUrl("meta.json"), { cache: "no-store" })
        .then((r) => r.json())
        .then((meta) => {
          updateStats(meta.stats || {});
          if (meta.last_fetched_at) setLastUpdatedText(formatLastUpdated(meta.last_fetched_at));
          const note = document.getElementById("static-site-note");
          if (note && meta.generated_at) {
            note.textContent = formatLastUpdated(meta.generated_at);
          }
          // No per-job data on these pages: health comes from scrape warnings only.
          applySourceHealth(meta);
        })
        .catch(() => {});
    }
  });
})();
