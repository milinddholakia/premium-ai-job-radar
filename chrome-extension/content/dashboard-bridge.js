// Content Script on Apex GenAI Job Radar Dashboard (GitHub Pages & localhost:5050)
// Syncs applied job status from chrome.storage.local into the page so applied jobs show badges.

(() => {
  function normalizeUrl(rawUrl) {
    try {
      const u = new URL(rawUrl);
      u.hash = '';
      let path = u.pathname
        .replace(/^\/[a-z]{2}-[A-Z]{2}\//, '/')
        .replace(/\/+$/, '')
        .replace(/\/application$/, '')
        .replace(/\/apply$/, '');
      return u.origin + path;
    } catch {
      return (rawUrl || '').split('#')[0].split('?')[0].replace(/\/+$/, '');
    }
  }

  let cachedApplied = {};

  async function annotateLinks(appliedJobs) {
    const links = Array.from(document.querySelectorAll('a[href]'));
    await new Promise((resolve) =>
      requestAnimationFrame(() => {
        for (const a of links) {
          const norm = normalizeUrl(a.href);
          if (appliedJobs[norm]) {
            a.dataset.apexApplied = 'true';
            if (!a.textContent.includes('Applied')) {
              const span = a.querySelector('span');
              if (span) span.textContent = 'Applied ✓ (Re-open)';
            }
          }
        }
        resolve();
      })
    );
  }

  let observer = null;

  function teardownStaleBridge() {
    delete document.documentElement.dataset.apexExtReady;
    if (observer) {
      observer.disconnect();
      observer = null;
    }
    window.postMessage({ type: 'APEX_EXT_INVALIDATED' }, window.location.origin);
  }

  function isContextValid() {
    try {
      return Boolean(typeof chrome !== 'undefined' && chrome.runtime && chrome.runtime.id);
    } catch {
      return false;
    }
  }

  async function syncAppliedToPage(postToPage = true) {
    if (!isContextValid()) {
      teardownStaleBridge();
      return;
    }
    try {
      const { appliedJobs = {} } = await chrome.storage.local.get('appliedJobs');
      cachedApplied = appliedJobs;
      if (postToPage) {
        window.postMessage({ type: 'APEX_EXT_APPLIED_SYNC', appliedJobs }, window.location.origin);
      }
      await annotateLinks(appliedJobs);
    } catch (err) {
      if (/invalidated/i.test(err?.message || '')) {
        teardownStaleBridge();
        return;
      }
      console.warn('Dashboard sync error:', err.message);
    }
  }

  chrome.storage.onChanged.addListener((changes, areaName) => {
    if (areaName === 'local' && changes.appliedJobs) {
      syncAppliedToPage(true);
    }
  });

  // Annotate newly rendered anchors without re-posting APEX_EXT_APPLIED_SYNC (avoids render loop)
  observer = new MutationObserver(() => {
    if (!isContextValid()) {
      teardownStaleBridge();
      return;
    }
    clearTimeout(window.__apexSyncTimer);
    window.__apexSyncTimer = setTimeout(() => {
      annotateLinks(cachedApplied);
    }, 150);
  });

  for (const id of ['jobs-container', 'finder-results']) {
    const el = document.getElementById(id);
    if (el) observer.observe(el, { childList: true, subtree: false });
  }

  document.documentElement.dataset.apexExtReady = 'true';

  window.addEventListener('message', async (event) => {
    if (event.source !== window || !event.data) return;
    if (!isContextValid()) {
      if (event.data.type === 'APEX_EXT_OPEN_AND_AUTOFILL') {
        teardownStaleBridge();
        window.postMessage({ type: 'APEX_EXT_OPEN_ACK', ok: false, error: 'Extension reloaded; refresh tab.' }, window.location.origin);
      }
      return;
    }
    if (event.data.type === 'APEX_PAGE_MARK_APPLIED') {
      try {
        await chrome.runtime.sendMessage({ type: 'MARK_APPLIED', payload: event.data.payload });
      } catch (err) {
        if (/invalidated/i.test(err?.message || '')) teardownStaleBridge();
      }
    }
    if (event.data.type === 'APEX_EXT_OPEN_AND_AUTOFILL' && event.data.url) {
      try {
        const res = await chrome.runtime.sendMessage({
          type: 'OPEN_AND_AUTOFILL_URL',
          payload: { url: event.data.url }
        });
        window.postMessage({ type: 'APEX_EXT_OPEN_ACK', ok: Boolean(res && res.ok) }, window.location.origin);
      } catch (err) {
        if (/invalidated/i.test(err?.message || '')) teardownStaleBridge();
        window.postMessage({ type: 'APEX_EXT_OPEN_ACK', ok: false, error: err.message }, window.location.origin);
      }
    }
  });

  window.postMessage({ type: 'APEX_EXT_READY' }, window.location.origin);
  syncAppliedToPage(true);
})();
