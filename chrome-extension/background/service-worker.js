// Background Service Worker (Manifest V3)
// All persistent state lives in chrome.storage.local (no global mutable state).

const DEFAULT_PROFILE = {
  fullName: '',
  firstName: '',
  lastName: '',
  email: '',
  phone: '',
  location: 'Bengaluru / Mumbai, India',
  city: 'Bengaluru',
  country: 'India',
  linkedin: '',
  github: '',
  portfolio: '',
  currentCompany: '',
  currentTitle: 'Senior GenAI / Applied AI Engineer',
  yearsExperience: '7',
  currentCtc: '',
  expectedCtc: '50 LPA+',
  noticePeriod: '30 days',
  workAuthorizedIndia: 'Yes',
  requireSponsorship: 'No',
  pitch: '7+ years building production GenAI systems, enterprise RAG architectures, multi-agent orchestration, and LLM evaluation/inference pipelines in Python.'
};

chrome.runtime.onInstalled.addListener(async () => {
  try {
    const existing = await chrome.storage.local.get(['candidateProfile', 'appliedJobs']);
    if (!existing.candidateProfile) {
      await chrome.storage.local.set({ candidateProfile: DEFAULT_PROFILE });
    }
    if (!existing.appliedJobs) {
      await chrome.storage.local.set({ appliedJobs: {} });
    }
    await updateBadge();
  } catch (err) {
    console.error('onInstalled error:', err);
  }
});

async function updateBadge() {
  try {
    const { appliedJobs = {} } = await chrome.storage.local.get('appliedJobs');
    const count = Object.keys(appliedJobs).length;
    await chrome.action.setBadgeText({ text: count > 0 ? String(count) : '' });
    await chrome.action.setBadgeBackgroundColor({ color: '#4f46e5' });
  } catch (err) {
    console.warn('Badge update skipped:', err.message);
  }
}

function normalizeUrl(rawUrl) {
  try {
    const u = new URL(rawUrl);
    u.hash = '';
    let clean =
      u.origin +
      u.pathname
        .replace(/^\/[a-z]{2}-[A-Z]{2}\//, '/')
        .replace(/\/+$/, '');
    // Normalize Ashby /application and Lever/Workday /apply suffixes
    clean = clean.replace(/\/application$/, '').replace(/\/apply$/, '');
    return clean;
  } catch {
    return (rawUrl || '').split('#')[0].split('?')[0].replace(/\/+$/, '');
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  (async () => {
    try {
      if (message.type === 'GET_PROFILE_AND_RESUME') {
        const data = await chrome.storage.local.get(['candidateProfile', 'resumeFile', 'appliedJobs']);
        sendResponse({
          ok: true,
          profile: { ...DEFAULT_PROFILE, ...(data.candidateProfile || {}) },
          resumeFile: data.resumeFile || null,
          appliedJobs: data.appliedJobs || {}
        });
        return;
      }

      if (message.type === 'MARK_APPLIED') {
        const { url, title, company, source } = message.payload || {};
        const key = normalizeUrl(url);
        const { appliedJobs = {} } = await chrome.storage.local.get('appliedJobs');
        appliedJobs[key] = {
          url: key,
          rawUrl: url,
          title: title || '',
          company: company || '',
          source: source || 'ATS',
          appliedAt: new Date().toISOString()
        };
        await chrome.storage.local.set({ appliedJobs });
        await updateBadge();
        sendResponse({ ok: true, appliedJobs });
        return;
      }

      if (message.type === 'UNMARK_APPLIED') {
        const { url } = message.payload || {};
        const key = normalizeUrl(url);
        const { appliedJobs = {} } = await chrome.storage.local.get('appliedJobs');
        delete appliedJobs[key];
        await chrome.storage.local.set({ appliedJobs });
        await updateBadge();
        sendResponse({ ok: true, appliedJobs });
        return;
      }

      if (message.type === 'BROADCAST_AUTOFILL') {
        if (sender.tab && sender.tab.id) {
          // Sends to all frames in the sender's tab (handles embedded Greenhouse/Lever iframes)
          await chrome.tabs.sendMessage(sender.tab.id, { type: 'RUN_AUTOFILL' });
          sendResponse({ ok: true });
        } else {
          sendResponse({ ok: false, error: 'No sender tab id' });
        }
        return;
      }

      if (message.type === 'OPEN_OPTIONS') {
        await chrome.runtime.openOptionsPage();
        sendResponse({ ok: true });
        return;
      }

      if (message.type === 'OPEN_AND_AUTOFILL_URL') {
        const targetUrl = message.payload && message.payload.url;
        if (!targetUrl) {
          sendResponse({ ok: false, error: 'Missing URL' });
          return;
        }
        const tab = await chrome.tabs.create({ url: targetUrl, active: true });
        if (tab && tab.id) {
          const { pendingAutofillTabs = {} } = await chrome.storage.session.get('pendingAutofillTabs');
          pendingAutofillTabs[String(tab.id)] = Date.now();
          await chrome.storage.session.set({ pendingAutofillTabs });
        }
        sendResponse({ ok: true, tabId: tab?.id });
        return;
      }

      if (message.type === 'TRIGGER_AUTOFILL_ACTIVE_TAB') {
        const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
        if (!tab || !tab.id) {
          sendResponse({ ok: false, error: 'No active tab found.' });
          return;
        }
        try {
          const resp = await chrome.tabs.sendMessage(tab.id, { type: 'RUN_AUTOFILL' });
          sendResponse(resp || { ok: true });
        } catch {
          // Content script wasn't auto-injected (e.g., custom company domain or page opened before reload)
          await chrome.scripting.executeScript({
            target: { tabId: tab.id, allFrames: true },
            files: ['content/autofill.js']
          });
          await new Promise((r) => setTimeout(r, 150));
          const resp = await chrome.tabs.sendMessage(tab.id, { type: 'RUN_AUTOFILL' });
          sendResponse(resp || { ok: true });
        }
        return;
      }

      sendResponse({ ok: false, error: 'Unknown message type' });
    } catch (err) {
      sendResponse({ ok: false, error: err.message });
    }
  })();
  return true;
});

// Auto-fill tabs opened via dashboard's "Open & Auto-Fill in Chrome" action
chrome.tabs.onUpdated.addListener(async (tabId, changeInfo) => {
  if (changeInfo.status !== 'complete') return;
  try {
    const { pendingAutofillTabs = {} } = await chrome.storage.session.get('pendingAutofillTabs');
    const key = String(tabId);
    if (!pendingAutofillTabs[key]) return;
    delete pendingAutofillTabs[key];
    await chrome.storage.session.set({ pendingAutofillTabs });
    try {
      await chrome.tabs.sendMessage(tabId, { type: 'RUN_AUTOFILL' });
    } catch {
      // Inject programmatically if domain wasn't statically matched, then retry after React hydration
      try {
        await chrome.scripting.executeScript({
          target: { tabId, allFrames: true },
          files: ['content/autofill.js']
        });
        await new Promise((r) => setTimeout(r, 1200));
        await chrome.tabs.sendMessage(tabId, { type: 'RUN_AUTOFILL' });
      } catch (e) {
        console.warn('Auto-fill injection skipped:', e.message);
      }
    }
  } catch (err) {
    console.warn('onUpdated autofill skipped:', err.message);
  }
});
