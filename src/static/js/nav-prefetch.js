// Lightweight boosted-navigation prefetch + skeleton helper.
// Warms same-origin GET pages on pointerdown (mobile touchstart) and hover,
// and toggles the theme-aware skeleton overlay inside <main> during slow swaps.
(function() {
  const PREFETCH_TTL_MS = 15000;
  const MAX_PREFETCH_ENTRIES = 12;
  const HOVER_DELAY_MS = 65;

  const DETAIL_PATH_RE = /^\/(?:media\/[^/]+\/\d+|(?:movie|tv|show|season|episode|book|manga|game|boardgame|comic|podcast|person|studio)\/\d+|music\/(?:artist|album|track)\/\d+)/i;
  const UNSAFE_PREFETCH_RE = /^\/(?:accounts\/logout|logout|admin|api|export|download|delete|remove)/i;

  const prefetchedAt = new Map();

  function skeletonVariantForPath(pathname) {
    if (!pathname) return "grid";
    return DETAIL_PATH_RE.test(String(pathname)) ? "detail" : "grid";
  }

  function isConstrainedConnection() {
    const conn = navigator && navigator.connection;
    if (!conn) return false;
    if (conn.saveData) return true;
    return conn.effectiveType === "slow-2g" || conn.effectiveType === "2g";
  }

  function shouldPrefetchUrl(rawUrl) {
    if (!rawUrl || isConstrainedConnection()) return false;
    let parsed;
    try {
      parsed = new URL(rawUrl, window.location.href);
    } catch (_error) {
      return false;
    }
    if (parsed.origin !== window.location.origin) return false;
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return false;
    if (parsed.pathname === window.location.pathname && parsed.search === window.location.search) {
      return false;
    }
    if (UNSAFE_PREFETCH_RE.test(parsed.pathname)) return false;
    return true;
  }

  function prefetchUrl(rawUrl) {
    if (!shouldPrefetchUrl(rawUrl)) return false;
    const href = new URL(rawUrl, window.location.href).href;
    const now = Date.now();
    const previous = prefetchedAt.get(href);
    if (previous && now - previous < PREFETCH_TTL_MS) return false;
    prefetchedAt.set(href, now);
    if (prefetchedAt.size > MAX_PREFETCH_ENTRIES) {
      prefetchedAt.delete(prefetchedAt.keys().next().value);
    }
    try {
      fetch(href, {
        method: "GET",
        credentials: "same-origin",
        priority: "low",
        headers: {
          "HX-Request": "true",
          "HX-Boosted": "true",
          Purpose: "prefetch",
        },
      }).catch(() => {});
    } catch (_error) {
      /* ignore network/abort errors */
    }
    return true;
  }

  function showSkeleton(path) {
    const skeleton = document.getElementById("nav-skeleton");
    const main = skeleton && skeleton.closest("main");
    if (!skeleton || !main) return;
    const variant = skeletonVariantForPath(path);
    skeleton.dataset.activeVariant = variant;
    skeleton.hidden = false;
    main.classList.add("is-nav-loading");
  }

  function hideSkeleton() {
    const skeleton = document.getElementById("nav-skeleton");
    const main = skeleton && skeleton.closest("main");
    if (skeleton) skeleton.hidden = true;
    if (main) main.classList.remove("is-nav-loading");
  }

  window.__floppyNavPrefetch = {
    skeletonVariantForPath,
    shouldPrefetchUrl,
    prefetchUrl,
    showSkeleton,
    hideSkeleton,
  };

  if (window.__floppyNavPrefetchBound) return;
  window.__floppyNavPrefetchBound = true;

  function findBoostedAnchor(target) {
    if (!target || typeof target.closest !== "function") return null;
    const anchor = target.closest("a[href]");
    if (!anchor) return null;
    if (anchor.hasAttribute("data-no-prefetch") || anchor.hasAttribute("download")) return null;
    if (anchor.target && anchor.target !== "_self") return null;
    const href = anchor.getAttribute("href");
    if (!href || href.startsWith("#") || href.startsWith("javascript:")) return null;
    const boostRoot = anchor.closest("[hx-boost]");
    if (!boostRoot || boostRoot.getAttribute("hx-boost") !== "true") return null;
    return anchor;
  }

  document.addEventListener("pointerdown", (event) => {
    if (event.button && event.button !== 0) return;
    const anchor = findBoostedAnchor(event.target);
    if (anchor) prefetchUrl(anchor.href);
  }, { passive: true, capture: true });

  let hoverTimer = null;
  document.addEventListener("pointerenter", (event) => {
    if (event.pointerType !== "mouse") return;
    const anchor = findBoostedAnchor(event.target);
    if (!anchor) return;
    clearTimeout(hoverTimer);
    hoverTimer = setTimeout(() => prefetchUrl(anchor.href), HOVER_DELAY_MS);
  }, { passive: true, capture: true });

  document.addEventListener("pointerleave", (event) => {
    if (event.pointerType !== "mouse") return;
    if (findBoostedAnchor(event.target)) clearTimeout(hoverTimer);
  }, { passive: true, capture: true });

  if (document.body) {
    document.body.addEventListener("htmx:afterRequest", (event) => {
      const verb = String(event.detail?.requestConfig?.verb || "get").toLowerCase();
      if (verb !== "get") prefetchedAt.clear();
    });
  }
})();
