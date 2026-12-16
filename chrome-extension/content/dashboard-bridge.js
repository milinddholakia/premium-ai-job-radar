// Content Script on Apex GenAI Job Radar Dashboard (GitHub Pages & localhost:5050)
// Syncs applied job status from chrome.storage.local into the page so applied jobs show badges.

(() => {
  function normalizeUrl(rawUrl) {
    try {
      const u = new URL(rawUrl);
      u.hash = '';
      return u.origin + u.pathname.replace(/\/+$/, '').replace(/\/application$/, '').replace(/\/apply$/, '');
    } catch {
      return (rawUrl || '').split('#')[0].split('?')[0].replace(/\/+$/, '');
    }
  }

  async function syncAppliedToPage() {
    try {
      const { appliedJobs = {} } = await chrome.storage.local.get('appliedJobs');
      window.postMessage({ type: 'APEX_EXT_APPLIED_SYNC', appliedJobs }, window.location.origin);

      // Also annotate anchor tags directly as a resilient visual indicator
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
    } catch (err) {
      console.warn('Dashboard sync error:', err.message);
    }
  }

  chrome.storage.onChanged.addListener((changes, areaName) => {
    if (areaName === 'local' && changes.appliedJobs) {
      syncAppliedToPage();
    }
  });

  // Re-sync when dashboard filters re-render the job list
  const observer = new MutationObserver(() => {
    clearTimeout(window.__apexSyncTimer);
    window.__apexSyncTimer = setTimeout(syncAppliedToPage, 250);
  });

  const container = document.getElementById('jobs-container') || document.body;
  observer.observe(container, { childList: true, subtree: false });

  window.addEventListener('message', async (event) => {
    if (event.source !== window || !event.data) return;
    if (event.data.type === 'APEX_PAGE_MARK_APPLIED') {
      await chrome.runtime.sendMessage({ type: 'MARK_APPLIED', payload: event.data.payload });
    }
  });

  syncAppliedToPage();
})();
