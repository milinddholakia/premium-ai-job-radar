// Content Script: Smart ATS Auto-Fill (Greenhouse, Lever, Ashby, Workday, SmartRecruiters & Custom Career Forms)
// Runs in all_frames: true so embedded Greenhouse/Lever iframes inside company sites also get filled.
// Only top frame renders the floating Shadow DOM copilot pill.

(() => {
  if (window.__apexJobRadarInjected) return;
  window.__apexJobRadarInjected = true;

  const IS_TOP = window === window.top;

  function isJobFormLikelyPresent() {
    if (
      /greenhouse\.io|lever\.co|ashbyhq\.com|myworkdayjobs\.com|smartrecruiters\.com/i.test(
        location.hostname
      )
    ) {
      return true;
    }
    const inputs = document.querySelectorAll(
      'input[type="email"], input[type="file"], form[action*="apply" i], form[id*="application" i]'
    );
    return inputs.length > 0;
  }

  function setNativeValue(element, value) {
    if (value === undefined || value === null || value === '') return false;
    const tag = element.tagName;
    const proto =
      tag === 'TEXTAREA'
        ? HTMLTextAreaElement.prototype
        : tag === 'SELECT'
          ? HTMLSelectElement.prototype
          : HTMLInputElement.prototype;
    const descriptor = Object.getOwnPropertyDescriptor(proto, 'value');
    if (descriptor && descriptor.set) {
      descriptor.set.call(element, value);
    } else {
      element.value = value;
    }
    element.dispatchEvent(new Event('input', { bubbles: true }));
    element.dispatchEvent(new Event('change', { bubbles: true }));
    element.dispatchEvent(new Event('blur', { bubbles: true }));
    return true;
  }

  function selectMatchingOption(selectEl, targetText) {
    if (!targetText || !selectEl || !selectEl.options) return false;
    const needle = String(targetText).toLowerCase().trim();
    const options = Array.from(selectEl.options);
    // Exact or partial match
    let match = options.find((o) => o.text.trim().toLowerCase() === needle);
    if (!match) {
      match = options.find(
        (o) =>
          o.text.trim().toLowerCase().includes(needle) ||
          o.value.trim().toLowerCase() === needle
      );
    }
    if (!match && (needle === 'yes' || needle === 'no')) {
      match = options.find((o) => o.text.trim().toLowerCase().startsWith(needle));
    }
    if (!match) return false;
    setNativeValue(selectEl, match.value);
    return true;
  }

  function getFieldDescriptor(el) {
    const parts = [];
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl) parts.push(lbl.innerText);
    }
    const parentLabel = el.closest('label');
    if (parentLabel) parts.push(parentLabel.innerText);

    const fieldContainer = el.closest(
      '.field, .application-question, .ashby-application-form-field-entry, [data-automation-id*="formField"], [data-field], [class*="field"], [class*="Question"], tr, .form-group'
    );
    if (fieldContainer) {
      const lbl = fieldContainer.querySelector('label, legend, [class*="label"]');
      if (lbl) parts.push(lbl.innerText);
    }

    parts.push(el.getAttribute('data-automation-id') || '');
    parts.push(el.getAttribute('aria-label') || '');
    parts.push(el.getAttribute('placeholder') || '');
    parts.push(el.getAttribute('name') || '');
    parts.push(el.id || '');
    return parts.join(' ').replace(/\s+/g, ' ').trim().toLowerCase();
  }

  function isVisible(el) {
    if (!el || el.disabled || el.type === 'hidden') return false;
    const style = window.getComputedStyle(el);
    return style.display !== 'none' && style.visibility !== 'hidden';
  }

  function resolveValueForDescriptor(desc, el, profile) {
    // Skip search/filter inputs and checkboxes unless specifically authorization
    const inputType = (el.type || '').toLowerCase();
    if (inputType === 'search' || inputType === 'submit' || inputType === 'button' || inputType === 'hidden') {
      return null;
    }

    const first =
      profile.firstName || (profile.fullName ? profile.fullName.trim().split(/\s+/)[0] : '');
    const last =
      profile.lastName ||
      (profile.fullName && profile.fullName.trim().includes(' ')
        ? profile.fullName.trim().split(/\s+/).slice(1).join(' ')
        : '');
    const full = profile.fullName || `${first} ${last}`.trim();

    if (/first[\s_-]*name|given[\s_-]*name|legalnamesection_firstname|fname/.test(desc)) return first;
    if (/last[\s_-]*name|family[\s_-]*name|legalnamesection_lastname|surname|lname/.test(desc)) return last;
    if (/full[\s_-]*name|^name$|your name|candidate name|applicant name/.test(desc)) return full;
    if (/e-?mail/.test(desc) || inputType === 'email') return profile.email;
    if (/phone|mobile|cell|telephone|contact number|phone-number/.test(desc) || inputType === 'tel') return profile.phone;

    if (/linkedin/.test(desc)) return profile.linkedin;
    if (/github|git hub/.test(desc)) return profile.github;
    if (/portfolio|personal website|website|blog|urls?\[portfolio\]/.test(desc)) {
      return profile.portfolio || profile.github || profile.linkedin;
    }

    if (/current company|current employer|organization|company name/.test(desc)) return profile.currentCompany;
    if (/current title|current role|job title/.test(desc)) return profile.currentTitle;
    if (/addresssection_city|city|location|address|where are you based|reside/.test(desc) && !/relocate/.test(desc)) {
      return profile.location || profile.city;
    }
    if (/country/.test(desc)) return profile.country || 'India';

    if (/years? of.*experience|total experience|how many years|yoe/.test(desc)) {
      return profile.yearsExperience || '7';
    }
    if (/current.*(ctc|salary|compensation|pay)|present.*ctc/.test(desc)) {
      return profile.currentCtc;
    }
    if (/expected.*(ctc|salary|compensation|pay)|desired.*salary/.test(desc)) {
      return profile.expectedCtc;
    }
    if (/notice period|when can you start|availability|joining/.test(desc)) {
      return profile.noticePeriod;
    }
    if (/sponsor|visa/.test(desc)) {
      return profile.requireSponsorship;
    }
    if (/authorized.*work|legally authorized|right to work/.test(desc)) {
      return profile.workAuthorizedIndia;
    }
    if (
      el.tagName === 'TEXTAREA' &&
      /cover letter|summary|tell us|why|additional information|about yourself|genai|llm|rag/.test(desc)
    ) {
      return profile.pitch;
    }

    return null;
  }

  function dataUrlToFile(dataUrl, fileName, mimeType) {
    const arr = dataUrl.split(',');
    const mime = mimeType || (arr[0].match(/:(.*?);/) || [])[1] || 'application/pdf';
    const bstr = atob(arr[1]);
    let n = bstr.length;
    const u8arr = new Uint8Array(n);
    while (n--) {
      u8arr[n] = bstr.charCodeAt(n);
    }
    return new File([u8arr], fileName || 'resume.pdf', { type: mime });
  }

  async function batchHighlight(elements) {
    const BATCH = 20;
    for (let i = 0; i < elements.length; i += BATCH) {
      const slice = elements.slice(i, i + BATCH);
      await new Promise((resolve) =>
        requestAnimationFrame(() => {
          for (const el of slice) {
            el.style.outline = '2px solid #10b981';
            el.style.outlineOffset = '1px';
          }
          resolve();
        })
      );
      if (globalThis.scheduler?.yield) {
        await scheduler.yield();
      }
    }
  }

  async function runAutofill() {
    const resp = await chrome.runtime.sendMessage({ type: 'GET_PROFILE_AND_RESUME' });
    if (!resp || !resp.ok) {
      return { ok: false, filledCount: 0, resumeAttached: false };
    }

    const { profile, resumeFile } = resp;
    const hasProfileData = Boolean(
      profile.email || profile.firstName || profile.lastName || profile.fullName || (resumeFile && resumeFile.dataUrl)
    );
    if (!hasProfileData) {
      return { ok: true, filledCount: 0, resumeAttached: false, emptyProfile: true };
    }

    const fields = Array.from(document.querySelectorAll('input, textarea, select'));
    const filledElements = [];
    let resumeAttached = false;

    for (const el of fields) {
      if (el.type === 'file') {
        const desc = getFieldDescriptor(el);
        const isCoverLetterFile = /cover/.test(desc) && !/resume|cv/.test(desc);
        if (!isCoverLetterFile && resumeFile && resumeFile.dataUrl) {
          try {
            const file = dataUrlToFile(resumeFile.dataUrl, resumeFile.name, resumeFile.type);
            const dt = new DataTransfer();
            dt.items.add(file);
            el.files = dt.files;
            el.dispatchEvent(new Event('change', { bubbles: true }));
            el.dispatchEvent(new Event('input', { bubbles: true }));
            resumeAttached = true;
          } catch (err) {
            console.warn('Resume upload injection failed:', err);
          }
        }
        continue;
      }

      if (!isVisible(el)) continue;
      // Do not overwrite user-typed content if already filled cleanly
      if (el.tagName !== 'SELECT' && el.value && el.value.trim().length > 0) continue;

      const desc = getFieldDescriptor(el);
      const val = resolveValueForDescriptor(desc, el, profile);
      if (!val) continue;

      let changed = false;
      if (el.tagName === 'SELECT') {
        changed = selectMatchingOption(el, val);
      } else if (el.type !== 'checkbox' && el.type !== 'radio') {
        changed = setNativeValue(el, val);
      }

      if (changed) {
        filledElements.push(el);
      }
    }

    if (filledElements.length > 0) {
      await batchHighlight(filledElements);
    }

    return { ok: true, filledCount: filledElements.length, resumeAttached };
  }

  function extractPageJobMetadata() {
    const h1 = document.querySelector('h1');
    const title = (h1 && h1.innerText.trim()) || document.title || 'Job Application';
    let company = location.hostname.replace(/^www\./, '').split('.')[0];
    const parts = location.pathname.split('/').filter(Boolean);
    if (/greenhouse\.io|lever\.co|ashbyhq\.com/i.test(location.hostname) && parts.length > 0) {
      company = parts[0];
    }
    return {
      url: location.href,
      title: title.slice(0, 120),
      company: company.charAt(0).toUpperCase() + company.slice(1),
      source: /greenhouse/i.test(location.hostname)
        ? 'Greenhouse'
        : /lever/i.test(location.hostname)
          ? 'Lever'
          : /ashby/i.test(location.hostname)
            ? 'Ashby'
            : 'Company Portal'
    };
  }

  function injectCopilotWidget() {
    if (!IS_TOP || !isJobFormLikelyPresent()) return;
    if (document.getElementById('apex-genai-copilot-host')) return;

    const host = document.createElement('div');
    host.id = 'apex-genai-copilot-host';
    host.style.cssText =
      'position:fixed;bottom:20px;right:20px;z-index:2147483647;font-family:system-ui,-apple-system,sans-serif;';

    const shadow = host.attachShadow({ mode: 'open' });
    shadow.innerHTML = `
      <style>
        .card {
          background: rgba(15, 23, 42, 0.96);
          color: #f8fafc;
          border: 1px solid rgba(99, 102, 241, 0.45);
          border-radius: 14px;
          padding: 10px 12px;
          box-shadow: 0 12px 30px rgba(0,0,0,0.45);
          backdrop-filter: blur(12px);
          display: flex;
          flex-direction: column;
          gap: 8px;
          min-width: 225px;
        }
        .header {
          display: flex;
          align-items: center;
          justify-content: space-between;
          font-size: 11px;
          font-weight: 700;
          letter-spacing: 0.03em;
          color: #a5b4fc;
        }
        .close {
          background: transparent;
          border: none;
          color: #94a3b8;
          cursor: pointer;
          font-size: 14px;
          line-height: 1;
          padding: 2px 4px;
        }
        .close:hover { color: #fff; }
        .row {
          display: flex;
          gap: 6px;
        }
        button.btn {
          flex: 1;
          border: none;
          border-radius: 9px;
          padding: 8px 10px;
          font-size: 12px;
          font-weight: 600;
          cursor: pointer;
          transition: transform 0.1s ease, opacity 0.15s ease;
        }
        button.btn:active { transform: scale(0.97); }
        .primary {
          background: linear-gradient(135deg, #4f46e5, #6366f1);
          color: #ffffff;
        }
        .secondary {
          background: rgba(16, 185, 129, 0.18);
          color: #34d399;
          border: 1px solid rgba(16, 185, 129, 0.35) !important;
        }
        .ghost {
          background: #1e293b;
          color: #cbd5e1;
          flex: 0 0 auto;
          padding: 8px 9px;
        }
        .status {
          font-size: 11px;
          color: #94a3b8;
          min-height: 14px;
        }
        .status.ok { color: #34d399; }
      </style>
      <div class="card">
        <div class="header">
          <span>APEX GENAI AUTO-FILL</span>
          <button class="close" id="apex-close" title="Hide">×</button>
        </div>
        <div class="row">
          <button class="btn primary" id="apex-fill">Auto-Fill Form</button>
          <button class="btn ghost" id="apex-profile" title="Profile & Resume Settings">Profile</button>
        </div>
        <div class="row">
          <button class="btn secondary" id="apex-applied">Mark Applied</button>
        </div>
        <div class="status" id="apex-status">Ready on direct company ATS</div>
      </div>
    `;

    document.body.appendChild(host);

    const statusEl = shadow.getElementById('apex-status');
    const fillBtn = shadow.getElementById('apex-fill');
    const appliedBtn = shadow.getElementById('apex-applied');
    const profileBtn = shadow.getElementById('apex-profile');
    const closeBtn = shadow.getElementById('apex-close');

    fillBtn.addEventListener('click', async () => {
      if (!chrome.runtime?.id) {
        statusEl.textContent = 'Extension reloaded — refresh this page (Cmd+R)';
        statusEl.className = 'status';
        return;
      }
      statusEl.textContent = 'Filling form fields & resume...';
      statusEl.className = 'status';
      try {
        await chrome.runtime.sendMessage({ type: 'BROADCAST_AUTOFILL' });
      } catch {
        statusEl.textContent = 'Extension reloaded — refresh this page (Cmd+R)';
      }
    });

    appliedBtn.addEventListener('click', async () => {
      const meta = extractPageJobMetadata();
      const res = await chrome.runtime.sendMessage({ type: 'MARK_APPLIED', payload: meta });
      if (res && res.ok) {
        statusEl.textContent = 'Saved as Applied! Synced to dashboard.';
        statusEl.className = 'status ok';
        appliedBtn.textContent = 'Applied ✓';
      }
    });

    profileBtn.addEventListener('click', async () => {
      await chrome.runtime.sendMessage({ type: 'OPEN_OPTIONS' });
    });

    closeBtn.addEventListener('click', () => {
      host.remove();
    });
  }

  chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (message.type === 'RUN_AUTOFILL') {
      (async () => {
        const result = await runAutofill();
        if (IS_TOP) {
          const host = document.getElementById('apex-genai-copilot-host');
          const statusEl = host && host.shadowRoot && host.shadowRoot.getElementById('apex-status');
          if (statusEl) {
            if (result.emptyProfile) {
              statusEl.textContent = 'Profile is empty — click "Profile" to save your details & resume!';
              statusEl.className = 'status';
            } else {
              statusEl.textContent =
                result.filledCount > 0 || result.resumeAttached
                  ? `Filled ${result.filledCount} field(s)${result.resumeAttached ? ' + Resume PDF' : ''}`
                  : 'No empty matching fields found on this step';
              statusEl.className = result.filledCount > 0 || result.resumeAttached ? 'status ok' : 'status';
            }
          }
        }
        sendResponse(result);
      })();
      return true;
    }
  });

  if (IS_TOP) {
    const bootWidget = () => {
      injectCopilotWidget();
      // Retry shortly for React/SPA career sites (Workday, Ashby, Greenhouse)
      setTimeout(injectCopilotWidget, 1500);
    };
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', bootWidget);
    } else {
      bootWidget();
    }
  }
})();
