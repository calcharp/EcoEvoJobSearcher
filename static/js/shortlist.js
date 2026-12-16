(function () {
  const STORAGE_KEY = "jobboards-shortlist-v1";
  const SHARE_PARAM = "sl";
  const WARN_URL_CHARS = 2000;
  const MAX_SHARE_IDS = 500;
  const MAX_FRAGMENT_CHARS = 12000;
  // Stable public job ids are lowercase hex (commonly 16 chars).
  const ID_RE = /^[a-f0-9]{8,32}$/i;

  const listeners = new Set();
  let ids = new Set();
  let memoryOnly = false;

  function load() {
    try {
      const raw = sessionStorage.getItem(STORAGE_KEY);
      if (!raw) return;
      const data = JSON.parse(raw);
      if (data && data.v === 1 && Array.isArray(data.ids)) {
        ids = new Set(data.ids.map(String));
      }
    } catch (_) {
      memoryOnly = true;
    }
  }

  function persist() {
    if (memoryOnly) return;
    try {
      sessionStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({ v: 1, ids: [...ids] })
      );
    } catch (_) {
      memoryOnly = true;
    }
  }

  function notify() {
    persist();
    for (const fn of listeners) fn(size());
  }

  function has(id) {
    return ids.has(String(id));
  }

  function add(id) {
    const key = String(id || "");
    if (!key || ids.has(key)) return false;
    ids.add(key);
    notify();
    return true;
  }

  function remove(id) {
    const key = String(id || "");
    if (!ids.has(key)) return false;
    ids.delete(key);
    notify();
    return true;
  }

  function toggle(id) {
    return has(id) ? (remove(id), false) : (add(id), true);
  }

  function addMany(list) {
    let n = 0;
    for (const id of list || []) {
      const key = String(id || "");
      if (!key || ids.has(key)) continue;
      ids.add(key);
      n += 1;
    }
    if (n) notify();
    return n;
  }

  function clear() {
    if (!ids.size) return;
    ids = new Set();
    notify();
  }

  function size() {
    return ids.size;
  }

  function all() {
    return [...ids];
  }

  function onChange(fn) {
    listeners.add(fn);
    return () => listeners.delete(fn);
  }

  function normalizeId(raw) {
    const key = String(raw || "")
      .trim()
      .toLowerCase();
    if (!key || !ID_RE.test(key)) return null;
    return key;
  }

  function dedupeValidIds(list) {
    const out = [];
    const seen = new Set();
    let invalid = 0;
    for (const raw of list || []) {
      const id = normalizeId(raw);
      if (!id) {
        if (String(raw || "").trim()) invalid += 1;
        continue;
      }
      if (seen.has(id)) continue;
      seen.add(id);
      out.push(id);
    }
    return { ids: out, invalid };
  }

  function parseShareFragment(hash) {
    const raw = String(hash || "");
    if (!raw || raw === "#" || raw.length > MAX_FRAGMENT_CHARS + 1) {
      if (raw.length > MAX_FRAGMENT_CHARS + 1) {
        return { ok: false, error: "oversized", ids: [], invalid: 0 };
      }
      return { ok: false, error: "empty", ids: [], invalid: 0 };
    }
    const body = raw.startsWith("#") ? raw.slice(1) : raw;
    let params;
    try {
      params = new URLSearchParams(body);
    } catch (_) {
      return { ok: false, error: "malformed", ids: [], invalid: 0 };
    }
    if (!params.has(SHARE_PARAM)) {
      return { ok: false, error: "missing", ids: [], invalid: 0 };
    }
    const value = params.get(SHARE_PARAM);
    if (value == null || !String(value).trim()) {
      return { ok: false, error: "empty-ids", ids: [], invalid: 0 };
    }
    const parts = String(value)
      .split(",")
      .map((p) => p.trim())
      .filter(Boolean);
    if (parts.length > MAX_SHARE_IDS) {
      return { ok: false, error: "oversized", ids: [], invalid: 0 };
    }
    const { ids: valid, invalid } = dedupeValidIds(parts);
    if (!valid.length && invalid) {
      return { ok: false, error: "malformed", ids: [], invalid };
    }
    if (!valid.length) {
      return { ok: false, error: "empty-ids", ids: [], invalid: 0 };
    }
    return { ok: true, error: null, ids: valid, invalid };
  }

  function buildShareFragment(idList) {
    const { ids: valid } = dedupeValidIds(idList);
    if (!valid.length) return "";
    if (valid.length > MAX_SHARE_IDS) return null;
    return `#${SHARE_PARAM}=${valid.join(",")}`;
  }

  function jobsHomeHref(basePath) {
    if (typeof JobBoardsPageUrl === "function" && basePath == null) {
      return JobBoardsPageUrl("index.html");
    }
    const base =
      basePath != null
        ? String(basePath)
        : typeof JobBoardsBase !== "undefined"
          ? JobBoardsBase
          : "./";
    const normalized = base.endsWith("/") ? base : `${base}/`;
    return `${normalized}index.html`;
  }

  function buildShareUrl(idList, opts = {}) {
    const fragment = buildShareFragment(idList);
    if (fragment == null) {
      return { ok: false, error: "oversized", url: "", warnLong: false, count: 0 };
    }
    if (!fragment) {
      return { ok: false, error: "empty", url: "", warnLong: false, count: 0 };
    }
    const home = jobsHomeHref(opts.basePath);
    const origin =
      opts.origin ||
      (typeof location !== "undefined" ? location.href : "https://example.invalid/");
    let absolute = home;
    try {
      const u = new URL(home, origin);
      u.search = "";
      u.hash = "";
      absolute = u.href;
    } catch (_) {}
    const url = `${absolute}${fragment}`;
    const count = fragment
      .slice((`#${SHARE_PARAM}=`).length)
      .split(",")
      .filter(Boolean).length;
    return {
      ok: true,
      error: null,
      url,
      warnLong: url.length > WARN_URL_CHARS,
      count,
      length: url.length,
    };
  }

  function resolveSharedJobs(idList, jobs) {
    const wanted = dedupeValidIds(idList).ids;
    const byId = new Map();
    for (const job of jobs || []) {
      const id = normalizeId(job && job.id);
      if (id) byId.set(id, job);
    }
    const found = [];
    const missing = [];
    for (const id of wanted) {
      const job = byId.get(id);
      if (job) found.push(job);
      else missing.push(id);
    }
    return { jobs: found, missingIds: missing, requestedIds: wanted };
  }

  function shareFragmentForIds(idList) {
    return buildShareFragment(idList) || "";
  }

  load();

  window.JobBoardsShortlist = {
    has,
    add,
    remove,
    toggle,
    addMany,
    clear,
    size,
    all,
    onChange,
    isMemoryOnly: () => memoryOnly,
    SHARE_PARAM,
    WARN_URL_CHARS,
    MAX_SHARE_IDS,
    normalizeId,
    dedupeValidIds,
    parseShareFragment,
    buildShareFragment,
    buildShareUrl,
    resolveSharedJobs,
    shareFragmentForIds,
  };
})();
