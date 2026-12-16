(function () {
  const panel = document.getElementById("cloud-panel");
  const cloudMeta = document.getElementById("cloud-meta");
  const searchInput = document.getElementById("cloud-search");
  const cloudBtn = document.getElementById("cloud-view-cloud");
  const listBtn = document.getElementById("cloud-view-list");

  const MIN_REM = 0.85;
  const MAX_REM = 1.65;
  const TIERS = 5;

  let allTerms = [];
  let totalJobs = 0;
  let query = "";
  let listMode = false;
  let searchTimer = null;

  function esc(s) {
    if (!s) return "";
    const d = document.createElement("div");
    d.textContent = s;
    return d.innerHTML;
  }

  function sizeCloudTerms() {
    if (!panel) return;
    const terms = [...panel.querySelectorAll(".cloud-term")];
    if (!terms.length) return;

    const counts = terms.map((el) => Number(el.dataset.count) || 0);
    const positive = counts.filter((c) => c > 0);
    const min = positive.length ? Math.min(...positive) : 1;
    const max = positive.length ? Math.max(...positive) : 1;

    function tFor(count) {
      if (max === min || count <= 0) return 0.5;
      return (Math.log(count) - Math.log(min)) / (Math.log(max) - Math.log(min));
    }

    terms.forEach((el) => {
      const t = Math.min(1, Math.max(0, tFor(Number(el.dataset.count) || 0)));
      const rem = MIN_REM + t * (MAX_REM - MIN_REM);
      el.style.fontSize = `${Math.min(MAX_REM, Math.max(MIN_REM, rem)).toFixed(2)}rem`;
      // Weight tiers (1 = rarest, TIERS = most common) are styled in CSS via
      // the data attribute / class; no inline colours or opacity.
      const tier = Math.min(TIERS, Math.max(1, Math.ceil(t * TIERS) || 1));
      el.dataset.tier = String(tier);
      el.classList.remove(...Array.from({ length: TIERS }, (_, i) => `cloud-tier-${i + 1}`));
      el.classList.add(`cloud-tier-${tier}`);
    });
  }

  function visibleTerms() {
    const q = query.trim().toLowerCase();
    let terms = q
      ? allTerms.filter((item) => String(item.term || "").toLowerCase().includes(q))
      : allTerms.slice();
    if (listMode) {
      terms = terms.sort((a, b) =>
        String(a.term || "").localeCompare(String(b.term || ""), undefined, { sensitivity: "base" })
      );
    }
    return terms;
  }

  function updateMeta(shown) {
    if (!cloudMeta) return;
    const total = allTerms.length;
    const termsText = query.trim() && shown !== total ? `${shown} of ${total} terms` : `${total} terms`;
    cloudMeta.textContent = `${termsText} · ${totalJobs} listings with subjects`;
  }

  function renderCloud() {
    if (!panel) return;
    panel.classList.toggle("is-list", listMode);

    if (!allTerms.length) {
      panel.innerHTML = '<p class="empty-state">No subject terms found yet.</p>';
      return;
    }

    const terms = visibleTerms();
    updateMeta(terms.length);
    if (!terms.length) {
      panel.innerHTML = '<p class="empty-state">No subjects match your filter.</p>';
      return;
    }

    panel.innerHTML = terms
      .map(
        (item) => `
      <a
        class="cloud-term"
        href="${JobBoardsPageUrl(
          window.JobBoardsFilters
            ? JobBoardsFilters.indexUrlAddingKeyword(item.term)
            : "index.html?kw=" + encodeURIComponent(item.term)
        )}"
        data-count="${item.count}"
        title="${item.count} listing${item.count === 1 ? "" : "s"}"
      >${esc(item.term)}</a>`
      )
      .join("");
    sizeCloudTerms();
  }

  function setView(list) {
    listMode = !!list;
    [[cloudBtn, !listMode], [listBtn, listMode]].forEach(([btn, on]) => {
      if (!btn) return;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", on ? "true" : "false");
    });
    renderCloud();
  }

  function wireControls() {
    searchInput?.addEventListener("input", () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => {
        query = searchInput.value || "";
        renderCloud();
      }, 120);
    });
    cloudBtn?.addEventListener("click", () => setView(false));
    listBtn?.addEventListener("click", () => setView(true));
  }

  async function loadStaticCloud() {
    try {
      const res = await fetch(JobBoardsDataUrl("subject-cloud.json"), { cache: "no-store" });
      const data = await res.json();
      allTerms = data.terms || [];
      totalJobs = data.total_jobs || 0;
      renderCloud();
      updateMeta(visibleTerms().length);
    } catch {
      if (panel) panel.innerHTML = '<p class="empty-state">Could not load subject terms.</p>';
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    wireControls();
    loadStaticCloud();
  });
})();
