const FIELD_IDS = [
  'firstName',
  'lastName',
  'fullName',
  'email',
  'phone',
  'location',
  'linkedin',
  'github',
  'portfolio',
  'currentCompany',
  'currentTitle',
  'yearsExperience',
  'currentCtc',
  'expectedCtc',
  'noticePeriod',
  'workAuthorizedIndia',
  'requireSponsorship',
  'pitch'
];

function formatBytes(bytes) {
  if (!bytes) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

async function renderAppliedHistory(appliedJobs) {
  const entries = Object.values(appliedJobs || {}).sort((a, b) =>
    (b.appliedAt || '').localeCompare(a.appliedAt || '')
  );
  document.getElementById('applied-total').textContent = String(entries.length);
  const listEl = document.getElementById('applied-list');

  if (entries.length === 0) {
    listEl.innerHTML = '<div style="font-size:12px;color:#64748b;">No tracked applications yet.</div>';
    return;
  }

  listEl.innerHTML = '';
  for (const item of entries) {
    const row = document.createElement('div');
    row.className = 'history-item';

    const left = document.createElement('div');
    const link = document.createElement('a');
    link.href = item.rawUrl || item.url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = `${item.company ? `${item.company} — ` : ''}${item.title || item.url}`;

    const meta = document.createElement('div');
    meta.style.cssText = 'color:#64748b;font-size:11px;margin-top:2px;';
    meta.textContent = `${item.source || 'ATS'} · ${item.appliedAt ? item.appliedAt.slice(0, 10) : ''}`;

    left.appendChild(link);
    left.appendChild(meta);

    const removeBtn = document.createElement('button');
    removeBtn.type = 'button';
    removeBtn.className = 'btn-clear';
    removeBtn.textContent = 'Remove';
    removeBtn.addEventListener('click', async () => {
      const resp = await chrome.runtime.sendMessage({
        type: 'UNMARK_APPLIED',
        payload: { url: item.url }
      });
      if (resp && resp.ok) {
        await renderAppliedHistory(resp.appliedJobs);
      }
    });

    row.appendChild(left);
    row.appendChild(removeBtn);
    listEl.appendChild(row);
  }
}

document.addEventListener('DOMContentLoaded', async () => {
  const resp = await chrome.runtime.sendMessage({ type: 'GET_PROFILE_AND_RESUME' });
  if (resp && resp.ok) {
    const { profile, resumeFile, appliedJobs } = resp;
    for (const id of FIELD_IDS) {
      const el = document.getElementById(id);
      if (el && profile[id] !== undefined) {
        el.value = profile[id];
      }
    }
    if (resumeFile && resumeFile.name) {
      document.getElementById('resume-info').textContent =
        `Stored: ${resumeFile.name} (${formatBytes(resumeFile.size)})`;
    }
    await renderAppliedHistory(appliedJobs);
  }

  document.getElementById('resume-input').addEventListener('change', async (e) => {
    const file = e.target.files && e.target.files[0];
    if (!file) return;
    if (file.size > 5 * 1024 * 1024) {
      document.getElementById('resume-info').textContent =
        'File exceeds 5 MB limit for local browser storage. Please compress your PDF.';
      return;
    }
    const reader = new FileReader();
    reader.onload = async () => {
      const resumeFile = {
        name: file.name,
        type: file.type || 'application/pdf',
        size: file.size,
        dataUrl: reader.result
      };
      await chrome.storage.local.set({ resumeFile });
      document.getElementById('resume-info').textContent =
        `Stored: ${resumeFile.name} (${formatBytes(resumeFile.size)})`;
    };
    reader.readAsDataURL(file);
  });

  document.getElementById('profile-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const candidateProfile = {};
    for (const id of FIELD_IDS) {
      const el = document.getElementById(id);
      if (el) candidateProfile[id] = el.value.trim();
    }
    if (!candidateProfile.fullName && (candidateProfile.firstName || candidateProfile.lastName)) {
      candidateProfile.fullName = `${candidateProfile.firstName} ${candidateProfile.lastName}`.trim();
    }
    await chrome.storage.local.set({ candidateProfile });
    const toast = document.getElementById('save-toast');
    toast.textContent = 'Profile saved!';
    setTimeout(() => {
      toast.textContent = '';
    }, 2500);
  });
});
