document.addEventListener('DOMContentLoaded', async () => {
  const profileNameEl = document.getElementById('profile-name');
  const resumeStatusEl = document.getElementById('resume-status');
  const appliedCountEl = document.getElementById('applied-count');
  const statusMsgEl = document.getElementById('status-msg');

  async function refreshState() {
    const resp = await chrome.runtime.sendMessage({ type: 'GET_PROFILE_AND_RESUME' });
    if (!resp || !resp.ok) return;
    const { profile, resumeFile, appliedJobs } = resp;

    const full =
      profile.fullName ||
      `${profile.firstName || ''} ${profile.lastName || ''}`.trim();
    profileNameEl.textContent = full || 'Click Configure below';
    resumeStatusEl.textContent = resumeFile && resumeFile.name ? resumeFile.name : 'Not uploaded';
    appliedCountEl.textContent = `${Object.keys(appliedJobs || {}).length} Applied`;
  }

  await refreshState();

  document.getElementById('btn-autofill').addEventListener('click', async () => {
    statusMsgEl.textContent = 'Running auto-fill on active tab...';
    statusMsgEl.className = 'status';
    try {
      const resp = await chrome.runtime.sendMessage({ type: 'TRIGGER_AUTOFILL_ACTIVE_TAB' });
      if (resp && resp.ok) {
        if (resp.emptyProfile) {
          statusMsgEl.textContent = 'Profile is empty! Click "Configure Profile" below first.';
          statusMsgEl.className = 'status err';
        } else if ((resp.filledCount || 0) === 0 && !resp.resumeAttached) {
          statusMsgEl.textContent = 'No empty form fields detected on this page yet (navigate to the Apply form).';
          statusMsgEl.className = 'status';
        } else {
          statusMsgEl.textContent = `Filled ${resp.filledCount || 0} field(s)${resp.resumeAttached ? ' + Resume PDF' : ''}.`;
          statusMsgEl.className = 'status ok';
        }
      } else {
        statusMsgEl.textContent = resp?.error || 'Could not fill fields on this domain.';
        statusMsgEl.className = 'status err';
      }
    } catch (err) {
      statusMsgEl.textContent = `Error: ${err.message}`;
      statusMsgEl.className = 'status err';
    }
  });

  document.getElementById('btn-mark-applied').addEventListener('click', async () => {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.url) {
      statusMsgEl.textContent = 'Cannot read active tab URL.';
      statusMsgEl.className = 'status err';
      return;
    }
    const resp = await chrome.runtime.sendMessage({
      type: 'MARK_APPLIED',
      payload: {
        url: tab.url,
        title: tab.title || 'Applied Job',
        company: '',
        source: 'ATS'
      }
    });
    if (resp && resp.ok) {
      await refreshState();
      statusMsgEl.textContent = 'Saved as Applied and synced with dashboard.';
      statusMsgEl.className = 'status ok';
    }
  });

  document.getElementById('btn-open-options').addEventListener('click', async () => {
    await chrome.runtime.openOptionsPage();
  });
});
