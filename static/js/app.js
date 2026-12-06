// Intercept fetch to add CSRF token
const originalFetch = window.fetch;
window.fetch = async function() {
    let [resource, config] = arguments;
    if (config && config.method && ['POST', 'PUT', 'PATCH', 'DELETE'].includes(config.method.toUpperCase())) {
        const csrfToken = document.cookie.split('; ').find(row => row.startsWith('csrf_token='))?.split('=')[1];
        if (csrfToken) {
            config.headers = config.headers || {};
            if (!(config.body instanceof FormData) && !config.headers['Content-Type']) {
                config.headers['Content-Type'] = 'application/json';
            }
            config.headers['X-CSRF-Token'] = decodeURIComponent(csrfToken);
        }
    }
    return originalFetch.apply(this, arguments);
};
/* ===================== MineGuard frontend app ===================== */
const ME = JSON.parse(document.getElementById('userData').textContent);

const NAV = {
  worker: [
    ['dashboard', 'Dashboard'], ['attendance', 'Attendance'], ['report-issue', 'Report Issue'], ['my-reports', 'My Reports'], ['grievances', 'Grievances'],
  ],
  inspector: [
    ['dashboard', 'Dashboard'], ['attendance', 'Attendance'], ['new-inspection', 'New Inspection'], ['inspections', 'Inspection History'], ['issues', 'Issues'], ['environment', 'Environment'], ['map', 'Mine Map'],
  ],
  manager: [
    ['dashboard', 'Dashboard'], ['issues', 'Issues'], ['inspections', 'Inspections'],
    ['workforce', 'Workforce Attendance'], ['grievances', 'Grievances'],
    ['compliance', 'Compliance'], ['environment', 'Environment'], ['contractors', 'Contractors'], ['production', 'Production'],
    ['approvals', 'Approvals'], ['reports', 'Reports'], ['map', 'Mine Map'], ['risk', 'Risk Monitoring'],
  ],
  action_officer: [
    ['dashboard', 'Dashboard'], ['attendance', 'Attendance'], ['issues', 'Issues'], ['grievances', 'Grievances'],
  ],
  head_office: [
    ['dashboard', 'Overview'], ['mines', 'Mines'], ['workforce', 'Workforce Attendance'], ['compliance', 'Compliance'], ['environment', 'Environment'], ['production', 'Production'], ['grievances', 'Grievances'], ['approvals', 'Approvals'], ['reports', 'Reports'], ['risk', 'Risk Monitoring'],
  ],
  regulatory: [
    ['dashboard', 'Regulatory Overview'], ['mines', 'Mines'], ['workforce', 'Workforce Attendance'], ['compliance', 'Compliance'], ['environment', 'Environment'], ['grievances', 'Grievances'], ['approvals', 'Approvals'], ['reports', 'Reports'], ['risk', 'Risk Monitoring'], ['audit', 'Audit History'],
  ],
  admin: [
    ['dashboard', 'Dashboard'], ['employees', 'Users'], ['mines-admin', 'Mines'], ['locations-admin', 'Locations'], ['approvals', 'Approvals'], ['reports', 'Reports'], ['audit', 'Audit Logs'],
  ],
};
const ROLE_LABEL = {
  worker: 'Worker', inspector: 'Field Inspector', manager: 'Mine Manager',
  action_officer: 'Action Officer', head_office: 'Head Office', regulatory: 'Regulatory Authority', admin: 'Administrator',
};

/* ---------- helpers ---------- */
let _minesCache = null;
let _minesCacheAt = 0;
let _minesInflight = null;
const MINES_CACHE_TTL_MS = 45000;

function invalidateMinesCache() {
  _minesCache = null;
  _minesCacheAt = 0;
}

async function getMinesCached(forceRefresh = false) {
  const now = Date.now();
  if (!forceRefresh && _minesCache && (now - _minesCacheAt) < MINES_CACHE_TTL_MS) {
    return _minesCache;
  }
  if (_minesInflight) return _minesInflight;
  _minesInflight = api('/mines')
    .then(data => {
      _minesCache = data;
      _minesCacheAt = Date.now();
      return data;
    })
    .finally(() => {
      _minesInflight = null;
    });
  return _minesInflight;
}

async function api(path, opts = {}) {
  const res = await fetch('/api' + path, { credentials: 'same-origin', ...opts });
  if (res.status === 401) { window.location.href = '/'; throw new Error('unauth'); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || 'Request failed');
  return data;
}
function apiJSON(path, method, body) {
  return api(path, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
}
function esc(s) { return (s ?? '').toString().replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }
// Centralized timezone handling — the single place every timestamp in the
// app passes through before being shown. MineGuard is deployed for India, so
// every *instant* (created_at, check_in_time, deadline, timestamp, etc.) is
// always rendered in Asia/Kolkata regardless of the viewer's own device
// timezone — otherwise two people looking at the same audit-log entry from
// different machines could see different times, which is exactly wrong for
// an audit trail. The backend always sends instants as UTC (an explicit
// trailing "Z" — see iso_utc() in backend/models.py), so `new Date(iso)`
// here is parsed correctly before we convert it for display.
//
// Pure calendar dates (a compliance due date, a production date, an
// attendance date — "2026-09-10" with no time component at all) are a
// different case: they must NOT go through a timezone conversion, or a date
// typed as the 10th could render as the 9th or 11th depending on the
// conversion direction. Those are matched by DATE_ONLY_RE below and
// formatted as the literal calendar date, untouched by any timezone.
const APP_TIMEZONE = 'Asia/Kolkata';
const DATE_ONLY_RE = /^(\d{4})-(\d{2})-(\d{2})$/;

function fmtDate(iso) {
  if (!iso) return '—';
  const m = DATE_ONLY_RE.exec(iso);
  if (m) {
    // Parse the Y/M/D as UTC and format with timeZone:'UTC' so the literal
    // digits are what's shown, no matter the viewer's device timezone.
    const d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]));
    return d.toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric', timeZone: 'UTC' });
  }
  const d = new Date(iso);
  return d.toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric', timeZone: APP_TIMEZONE });
}
function fmtDateTime(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  return d.toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: APP_TIMEZONE }) + ' IST';
}
function sevClass(s) { return { High: 'badge-high', Medium: 'badge-medium', Low: 'badge-low' }[s] || ''; }
function escBadge(level) {
  if (!level || level === 'NONE') return '';
  const map = {
    DUE_SOON: ['Due Soon', 'badge-medium'],
    OVERDUE: ['Overdue', 'badge-high'],
    ESCALATED_MANAGER: ['Escalated', 'badge-HIGH'],
    ESCALATED_HEAD_OFFICE: ['Escalated to HO', 'badge-CRITICAL'],
  };
  const [label, cls] = map[level] || [level, 'badge-medium'];
  return ` <span class="badge ${cls}" style="margin-left:4px;">${label}</span>`;
}
function toast(msg, isErr) {
  const t = document.getElementById('toast');
  t.textContent = msg; t.className = 'toast' + (isErr ? ' error' : '');
  t.style.display = 'block';
  setTimeout(() => t.style.display = 'none', 3200);
}
/* Sensible minimum pixel width for a chart's scroll container so labels stay
   readable — roughly 45px per data point, floored at 480 (a small phone's
   viewport) so short trends never force an unnecessary scrollbar. */
function chartMinWidth(labels) {
  const n = (labels && labels.length) || 0;
  return Math.max(480, n * 45);
}

function getLocation() {
  return new Promise((resolve) => {
    if (!navigator.geolocation) return resolve({ error: 'unsupported' });
    navigator.geolocation.getCurrentPosition(
      pos => resolve({
        lat: pos.coords.latitude,
        lng: pos.coords.longitude,
        accuracy: pos.coords.accuracy,
        timestamp: pos.timestamp || Date.now()
      }),
      err => {
        let reason = 'unavailable';
        if (err.code === 1) reason = 'denied';
        else if (err.code === 2) reason = 'unavailable';
        else if (err.code === 3) reason = 'timeout';
        resolve({ error: reason });
      },
      { timeout: 10000, enableHighAccuracy: true, maximumAge: 0 }
    );
  });
}

// Shared gate for the field-reporting forms where geolocation is mandatory
// (worker/inspector issue reports, inspections, environmental observations,
// grievances). Returns true only when `coords` holds a successfully
// captured, valid lat/lng pair. On failure it shows the required message
// and leaves it to the caller to re-enable its submit button - it never
// substitutes default/mine coordinates and never lets submission proceed.
function requireValidLocation(coords) {
  const valid = !!coords && !coords.error &&
    typeof coords.lat === 'number' && typeof coords.lng === 'number' &&
    Number.isFinite(coords.lat) && Number.isFinite(coords.lng);
  if (!valid) toast('Location is required to submit this report.', true);
  return valid;
}

function formatGpsBox(coords, knownLocationText) {
  if (!coords || coords.error) {
    if (coords && coords.error === 'denied') return 'Location access was denied. Please enable location permissions.';
    if (coords && coords.error === 'timeout') return 'Location request timed out. You can still proceed.';
    return 'Location unavailable — you can still submit.';
  }
  const latStr = coords.lat.toFixed(4);
  const lngStr = coords.lng.toFixed(4);
  const accStr = coords.accuracy ? `Accuracy: ±${Math.round(coords.accuracy)} m` : '';
  const timeStr = coords.timestamp ? `Captured: ${new Date(coords.timestamp).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', timeZone: APP_TIMEZONE })}` : '';
  const areaLine = (knownLocationText && knownLocationText.trim()) ? esc(knownLocationText.trim()) : 'Area could not be identified';

  return `
    <div style="font-weight:600;margin-bottom:3px;color:var(--ok);">Location captured</div>
    <div style="color:var(--paper);font-size:12.5px;font-weight:500;">${areaLine}</div>
    <div style="font-family:monospace;font-size:12px;margin:2px 0;color:var(--paper-dim);">${latStr}, ${lngStr}</div>
    <div style="font-size:11.5px;color:var(--paper-faint);">${[accStr, timeStr].filter(Boolean).join(' · ')}</div>
  `;
}

function setupFormLocationCapture(boxId, locationTextId, onCaptured) {
  const box = document.getElementById(boxId);
  if (!box) return;
  box.innerHTML = `
    <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
      <span style="font-size:12.5px;color:var(--paper-dim);"><i data-lucide="map-pin" width="13" height="13" style="vertical-align:-2px;"></i> Location not captured yet</span>
      <button type="button" class="btn btn-sm btn-outline" id="btn_${boxId}">Get Current Location</button>
    </div>`;
  const btn = document.getElementById(`btn_${boxId}`);
  if (btn) {
    btn.onclick = async () => {
      btn.disabled = true;
      btn.textContent = 'Capturing…';
      box.innerHTML = '<span style="font-size:12.5px;color:var(--paper-dim);"><i data-lucide="locate-fixed" width="13" height="13" style="vertical-align:-2px;"></i> Requesting location access…</span>';
      const c = await getLocation();
      if (c && !c.error) {
        const knownLoc = (locationTextId && document.getElementById(locationTextId)?.value) || ME.mine_name;
        box.innerHTML = formatGpsBox(c, knownLoc);
        box.classList.add('ok');
        if (onCaptured) onCaptured(c);
      } else {
        box.innerHTML = `
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
            <span style="font-size:12.5px;color:var(--critical);">${c && c.error === 'denied' ? 'Permission denied' : 'Location unavailable'}</span>
            <button type="button" class="btn btn-sm btn-outline" id="btn_${boxId}">Try Again</button>
          </div>`;
        box.classList.remove('ok');
        toast('Location access unavailable or denied.', true);
        setupFormLocationCapture(boxId, locationTextId, onCaptured);
      }
    };
  }
}
async function populateLocationSelect(wrapId) {
  try {
    const d = await api('/gis/locations');
    if (!d.locations.length) return;
    const wrap = document.getElementById(wrapId);
    wrap.innerHTML = `<label>Registered Location (optional)</label>
      <select id="locationIdSelect"><option value="">— Use free-text location above —</option>
      ${d.locations.map(l => `<option value="${l.id}">${esc(l.path)}</option>`).join('')}</select>`;
  } catch (e) { /* not fatal - free-text location still works */ }
}

/* ---------- offline queue (IndexedDB) ---------- */
const OFFLINE_DB_NAME = 'mineguard-offline';
const OFFLINE_STORE = 'pending-issues';

function openOfflineDB() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(OFFLINE_DB_NAME, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(OFFLINE_STORE, { keyPath: 'id', autoIncrement: true });
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}
async function queueOfflineIssue(fields, fileBlob, fileName) {
  const db = await openOfflineDB();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(OFFLINE_STORE, 'readwrite');
    tx.objectStore(OFFLINE_STORE).add({ fields, fileBlob: fileBlob || null, fileName: fileName || null, queued_at: new Date().toISOString() });
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}
async function getQueuedIssues() {
  const db = await openOfflineDB();
  return new Promise((resolve) => {
    const tx = db.transaction(OFFLINE_STORE, 'readonly');
    const req = tx.objectStore(OFFLINE_STORE).getAll();
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => resolve([]);
  });
}
async function removeQueuedIssue(id) {
  const db = await openOfflineDB();
  return new Promise((resolve) => {
    const tx = db.transaction(OFFLINE_STORE, 'readwrite');
    tx.objectStore(OFFLINE_STORE).delete(id);
    tx.oncomplete = () => resolve();
  });
}
async function syncOfflineQueue() {
  const queued = await getQueuedIssues();
  if (!queued.length) return;
  let synced = 0;
  for (const item of queued) {
    try {
      const fd = new FormData();
      Object.entries(item.fields).forEach(([k, v]) => fd.append(k, v));
      if (item.fileBlob) fd.append('evidence', item.fileBlob, item.fileName || 'evidence.jpg');
      const res = await fetch('/api/issues', { method: 'POST', body: fd, credentials: 'same-origin' });
      if (res.ok) { await removeQueuedIssue(item.id); synced++; }
    } catch (e) { break; /* still offline - stop and retry later */ }
  }
  if (synced) toast(`${synced} offline report(s) synced.`);
}
window.addEventListener('online', syncOfflineQueue);
if (navigator.serviceWorker) {
  navigator.serviceWorker.register('/sw.js', { scope: '/' }).then((reg) => {
    if ('sync' in reg) reg.sync.register('mineguard-sync-issues').catch(() => {});
  }).catch(() => {});
  navigator.serviceWorker.addEventListener('message', (event) => {
    if (event.data && event.data.type === 'MINEGUARD_SYNC_REQUEST') syncOfflineQueue();
  });
}
if (navigator.onLine) syncOfflineQueue();

/* ---------- notifications ---------- */
async function refreshNotifications() {
  try {
    const d = await api('/notifications');
    const countEl = document.getElementById('notifCount');
    if (d.unread_count > 0) { countEl.textContent = d.unread_count > 9 ? '9+' : d.unread_count; countEl.classList.remove('hidden'); }
    else countEl.classList.add('hidden');
    const panel = document.getElementById('notifPanel');
    panel.innerHTML = d.notifications.length ? d.notifications.map(n => `
      <div class="tl-item" style="cursor:pointer;background:${n.is_read ? 'transparent' : 'var(--blue-light)'};" onclick="openNotification(${n.id}, '${n.entity_type}', ${n.entity_id})">
        <div class="tl-dot-wrap"><div class="tl-dot"></div></div>
        <div><div class="tl-time">${fmtDateTime(n.created_at)}</div><div class="tl-text" style="font-weight:${n.is_read ? '400' : '600'};">${esc(n.message)}</div></div>
      </div>`).join('') : `<div class="empty">No notifications yet.</div>`;
  } catch (e) { /* not logged in or transient error, ignore */ }
}
async function openNotification(id, entityType, entityId) {
  await api(`/notifications/${id}/read`, { method: 'POST' }).catch(() => {});
  document.getElementById('notifPanel').classList.add('hidden');
  refreshNotifications();
  if (entityType === 'issue' && entityId) location.hash = `#/issues/${entityId}`;
}
document.addEventListener('click', (e) => {
  const wrap = document.getElementById('notifBellWrap');
  if (!wrap) return;
  if (wrap.contains(e.target)) {
    if (e.target.closest('#notifBell')) document.getElementById('notifPanel').classList.toggle('hidden');
  } else {
    document.getElementById('notifPanel').classList.add('hidden');
  }
});
setInterval(refreshNotifications, 30000);

/* ---------- shell ---------- */
function renderShell() {
  const initials = (ME.name || '?').split(' ').filter(Boolean).map(x => x[0]).slice(0, 2).join('').toUpperCase() || '?';
  document.getElementById('userName').textContent = ME.name;
  document.getElementById('userRole').textContent = ROLE_LABEL[ME.role] || ME.role;
  const avatarInitEl = document.getElementById('avatarInit');
  if (avatarInitEl) avatarInitEl.textContent = initials;
  const upmNameEl = document.getElementById('upmName');
  if (upmNameEl) upmNameEl.textContent = ME.name;
  const upmMetaEl = document.getElementById('upmMeta');
  if (upmMetaEl) upmMetaEl.textContent = [ME.employee_id, ME.mine_name || ME.department || 'Corporate'].filter(Boolean).join(' · ');
  document.getElementById('mineBadge').innerHTML = ME.mine_name
    ? `${esc(ME.mine_name)}<b>Assigned Mine</b>` : `${esc(ME.department || 'Corporate')}<b>Department</b>`;

  const nav = document.getElementById('sidebarNav');
  nav.innerHTML = (NAV[ME.role] || []).map(([route, label]) =>
    `<div class="nav-item" data-route="${route}" onclick="location.hash='#/${route}'"><span class="dot"></span>${label}</div>`
  ).join('');

  async function doLogout() {
    await api('/auth/logout', { method: 'POST' });
    window.location.href = '/';
  }
  document.getElementById('logoutBtn').onclick = doLogout;

  const userChipBtn = document.getElementById('userChipBtn');
  const userProfileMenu = document.getElementById('userProfileMenu');
  const upmProfileBtn = document.getElementById('upmProfileBtn');
  const upmLogoutBtn = document.getElementById('upmLogoutBtn');
  if (userChipBtn && userProfileMenu) {
    const toggleProfileMenu = (e) => {
      e.stopPropagation();
      document.getElementById('notifPanel')?.classList.add('hidden');
      document.getElementById('searchResultsPanel')?.classList.add('hidden');
      userProfileMenu.classList.toggle('hidden');
    };
    userChipBtn.onclick = toggleProfileMenu;
    userChipBtn.onkeydown = (e) => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggleProfileMenu(e); }
    };
    document.addEventListener('click', (e) => {
      if (!e.target.closest('#userChipWrap')) userProfileMenu.classList.add('hidden');
    });
  }
  if (upmProfileBtn && userProfileMenu) {
    upmProfileBtn.onclick = () => {
      userProfileMenu.classList.add('hidden');
      location.hash = '#/profile';
    };
  }
  if (upmLogoutBtn) upmLogoutBtn.onclick = doLogout;

  setupTopbarSearch();
  const toggle = document.getElementById('sidebarToggle');
  const sidebar = document.querySelector('.sidebar');

  // Create overlay backdrop for mobile if it doesn't exist
  let overlay = document.getElementById('sidebarOverlay');
  if (!overlay) {
    overlay = document.createElement('div');
    overlay.id = 'sidebarOverlay';
    overlay.style.cssText = 'display:none;position:fixed;inset:0;z-index:29;background:rgba(0,0,0,0.45);';
    document.body.appendChild(overlay);
  }

  function openSidebar() {
    sidebar.classList.add('open');
    overlay.style.display = 'block';
    document.body.style.overflow = 'hidden';
  }
  function closeSidebar() {
    sidebar.classList.remove('open');
    overlay.style.display = 'none';
    document.body.style.overflow = '';
  }

  if (toggle) toggle.onclick = () => sidebar.classList.contains('open') ? closeSidebar() : openSidebar();
  overlay.onclick = closeSidebar;

  // Close sidebar on nav item click on mobile
  document.getElementById('sidebarNav').addEventListener('click', () => {
    if (window.innerWidth < 900) closeSidebar();
  });
}
function setActiveNav(route) {
  document.querySelectorAll('.nav-item[data-route]').forEach(el => el.classList.toggle('active', el.dataset.route === route));
}
function setCrumb(label) {
  document.getElementById('crumb').innerHTML = `Home <span>&rsaquo;</span> <b>${esc(label)}</b>`;
}
function setContent(html) { document.getElementById('content').innerHTML = html; }

function setupTopbarSearch() {
  const input = document.getElementById('topbarSearch');
  const clearBtn = document.getElementById('topbarSearchClear');
  const panel = document.getElementById('searchResultsPanel');
  if (!input || !panel) return;

  let activeIdx = -1;
  const navEntries = [
    ...(NAV[ME.role] || []).map(([route, label]) => ({
      title: label,
      sub: 'Page',
      hash: `#/${route}`,
      keywords: `${label} ${route}`.toLowerCase(),
    })),
    { title: 'My Profile', sub: 'Account', hash: '#/profile', keywords: 'profile account user me' },
  ];

  function getMatches(q) {
    const query = q.trim().toLowerCase();
    const results = [];
    for (const item of navEntries) {
      if (!query || item.keywords.includes(query)) results.push(item);
    }
    if (query) {
      const rows = document.querySelectorAll('#content tbody tr.row-click');
      let rowHits = 0;
      rows.forEach((tr) => {
        if (rowHits >= 4) return;
        const txt = (tr.textContent || '').replace(/\s+/g, ' ').trim();
        if (txt.toLowerCase().includes(query)) {
          const onClickAttr = tr.getAttribute('onclick') || '';
          const m = /location\.hash='([^']+)'/.exec(onClickAttr);
          if (m) {
            results.push({
              title: txt.slice(0, 48) + (txt.length > 48 ? '…' : ''),
              sub: 'On this page',
              hash: m[1],
            });
            rowHits++;
          }
        }
      });
    }
    return results.slice(0, 8);
  }

  function renderResults() {
    const q = input.value;
    if (clearBtn) clearBtn.classList.toggle('hidden', !q);
    const matches = getMatches(q);
    activeIdx = matches.length ? 0 : -1;
    if (!matches.length) {
      panel.innerHTML = `<div class="search-group-label">No matching pages or items</div>`;
    } else {
      panel.innerHTML = `<div class="search-group-label">${q.trim() ? 'Quick Results' : 'Quick Navigation'}</div>` +
        matches.map((m, idx) => `
          <div class="search-item${idx === activeIdx ? ' active' : ''}" data-hash="${esc(m.hash)}">
            <span>${esc(m.title)}</span>
            <span class="search-item-sub">${esc(m.sub)}</span>
          </div>`).join('');
      panel.querySelectorAll('.search-item').forEach(el => {
        el.onmousedown = (e) => {
          e.preventDefault();
          navigateFromSearch(el.dataset.hash);
        };
      });
    }
    panel.classList.remove('hidden');
  }

  function navigateFromSearch(hash) {
    panel.classList.add('hidden');
    input.blur();
    if (hash) location.hash = hash;
  }

  input.addEventListener('focus', () => {
    document.getElementById('userProfileMenu')?.classList.add('hidden');
    document.getElementById('notifPanel')?.classList.add('hidden');
    renderResults();
  });
  input.addEventListener('input', renderResults);
  input.addEventListener('keydown', (e) => {
    const items = panel.querySelectorAll('.search-item');
    if (e.key === 'Escape') {
      panel.classList.add('hidden');
      input.blur();
      return;
    }
    if (!items.length) return;
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      activeIdx = (activeIdx + 1) % items.length;
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      activeIdx = (activeIdx - 1 + items.length) % items.length;
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const target = items[Math.max(0, activeIdx)];
      if (target) navigateFromSearch(target.dataset.hash);
      return;
    } else {
      return;
    }
    items.forEach((el, i) => el.classList.toggle('active', i === activeIdx));
  });

  if (clearBtn) {
    clearBtn.onclick = () => {
      input.value = '';
      clearBtn.classList.add('hidden');
      input.focus();
      renderResults();
    };
  }

  document.addEventListener('click', (e) => {
    if (!e.target.closest('#topbarSearchWrap')) panel.classList.add('hidden');
  });
}

/* ---------- router ---------- */
const ROUTES = {
  'dashboard': viewDashboard,
  'attendance': viewAttendance,
  'workforce': viewWorkforceAttendance,
  'grievances': viewGrievances,
  'environment': viewEnvironmental,
  'approvals': viewApprovals,
  'reports': viewReports,
  'report-issue': viewReportIssue,
  'my-reports': viewMyReports,
  'issues': viewIssues,
  'inspections': viewInspections,
  'new-inspection': viewNewInspection,
  'my-tasks': viewMyTasks,
  'risk': viewRisk,
  'mines': viewMines,
  'compliance': viewCompliance,
  'contractors': viewContractors,
  'production': viewProduction,
  'map': viewMineMap,
  'employees': viewEmployees,
  'mines-admin': viewMinesAdmin,
  'locations-admin': viewLocationsAdmin,
  'audit': viewAudit,
  'profile': viewProfile,
};

let _routeSeq = 0;
function router() {
  const seq = ++_routeSeq;
  let hash = location.hash.replace('#/', '') || 'dashboard';
  const [base, param] = hash.split('/');
  setActiveNav(base);
  document.getElementById('userProfileMenu')?.classList.add('hidden');
  document.getElementById('searchResultsPanel')?.classList.add('hidden');
  document.getElementById('notifPanel')?.classList.add('hidden');

  const syncRoutes = new Set(['profile', 'report-issue', 'new-inspection']);
  if (!syncRoutes.has(base) && !param) {
    setContent(`<div class="empty">Loading...</div>`);
  }

  const onErr = (e) => {
    if (seq !== _routeSeq) return;
    setContent(`<div class="empty">Something went wrong loading this page — ${esc(e.message || 'unknown error')}. <span class="link" onclick="router()">Retry</span></div>`);
  };

  if (base === 'issues' && param) return Promise.resolve(viewIssueDetail(param)).catch(onErr);
  if (base === 'tasks' && param) return Promise.resolve(viewTaskDetail(param)).catch(onErr);
  if (base === 'grievances' && param) return Promise.resolve(viewGrievanceDetail(param)).catch(onErr);
  if (base === 'environment' && param) return Promise.resolve(viewEnvironmentalDetail(param)).catch(onErr);
  if (base === 'inspections' && param) return Promise.resolve(viewInspectionDetail(param)).catch(onErr);
  if (base === 'contractors' && param) return Promise.resolve(viewContractorDetail(param)).catch(onErr);
  if (base === 'dashboard' && ME.role === 'regulatory') return Promise.resolve(viewRegulatoryDashboard()).catch(onErr);
  const fn = ROUTES[base] || ROUTES['dashboard'];
  Promise.resolve(fn()).catch(onErr);
}
window.addEventListener('hashchange', router);
renderShell();
refreshNotifications();
router();

let _hydrateQueued = false;
function hydrateIcons() {
  if (!window.lucide || !document.querySelector('[data-lucide]')) return;
  if (_hydrateQueued) return;
  _hydrateQueued = true;
  requestAnimationFrame(() => {
    _hydrateQueued = false;
    if (window.lucide && document.querySelector('[data-lucide]')) {
      window.lucide.createIcons();
    }
  });
}
new MutationObserver(() => {
  if (window.lucide && !_hydrateQueued) hydrateIcons();
}).observe(document.body, { childList: true, subtree: true });
(function waitForLucideAndHydrate(attemptsLeft) {
  if (window.lucide) { hydrateIcons(); return; }
  if (attemptsLeft <= 0) return;
  setTimeout(() => waitForLucideAndHydrate(attemptsLeft - 1), 100);
})(100);

/* ===================== DASHBOARD ===================== */
async function viewDashboard(mineId) {
  setCrumb('Dashboard');
  setContent(`<div class="empty">Loading dashboard...</div>`);
  const qs = mineId ? `?mine_id=${encodeURIComponent(mineId)}` : '';
  const [{ mines }, d] = await Promise.all([getMinesCached(), api('/dashboard' + qs)]);
  const c = d.counts;
  const filterHTML = mineFilterHTML(mines, mineId, 'viewDashboard');
  const isWorker = ME.role === 'worker';
  const isInspector = ME.role === 'inspector';
  const issuesLink = isWorker ? '#/my-reports' : '#/issues';
  const inspectionsLink = '#/inspections';

  const svgIcons = {
    issues: `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>`,
    alert: `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>`,
    clock: `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>`,
    check: `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg>`
  };

  // Statistic cards (different for inspector)
  const cardsHTML = isInspector ? `
    <div class="grid grid-4 mb-16">
      <div class="card"><div class="stat"><div class="icon icon-blue">${svgIcons.issues}</div><div><div class="label">Inspections</div><div class="num">${d.inspector_counts?.total_inspections || 0}</div><span class="link" onclick="location.hash='${inspectionsLink}'">View all ›</span></div></div></div>
      <div class="card"><div class="stat"><div class="icon icon-warn">${svgIcons.alert}</div><div><div class="label">Open Findings</div><div class="num">${d.inspector_counts?.open_findings || 0}</div><span class="link" onclick="location.hash='${issuesLink}'">View all ›</span></div></div></div>
      <div class="card"><div class="stat"><div class="icon icon-crit">${svgIcons.clock}</div><div><div class="label">High‑Risk Findings</div><div class="num">${d.inspector_counts?.high_risk_findings || 0}</div><span class="link" onclick="location.hash='${issuesLink}'">View all ›</span></div></div></div>
      <div class="card"><div class="stat"><div class="icon icon-ok">${svgIcons.check}</div><div><div class="label">Pending Follow‑up</div><div class="num">${d.inspector_counts?.pending_followup || 0}</div><span class="link" onclick="location.hash='${issuesLink}'">View all ›</span></div></div></div>
    </div>`
    : `
    <div class="grid grid-4 mb-16">
      <div class="card"><div class="stat"><div class="icon icon-blue">${svgIcons.issues}</div><div><div class="label">Open Issues</div><div class="num">${c.open_issues}</div><span class="link" onclick="location.hash='${issuesLink}'">View all ›</span></div></div></div>
      <div class="card"><div class="stat"><div class="icon icon-warn">${svgIcons.alert}</div><div><div class="label">High Risk Issues</div><div class="num">${c.high_risk}</div><span class="link" onclick="location.hash='${issuesLink}'">View all ›</span></div></div></div>
      <div class="card"><div class="stat"><div class="icon icon-crit">${svgIcons.clock}</div><div><div class="label">${isWorker ? 'In Progress' : 'Overdue Actions'}</div><div class="num">${isWorker ? (c.in_progress || 0) : c.overdue}</div><span class="link" onclick="location.hash='${issuesLink}'">View all ›</span></div></div></div>
      <div class="card"><div class="stat"><div class="icon icon-ok">${svgIcons.check}</div><div><div class="label">Pending Verification</div><div class="num">${c.pending_verification}</div><span class="link" onclick="location.hash='${issuesLink}'">View all ›</span></div></div></div>
    </div>`;

  // Recent Issues table (used for workers)
  const recentIssuesHTML = `
    <div class="card">
      <div class="card-head"><h3>Recent Issues</h3><span class="link" onclick="location.hash='${issuesLink}'">View all</span></div>
      <div class="table-wrap">
        <table>
          <thead><tr><th class="col-id">Issue ID</th><th>Category</th><th>Location</th><th class="col-sev">Severity</th><th class="col-status">Status</th><th class="col-date">Reported On</th></tr></thead>
          <tbody>${d.recent_issues.length ? d.recent_issues.map(i => `
                <tr class="row-click" onclick="location.hash='#/issues/${i.id}'">
                  <td><b>${i.code}</b></td><td>${esc(i.category)}</td><td>${esc(i.location_text || '—')}</td>
                  <td><span class="badge ${sevClass(i.severity)}">${i.severity}</span></td>
                  <td><span class="badge badge-${i.status}">${i.status.replace('_',' ')}</span></td>
                  <td>${fmtDate(i.created_at)}</td>
                </tr>`).join('') : `<tr><td colspan="6" class="empty">No issues yet.</td></tr>`}
          </tbody>
        </table>
      </div>
    </div>`;

  // Recent Inspections table (used for inspector)
  const recentInspectionsHTML = d.recent_inspections && d.recent_inspections.length ? `
    <div class="card">
      <div class="card-head"><h3>Recent Inspections</h3></div>
      <div class="table-wrap">
        <table>
          <thead><tr><th class="col-id">Inspection ID</th><th>Inspector</th><th>Location</th><th class="col-date">Date</th></tr></thead>
          <tbody>${d.recent_inspections.map(ins => `
                <tr class="row-click" onclick="location.hash='#/inspections/${ins.id}'">
                  <td><b>${ins.code}</b></td><td>${esc(ins.inspector_name)}</td><td>${esc(ins.location_text || '—')}</td>
                  <td>${fmtDate(ins.inspection_date)}</td>
                </tr>`).join('')}
          </tbody>
        </table>
      </div>
    </div>` : '';

  setContent(`
    <h1 class="page-title">Dashboard</h1>
    <p class="page-sub">${ME.mine_name ? `Operational overview for ${esc(ME.mine_name)}.` : "Organisation-wide operational overview."}</p>
    ${filterHTML}
    ${cardsHTML}${isInspector
      ? `<div class="card-pad mb-16" style="background:#fff;border:1px solid #E1E8EE;border-radius:6px;"><div class="chart-scroll"><div class="chart-inner" style="min-width:${chartMinWidth(d.inspector_trend && d.inspector_trend.labels)}px;"><canvas id="inspectorTrend"></canvas></div></div></div>`
      : `<div class="card-pad mb-16" style="background:#fff;border:1px solid #E1E8EE;border-radius:6px;"><div class="chart-scroll"><div class="chart-inner" style="min-width:${chartMinWidth(d.trend && d.trend.labels)}px;"><canvas id="trendChart"></canvas></div></div></div>`}
    ${isInspector ? recentInspectionsHTML : recentIssuesHTML}
    ${isWorker || isInspector ? '' : `
    <div class="grid grid-2">
      <div class="card mb-16">
        <div class="card-head"><h3>Requires Attention</h3><span class="link" onclick="location.hash='${issuesLink}'">View all</span></div>
        ${d.requires_attention.length ? d.requires_attention.map(a => `
          <div class="attn-item ${a.severity}" onclick="location.hash='#/issues/${a.issue_id}'">
            <div class="attn-dot"></div><div><div class="t">${esc(a.title)}</div><div class="s">${esc(a.subtitle)}</div></div>
          </div>`).join('') : `<div class="empty">Nothing needs attention right now.</div>`}
      </div>
      <div class="card mb-16">
        <div class="card-head"><h3>Recent Activity</h3>${ME.role === 'admin' ? `<span class="link" onclick="location.hash='#/audit'">View all</span>` : ''}</div>
        ${d.activity.length ? d.activity.map(a => `
          <div class="tl-item">
            <div class="tl-dot-wrap"><div class="tl-dot"></div><div class="tl-line"></div></div>
            <div><div class="tl-time">${fmtDateTime(a.timestamp)}</div><div class="tl-text">${esc(a.action)}</div><div class="tl-by">${esc(a.user_name)}</div></div>
          </div>`).join('') : `<div class="empty">No recent activity.</div>`}
      </div>
    </div>`}
  `);

  // Initialize trend chart for both roles
  if (isInspector) {
    const hasData = d.inspector_trend && d.inspector_trend.counts && d.inspector_trend.counts.some(c => c > 0);
    if (hasData) {
      new Chart(document.getElementById('inspectorTrend'), {
        type: 'line',
        data: {
          labels: d.inspector_trend.labels,
          datasets: [{
            label: 'Inspections',
            data: d.inspector_trend.counts,
            borderColor: '#28a745',
            backgroundColor: 'rgba(40,167,69,0.10)',
            tension: 0.35,
            fill: true,
            pointBackgroundColor: '#28a745'
          }]
        },
        options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { y: { beginAtZero: true, ticks: { precision: 0 } } } }
      });
    } else {
      // empty state for inspector trend
      const canvas = document.getElementById('inspectorTrend');
      if (canvas) canvas.closest('.chart-scroll').outerHTML = '<div class="empty">No inspection trend data available yet.</div>';
    }
  } else {
    const trendCanvas = document.getElementById('trendChart');
    if (trendCanvas) {
      new Chart(trendCanvas, {
        type: 'line',
        data: {
          labels: d.trend.labels,
          datasets: [{
            label: 'New Issues',
            data: d.trend.new_issues,
            borderColor: '#2F6FE4',
            backgroundColor: 'rgba(47,111,228,0.10)',
            tension: 0.35,
            fill: true,
            pointBackgroundColor: '#2F6FE4'
          }]
        },
        options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { y: { beginAtZero: true, ticks: { precision: 0 } } } }
      });
    }
  }
}

/* ===================== REPORT ISSUE (worker/inspector) ===================== */
function viewReportIssue() {
  setCrumb('Report Issue');
  const categories = ['Safety', 'Environment', 'Equipment', 'Labour', 'Compliance', 'Other'];
  setContent(`
    <h1 class="page-title">Report an Issue</h1>
    <p class="page-sub">Submit a field observation for review by your Mine Manager.</p>
    <div class="card card-pad" style="max-width:640px;">
      <form id="issueForm">
        <div class="field">
          <label>What did you observe?</label>
          <div class="option-grid" id="catGrid">
            ${categories.map(c => `<div class="opt" data-cat="${c}">${c}</div>`).join('')}
          </div>
        </div>
        <div class="field">
          <label>Severity</label>
          <select id="severity" required>
            <option value="">Select severity</option>
            <option>Low</option><option>Medium</option><option>High</option>
          </select>
        </div>
        <div class="field">
          <label>Describe the issue</label>
          <textarea id="description" rows="4" placeholder="What happened, and where?" required></textarea>
        </div>
        <div class="field">
          <label>Location (section / area)</label>
          <input type="text" id="locationText" placeholder="e.g. Mine A – Section 3">
        </div>
        <div class="field" id="locSelectWrap"></div>
        <div class="field">
          <label>Add evidence (photo or video)</label>
          <div class="upload-box" id="uploadBox"><i data-lucide="camera" width="13" height="13" style="vertical-align:-2px;"></i> Tap to take a photo/video or upload one</div>
          <input type="file" id="fileInput" accept="image/*,video/*" capture="environment" class="hidden">
        </div>
        <div class="field">
          <label>Location capture</label>
          <div class="gps-box" id="gpsBox"><i data-lucide="map-pin" width="13" height="13" style="vertical-align:-2px;"></i> Capturing device location...</div>
        </div>
        <button type="submit" class="btn btn-primary btn-block" id="submitBtn">Submit Report</button>
      </form>
    </div>
  `);

  document.querySelectorAll('#catGrid .opt').forEach(el => el.onclick = () => {
    document.querySelectorAll('#catGrid .opt').forEach(o => o.classList.remove('selected'));
    el.classList.add('selected');
  });

  populateLocationSelect('locSelectWrap');

  const uploadBox = document.getElementById('uploadBox');
  const fileInput = document.getElementById('fileInput');
  uploadBox.onclick = () => fileInput.click();
  fileInput.onchange = () => {
    if (fileInput.files[0]) {
      uploadBox.innerHTML = '<i data-lucide="check" width="13" height="13" style="vertical-align:-2px;"></i> ' + esc(fileInput.files[0].name);
      uploadBox.classList.add('has-file');
    }
  };

  let coords = null;
  setupFormLocationCapture('gpsBox', 'locationText', (c) => { coords = c; });

  document.getElementById('issueForm').onsubmit = async (e) => {
    e.preventDefault();
    const cat = document.querySelector('#catGrid .opt.selected');
    if (!cat) return toast('Please select what you observed', true);
    if (!requireValidLocation(coords)) return;
    const btn = document.getElementById('submitBtn');
    btn.disabled = true; btn.textContent = 'Submitting...';

    const fd = new FormData();
    fd.append('category', cat.dataset.cat);
    fd.append('severity', document.getElementById('severity').value);
    fd.append('description', document.getElementById('description').value);
    fd.append('location_text', document.getElementById('locationText').value);
    const locSel = document.getElementById('locationIdSelect');
    if (locSel && locSel.value) fd.append('location_id', locSel.value);
    fd.append('captured_at', new Date().toISOString());
    fd.append('latitude', coords.lat); fd.append('longitude', coords.lng);
    if (fileInput.files[0]) fd.append('evidence', fileInput.files[0]);

    try {
      const res = await fetch('/api/issues', { method: 'POST', body: fd, credentials: 'same-origin' });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error);
      renderSubmittedScreen(data.issue.code, data.issue.id);
    } catch (err) {
      if (!navigator.onLine || err.message === 'Failed to fetch') {
        const fields = { category: cat.dataset.cat, severity: document.getElementById('severity').value,
          description: document.getElementById('description').value, location_text: document.getElementById('locationText').value,
          captured_at: new Date().toISOString(), latitude: coords.lat, longitude: coords.lng };
        await queueOfflineIssue(fields, fileInput.files[0] || null, fileInput.files[0]?.name);
        renderOfflineQueuedScreen();
        return;
      }
      toast(err.message, true);
      btn.disabled = false; btn.textContent = 'Submit Report';
    }
  };
}
function renderOfflineQueuedScreen() {
  setContent(`
    <div class="card card-pad" style="max-width:440px;margin:40px auto;text-align:center;">
      <div class="success-check" style="background:var(--warning-bg);color:var(--warning);"><i data-lucide="wifi-off" width="28" height="28" style="vertical-align:-2px;vertical-align:middle;"></i></div>
      <h2 style="margin:0 0 4px;color:var(--navy);">Saved Offline</h2>
      <p class="text-muted" style="margin-bottom:22px;">No connection right now — your report is saved on this device and will be sent automatically once you're back online.</p>
      <button class="btn btn-primary" onclick="location.hash='#/dashboard'">Back to Dashboard</button>
    </div>
  `);
}
function renderSubmittedScreen(code, id) {
  setContent(`
    <div class="card card-pad" style="max-width:440px;margin:40px auto;text-align:center;">
      <div class="success-check"><i data-lucide="check" width="28" height="28" style="vertical-align:-2px;vertical-align:middle;"></i></div>
      <h2 style="margin:0 0 4px;color:var(--navy);">Report Submitted</h2>
      <p class="text-muted" style="margin:0 0 6px;">Issue ID</p>
      <p style="font-weight:700;font-size:18px;margin:0 0 16px;">${code}</p>
      <p class="text-muted" style="margin-bottom:22px;">Your report has been sent for review.</p>
      <button class="btn btn-primary" onclick="location.hash='#/issues/${id}'">View Report →</button>
    </div>
  `);
}

/* ===================== MY REPORTS (worker) ===================== */
async function viewMyReports() {
  setCrumb('My Reports');
  const d = await api('/issues');
  renderIssueTable('My Reports', "Issues you've reported.", d.issues, false);
}

/* ===================== ISSUES (manager/inspector/officer/admin) ===================== */
async function viewIssues(mineId) {
  setCrumb('Issues');
  const qs = mineId ? `?mine_id=${encodeURIComponent(mineId)}` : '';
  const [{ mines }, d] = await Promise.all([getMinesCached(), api('/issues' + qs)]);
  const filterHTML = mineFilterHTML(mines, mineId, 'viewIssues');
  renderIssueTable('Issues', 'All issues within your mine access.', d.issues, true, filterHTML);
}
/* Shared mine-filter dropdown — only rendered when the viewer can actually
   see more than one mine (head_office/regulatory/admin, or a manager/
   inspector granted extra mines via user_mine_access). A single-mine viewer
   never sees a pointless one-option dropdown. `onChangeFn` is the name of
   the view function to re-invoke with the chosen mine_id (or none, for
   "All mines"). */
function mineFilterHTML(mines, selectedId, onChangeFn) {
  if (!mines || mines.length <= 1) return '';
  return `
    <div class="mb-16">
      <select onchange="${onChangeFn}(this.value || undefined)" style="background:var(--panel);color:var(--paper);border:1px solid var(--line);border-radius:8px;padding:8px 12px;font-size:13px;">
        <option value="">All mines you can access (${mines.length})</option>
        ${mines.map(m => `<option value="${m.id}" ${String(m.id) === String(selectedId || '') ? 'selected' : ''}>${esc(m.name)}</option>`).join('')}
      </select>
    </div>`;
}
function renderIssueTable(title, sub, issues, showFilters, filterHTML) {
  // Source / Reported By / Role make it clear whether an issue came straight
  // from a Worker Report or was raised as an Inspection Finding (and by
  // whom) - see Issue.to_dict()'s "source"/"reporter_role" fields. Deadline
  // surfaces the corrective-action deadline the Manager set (Issue.deadline)
  // so Action Officers don't have to open every row to see what's due.
  setContent(`
    <h1 class="page-title">${title}</h1>
    <p class="page-sub">${sub}</p>
    ${filterHTML || ''}
    <div class="card">
      <div class="table-wrap">
        <table>
          <thead><tr>
            <th class="col-id">Issue ID</th><th>Source</th><th>Reported By</th><th>Role</th>
            <th>Category</th><th class="col-name">Mine</th><th>Location</th>
            <th class="col-sev">Severity</th><th class="col-status">Status</th>
            <th class="col-date">Reported On</th><th class="col-date">Deadline</th>
          </tr></thead>
          <tbody>
            ${issues.length ? issues.map(i => `
              <tr class="row-click" onclick="location.hash='#/issues/${i.id}'">
                <td><b>${i.code}</b></td>
                <td>${esc(i.source || 'Worker Report')}</td>
                <td>${esc(i.reporter_name || 'Unknown')}</td>
                <td>${esc(i.reporter_role ? ROLE_LABEL[i.reporter_role] || i.reporter_role : '—')}</td>
                <td>${esc(i.category)}</td><td>${esc(i.mine_name || '—')}</td><td>${esc(i.location_text || '—')}</td>
                <td><span class="badge ${sevClass(i.severity)}">${i.severity}</span></td>
                <td><span class="badge badge-${i.status}">${i.status.replace('_',' ')}</span>${escBadge(i.escalation_level)}</td>
                <td>${fmtDate(i.created_at)}</td>
                <td>${i.deadline ? fmtDateTime(i.deadline) : '—'}</td>
              </tr>`).join('') : `<tr><td colspan="11" class="empty">No issues yet — nothing has been submitted.</td></tr>`}
          </tbody>
        </table>
      </div>
    </div>
  `);
}

/* ===================== ISSUE DETAIL ===================== */
async function viewIssueDetail(id) {
  setCrumb('Issue Details');
  setContent(`<div class="empty">Loading...</div>`);
  let issue, tl;
  try {
    const results = await Promise.all([api(`/issues/${id}`), api(`/issues/${id}/timeline`)]);
    issue = results[0].issue; tl = results[1];
  } catch (e) {
    setContent(`<div class="empty">Couldn't load this issue — ${esc(e.message)}. <span class="link" onclick="viewIssueDetail(${JSON.stringify(id)})">Retry</span></div>`);
    return;
  }
  const STEPS = ['OPEN', 'ASSIGNED', 'IN_PROGRESS', 'COMPLETED', 'VERIFICATION', 'CLOSED'];
  const curIdx = STEPS.indexOf(issue.status);

  setContent(`
    <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:6px;">
      <h1 class="page-title" style="margin-bottom:0;">${issue.code} — ${esc(issue.category)}</h1>
      <span class="badge ${sevClass(issue.severity)}">${(issue.severity || '').toUpperCase()} PRIORITY</span>
    </div>
    <p class="page-sub">${esc(issue.mine_name)} · ${esc(issue.location_text || 'Location not specified')}</p>

    <div class="grid grid-3">
      <div class="card card-pad">
        <h3 style="margin-top:0;font-size:14px;">Issue Details</h3>
        <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">SOURCE</p><p style="margin:0 0 10px;">${esc(issue.source || 'Worker Report')}${issue.inspection_code ? ` <span class="link" onclick="location.hash='#/inspections/${issue.inspection_id}'">(${esc(issue.inspection_code)})</span>` : ''}</p>
        <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">CATEGORY</p><p style="margin:0 0 10px;">${esc(issue.category)}</p>
        <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">SEVERITY</p><p style="margin:0 0 10px;">${issue.severity}</p>
        <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">LOCATION</p><p style="margin:0 0 10px;">${esc(issue.location_text || '—')}</p>
        <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">REPORTED</p><p style="margin:0 0 10px;">${fmtDateTime(issue.created_at)}</p>
        <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">REPORTED BY</p><p style="margin:0 0 10px;">${esc(issue.reporter_name)}${issue.reporter_role ? ` <span class="text-muted">(${esc(ROLE_LABEL[issue.reporter_role] || issue.reporter_role)})</span>` : ''}</p>
        ${issue.latitude ? `<p class="text-muted" style="margin:10px 0 2px;font-size:11.5px;">GPS</p><p style="margin:0;">${issue.latitude.toFixed(5)}, ${issue.longitude.toFixed(5)}</p>` : ''}
      </div>

      <div class="card card-pad">
        <h3 style="margin-top:0;font-size:14px;">Description & Evidence</h3>
        <p style="font-size:13.5px;">${esc(issue.description)}</p>
        ${issue.photo_path ? renderEvidence(issue.photo_path) : `<p class="text-muted">No evidence attached.</p>`}
        ${issue.action ? `
          <div style="margin-top:14px;border-top:1px solid var(--border);padding-top:12px;">
            <p class="text-muted" style="margin:0 0 6px;font-size:11.5px;">CORRECTIVE ACTION EVIDENCE</p>
            ${issue.action.evidence_path ? renderEvidence(issue.action.evidence_path) : `<p class="text-muted">No corrective action evidence uploaded yet.</p>`}
          </div>
        ` : ''}
      </div>

      <div class="card card-pad" id="actionPanel">
        <h3 style="margin-top:0;font-size:14px;">Action</h3>
        <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">CURRENT STATUS</p>
        <p style="margin:0 0 12px;"><span class="badge badge-${issue.status}">${issue.status.replace('_',' ')}</span></p>
        <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">RESPONSIBLE</p>
        <p style="margin:0 0 10px;">${esc(issue.assignee_name || 'Not Assigned')}</p>
        <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">DEADLINE</p>
        <p style="margin:0 0 14px;">${issue.deadline ? fmtDate(issue.deadline) : '—'}</p>
        <div id="actionButtons"></div>
      </div>
    </div>

    <div class="card mb-16" style="margin-top:16px;max-width:420px;">
      <div class="card-head"><h3>Governance Timeline</h3></div>
      <div class="card-pad">
        <div class="stepper">
          ${STEPS.map((s, i) => `
            <div class="step ${i < curIdx ? 'done' : i === curIdx ? 'current' : ''}">
              <div class="node-wrap"><div class="node"></div>${i < STEPS.length - 1 ? '<div class="stem"></div>' : ''}</div>
              <div class="label">${s.replace('_', ' ')}</div>
            </div>`).join('')}
        </div>
      </div>
    </div>
  `);

  const panel = document.getElementById('actionButtons');
  if (ME.role === 'manager' && issue.status === 'OPEN') {
    panel.innerHTML = `<button class="btn btn-primary btn-block" id="assignBtn">Assign Action</button>`;
    document.getElementById('assignBtn').onclick = () => showAssignForm(issue.id);
  } else if (ME.role === 'manager' && issue.status === 'VERIFICATION') {
    panel.innerHTML = `
      <button class="btn btn-primary btn-block mb-16" id="verifyBtn">Verify &amp; Close</button>
      <button class="btn btn-outline btn-block" id="rejectBtn">Send Back for Rework</button>`;
    document.getElementById('verifyBtn').onclick = async () => {
      try { await apiJSON(`/issues/${issue.id}/verify`, 'POST', {}); toast('Issue verified and closed.'); viewIssueDetail(issue.id); }
      catch (e) { toast(e.message, true); }
    };
    document.getElementById('rejectBtn').onclick = async () => {
      const comment = prompt('What needs to be reworked?');
      if (!comment) return;
      try { await apiJSON(`/issues/${issue.id}/reject`, 'POST', { comment }); toast('Sent back for rework.'); viewIssueDetail(issue.id); }
      catch (e) { toast(e.message, true); }
    };
  } else if (issue.action && (ME.role === 'action_officer')) {
    panel.innerHTML = `<button class="btn btn-outline btn-block" onclick="location.hash='#/tasks/${issue.action.id}'">View Task →</button>`;
  } else {
    panel.innerHTML = `<p class="text-muted" style="font-size:12.5px;">No action available for your role at this stage.</p>`;
  }
}
function evidenceUrl(path) {
  // Shared by every evidence-bearing module (issue/inspection/action/
  // compliance/environmental/grievance/contractor-document) so a stored
  // value is always resolved the same way, wherever it's rendered. Stored
  // values have been observed as a bare filename, a "uploads/…"-prefixed
  // value, or a full OS path (including Windows backslashes) — normalize
  // to just the filename so the URL we build always points at exactly one
  // file under /uploads/, never a duplicated prefix or a raw filesystem
  // path the browser can't request.
  if (!path) return null;
  const clean = String(path).replace(/\\/g, '/').split('/').filter(Boolean).pop();
  if (!clean) return null;
  return `/uploads/${encodeURIComponent(clean)}`;
}
function renderEvidence(path) {
  if (!path) return '';
  const url = evidenceUrl(path);
  if (!url) return `<p class="text-muted">Evidence unavailable</p>`;
  const clean = decodeURIComponent(url.slice('/uploads/'.length));
  if (/\.(mp4|mov|webm)$/i.test(clean)) {
    return `<video src="${url}" controls style="width:100%;border-radius:6px;margin-top:8px;" onerror="evidenceLoadError(this)"></video>`;
  }
  return `<img src="${url}" style="width:100%;border-radius:6px;margin-top:8px;object-fit:cover;" onerror="evidenceLoadError(this)">`;
}
// Shared onerror handler for evidence <img>/<video> tags — if the file is
// missing (404) or otherwise fails to load, swap the broken media element
// for a clean text message instead of leaving a broken-image icon.
function evidenceLoadError(el) {
  const msg = document.createElement('p');
  msg.className = 'text-muted';
  msg.style.marginTop = '8px';
  msg.textContent = 'Evidence unavailable';
  el.replaceWith(msg);
}

async function showAssignForm(issueId) {
  const d = await api('/issues/officers/available').catch(() => ({ officers: [] }));
  const officers = d.officers;
  const panel = document.getElementById('actionPanel');
  panel.insertAdjacentHTML('beforeend', `
    <div id="assignForm" style="margin-top:14px;border-top:1px solid var(--border);padding-top:14px;">
      <div class="field">
        <label>Responsible Officer</label>
        ${officers.length ? `
          <select id="officerSelect">${officers.map(o => `<option value="${o.id}">${esc(o.name)} (${o.employee_id})</option>`).join('')}</select>
        ` : `<p class="text-muted" style="font-size:12.5px;">No active action officers found for this mine. Add one under Users.</p>`}
      </div>
      <div class="field"><label>Deadline</label><input type="date" id="deadlineInput"></div>
      <button class="btn btn-primary btn-block" id="confirmAssign" ${officers.length ? '' : 'disabled'}>Confirm Assignment</button>
    </div>
  `);
  document.getElementById('confirmAssign').onclick = async () => {
    const officerId = document.getElementById('officerSelect').value;
    const deadline = document.getElementById('deadlineInput').value;
    if (!officerId) return toast('Select a valid responsible officer', true);
    try {
      await apiJSON(`/issues/${issueId}/assign`, 'POST', { assigned_to: officerId, deadline: deadline ? new Date(deadline).toISOString() : null });
      toast('Action assigned.');
      viewIssueDetail(issueId);
    } catch (e) { toast(e.message, true); }
  };
}

/* ===================== INSPECTIONS ===================== */
async function viewInspections() {
  setCrumb('Inspections');
  const d = await api('/inspections');
  setContent(`
    <h1 class="page-title">Inspections</h1>
    <p class="page-sub">Field inspection records.</p>
    <div class="card">
      <div class="table-wrap">
        <table>
          <thead><tr><th class="col-id">Inspection ID</th><th class="col-name">Inspector</th><th>Location</th><th class="col-status">Status</th><th class="col-date">Date</th></tr></thead>
          <tbody>
            ${d.inspections.length ? d.inspections.map(i => `
              <tr class="row-click" onclick="location.hash='#/inspections/${i.id}'"><td><b>${i.code}</b></td><td>${esc(i.inspector_name)}</td><td>${esc(i.location_text || '—')}</td>
              <td><span class="badge ${i.status === 'Verified' ? 'badge-low' : 'badge-medium'}">${i.status}</span></td>
              <td>${fmtDate(i.inspection_date)}</td></tr>`).join('') : `<tr><td colspan="5" class="empty">No inspections recorded yet.</td></tr>`}
          </tbody>
        </table>
      </div>
    </div>
  `);
}
async function viewInspectionDetail(id) {
  setCrumb('Inspection Details');
  setContent(`<div class="empty">Loading...</div>`);
  let i;
  try { ({ inspection: i } = await api(`/inspections/${id}`)); }
  catch (e) { setContent(`<div class="empty">Couldn't load this inspection — ${esc(e.message)}.</div>`); return; }

  const ca = i.corrective_action;
  setContent(`
    <h1 class="page-title">${esc(i.code)}</h1>
    <p class="page-sub">${esc(i.mine_name || '')} &middot; inspected by ${esc(i.inspector_name || '—')} &middot; ${fmtDate(i.inspection_date)}</p>
    <div class="grid grid-2">
      <div class="card card-pad">
        <h3 style="margin-top:0;font-size:14px;">Findings & Evidence</h3>
        <p style="white-space:pre-wrap;">${esc(i.findings)}</p>
        ${i.photo_path ? renderEvidence(i.photo_path) : `<p class="text-muted">No evidence attached.</p>`}
        <div id="inspActionBox" style="margin-top:20px;"></div>
      </div>
      <div class="card card-pad">
        <h3 style="margin-top:0;font-size:14px;">Inspection Details</h3>
        <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">INSPECTION ID</p><p style="margin:0 0 10px;">${esc(i.code)}</p>
        <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">INSPECTOR</p><p style="margin:0 0 10px;">${esc(i.inspector_name || '—')}${i.inspector_employee_id ? ` (${esc(i.inspector_employee_id)})` : ''}${i.inspector_role ? ` &middot; ${esc(i.inspector_role)}` : ''}</p>
        <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">MINE</p><p style="margin:0 0 10px;">${esc(i.mine_name || '—')}</p>
        <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">LOCATION / SECTION</p><p style="margin:0 0 10px;">${esc(i.location_path || i.location_text || 'Not specified')}</p>
        ${i.latitude ? `<p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">GPS</p><p style="margin:0 0 10px;">${i.latitude.toFixed(5)}, ${i.longitude.toFixed(5)}</p>` : ''}
        <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">DATE / TIME</p><p style="margin:0 0 10px;">${fmtDateTime(i.inspection_date)}</p>
        <div style="display:flex;justify-content:space-between;font-size:13.5px;margin-top:6px;">
          <span class="text-muted">Status</span>
          <span class="badge ${i.status === 'Verified' ? 'badge-low' : 'badge-medium'}">${esc(i.status)}</span>
        </div>
        ${ca ? `
          <div style="margin-top:16px;border-top:1px solid var(--border);padding-top:14px;">
            <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">CORRECTIVE ACTION</p>
            <p style="margin:0 0 6px;">${esc(i.issue_code)} &middot; <span class="badge badge-medium">${esc(i.issue_status || '—')}</span></p>
            <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">ASSIGNED ACTION OFFICER</p>
            <p style="margin:0 0 10px;">${esc(ca.assigned_officer_name || 'Not assigned')}</p>
            ${ca.deadline ? `<p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">DEADLINE</p><p style="margin:0 0 10px;">${fmtDate(ca.deadline)}</p>` : ''}
            <span class="link" onclick="location.hash='#/issues/${i.issue_id}'">View Corrective Action →</span>
          </div>
        ` : ''}
      </div>
    </div>
  `);

  const box = document.getElementById('inspActionBox');
  if ((ME.role === 'manager' || ME.role === 'admin') && i.status !== 'Verified') {
    if (i.issue_id) {
      box.innerHTML = `<p class="text-muted" style="font-size:12.5px;">This inspection requires corrective action. Review and verify it from the linked corrective action once evidence has been submitted.</p>`;
    } else {
      box.innerHTML = `
        <button class="btn btn-outline btn-block mb-16" id="assignInspBtn">Assign Action Officer</button>
        <button class="btn btn-primary btn-block" id="verifyInspBtn">Verify Inspection</button>`;
      document.getElementById('assignInspBtn').onclick = () => showInspectionAssignForm(i.id);
      document.getElementById('verifyInspBtn').onclick = async () => {
        try { await apiJSON(`/inspections/${i.id}/verify`, 'POST', {}); toast('Inspection verified'); viewInspectionDetail(i.id); }
        catch (e) { toast(e.message, true); }
      };
    }
  }
}

async function showInspectionAssignForm(inspectionId) {
  const d = await api('/issues/officers/available').catch(() => ({ officers: [] }));
  const officers = d.officers;
  const box = document.getElementById('inspActionBox');
  box.insertAdjacentHTML('beforeend', `
    <div id="inspAssignForm" style="margin-top:14px;border-top:1px solid var(--border);padding-top:14px;">
      <div class="field">
        <label>Action Officer</label>
        ${officers.length ? `
          <select id="inspOfficerSelect">${officers.map(o => `<option value="${o.id}">${esc(o.name)} (${o.employee_id})</option>`).join('')}</select>
        ` : `<p class="text-muted" style="font-size:12.5px;">No active action officers found for this mine. Add one under Users.</p>`}
      </div>
      <div class="field"><label>Deadline</label><input type="date" id="inspDeadlineInput"></div>
      <div class="field"><label>Corrective action instruction (optional)</label><textarea id="inspInstructionInput" rows="3" placeholder="Defaults to the inspection findings if left blank"></textarea></div>
      <button class="btn btn-primary btn-block" id="inspConfirmAssign" ${officers.length ? '' : 'disabled'}>Confirm Assignment</button>
    </div>
  `);
  document.getElementById('inspConfirmAssign').onclick = async () => {
    const officerId = document.getElementById('inspOfficerSelect').value;
    const deadline = document.getElementById('inspDeadlineInput').value;
    const instruction = document.getElementById('inspInstructionInput').value.trim();
    if (!officerId) return toast('Select a valid Action Officer', true);
    try {
      await apiJSON(`/inspections/${inspectionId}/assign`, 'POST', {
        assigned_to: officerId,
        deadline: deadline ? new Date(deadline).toISOString() : null,
        instruction: instruction || undefined,
      });
      toast('Action Officer assigned.');
      viewInspectionDetail(inspectionId);
    } catch (e) { toast(e.message, true); }
  };
}
function viewNewInspection() {
  setCrumb('New Inspection');
  setContent(`
    <h1 class="page-title">New Inspection</h1>
    <p class="page-sub">Record findings from a field inspection.</p>
    <div class="card card-pad" style="max-width:600px;">
      <form id="inspForm">
        <div class="field"><label>Location / Section</label><input type="text" id="locationText" placeholder="e.g. Mine A – Section 7" required></div>
        <div class="field" id="locSelectWrap"></div>
        <div class="field"><label>Findings</label><textarea id="findings" rows="5" placeholder="Describe what was observed during inspection" required></textarea></div>
        <div class="field">
          <label>Add photo evidence</label>
          <div class="upload-box" id="uploadBox"><i data-lucide="camera" width="13" height="13" style="vertical-align:-2px;"></i> Tap to capture or upload</div>
          <input type="file" id="fileInput" accept="image/*" capture="environment" class="hidden">
        </div>
        <div class="field"><label>Location capture</label><div class="gps-box" id="gpsBox"><i data-lucide="map-pin" width="13" height="13" style="vertical-align:-2px;"></i> Capturing device location...</div></div>
        <button type="submit" class="btn btn-primary btn-block" id="submitBtn">Submit Inspection</button>
      </form>
    </div>
  `);
  const uploadBox = document.getElementById('uploadBox'), fileInput = document.getElementById('fileInput');
  uploadBox.onclick = () => fileInput.click();
  fileInput.onchange = () => { if (fileInput.files[0]) { uploadBox.innerHTML = '<i data-lucide="check" width="13" height="13" style="vertical-align:-2px;"></i> ' + esc(fileInput.files[0].name); uploadBox.classList.add('has-file'); } };
  populateLocationSelect('locSelectWrap');
  let coords = null;
  setupFormLocationCapture('gpsBox', 'locationText', (c) => { coords = c; });

  document.getElementById('inspForm').onsubmit = async (e) => {
    e.preventDefault();
    if (!requireValidLocation(coords)) return;
    const btn = document.getElementById('submitBtn'); btn.disabled = true; btn.textContent = 'Submitting...';
    const fd = new FormData();
    fd.append('location_text', document.getElementById('locationText').value);
    const locSel = document.getElementById('locationIdSelect');
    if (locSel && locSel.value) fd.append('location_id', locSel.value);
    fd.append('findings', document.getElementById('findings').value);
    fd.append('captured_at', new Date().toISOString());
    fd.append('latitude', coords.lat); fd.append('longitude', coords.lng);
    if (fileInput.files[0]) fd.append('evidence', fileInput.files[0]);
    try {
      const res = await fetch('/api/inspections', { method: 'POST', body: fd, credentials: 'same-origin' });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error);
      toast(`Inspection ${data.inspection.code} recorded.`);
      location.hash = '#/inspections';
    } catch (err) { toast(err.message, true); btn.disabled = false; btn.textContent = 'Submit Inspection'; }
  };
}

/* ===================== MY TASKS (action officer) ===================== */
async function viewMyTasks() {
  setCrumb('My Tasks');
  const d = await api('/actions/my');
  setContent(`
    <h1 class="page-title">My Tasks</h1>
    <p class="page-sub">Actions assigned to you.</p>
    <div class="card">
      <div class="table-wrap">
        <table>
          <thead><tr><th class="col-id">Issue</th><th>Description</th><th class="col-status">Status</th><th class="col-date">Deadline</th></tr></thead>
          <tbody>
            ${d.actions.length ? d.actions.map(a => `
              <tr class="row-click" onclick="location.hash='#/tasks/${a.id}'">
                <td><b>${a.issue_code}</b></td><td>${esc((a.description || '').slice(0, 60))}</td>
                <td><span class="badge badge-${a.status}">${a.status.replace('_',' ')}</span></td>
                <td>${a.deadline ? fmtDateTime(a.deadline) : '—'}</td>
              </tr>`).join('') : `<tr><td colspan="4" class="empty">No tasks assigned to you yet.</td></tr>`}
          </tbody>
        </table>
      </div>
    </div>
  `);
}
async function viewTaskDetail(id) {
  setCrumb('Task Details');
  const { action } = await api(`/actions/${id}`);
  setContent(`
    <h1 class="page-title">Assigned Task — ${action.issue_code}</h1>
    <p class="page-sub">${esc(action.description || '')}</p>
    <div class="card card-pad" style="max-width:560px;">
      <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">STATUS</p>
      <p style="margin:0 0 16px;"><span class="badge badge-${action.status}">${action.status.replace('_',' ')}</span></p>
      <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">DEADLINE</p>
      <p style="margin:0 0 16px;">${action.deadline ? fmtDateTime(action.deadline) : '—'}</p>
      ${action.progress_notes ? `<p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">PROGRESS NOTES</p><p style="white-space:pre-line;margin:0 0 16px;">${esc(action.progress_notes)}</p>` : ''}
      ${action.evidence_path ? `<p class="text-muted" style="margin:0 0 6px;font-size:11.5px;">EVIDENCE</p>${renderEvidence(action.evidence_path)}` : ''}
      <div id="taskActions" style="margin-top:18px;"></div>
    </div>
  `);
  const box = document.getElementById('taskActions');
  if (action.status === 'ASSIGNED') {
    box.innerHTML = `<button class="btn btn-primary btn-block" id="startBtn">Start Task</button>`;
    document.getElementById('startBtn').onclick = async () => { await apiJSON(`/actions/${id}/start`, 'POST', {}); viewTaskDetail(id); };
  } else if (action.status === 'IN_PROGRESS') {
    box.innerHTML = `
      <div class="field"><label>Update progress</label><textarea id="progressNotes" rows="3" placeholder="What have you done so far?"></textarea></div>
      <button class="btn btn-outline btn-block mb-16" id="progressBtn">Update Progress</button>
      <div class="field"><label>Upload completion evidence</label>
        <div class="upload-box" id="uploadBox"><i data-lucide="camera" width="13" height="13" style="vertical-align:-2px;"></i> Tap to capture photo/video</div>
        <input type="file" id="fileInput" accept="image/*,video/*" capture="environment" class="hidden">
      </div>
      <div class="field"><label>Location capture</label><div class="gps-box" id="gpsBox"><i data-lucide="map-pin" width="13" height="13" style="vertical-align:-2px;"></i> Location not captured yet</div></div>
      <button class="btn btn-primary btn-block" id="evidenceBtn">Upload Evidence</button>
    `;
    document.getElementById('progressBtn').onclick = async () => {
      const notes = document.getElementById('progressNotes').value.trim();
      if (!notes) return toast('Enter a progress note', true);
      try { await apiJSON(`/actions/${id}/progress`, 'POST', { notes }); toast('Progress updated.'); viewTaskDetail(id); } catch (e) { toast(e.message, true); }
    };
    const uploadBox = document.getElementById('uploadBox'), fileInput = document.getElementById('fileInput');
    uploadBox.onclick = () => fileInput.click();
    fileInput.onchange = () => { if (fileInput.files[0]) { uploadBox.innerHTML = '<i data-lucide="check" width="13" height="13" style="vertical-align:-2px;"></i> ' + esc(fileInput.files[0].name); uploadBox.classList.add('has-file'); } };
    let coords = null;
    // Location is only requested after the user taps "Get Current Location"
    // in the shared gps-box widget — never automatically on page load.
    setupFormLocationCapture('gpsBox', null, (c) => { coords = c; });
    document.getElementById('evidenceBtn').onclick = async () => {
      if (!fileInput.files[0]) return toast('Attach a photo or video first', true);
      const fd = new FormData();
      fd.append('evidence', fileInput.files[0]);
      fd.append('captured_at', new Date().toISOString());
      if (coords) { fd.append('latitude', coords.lat); fd.append('longitude', coords.lng); }
      try {
        const res = await fetch(`/api/actions/${id}/evidence`, { method: 'POST', body: fd, credentials: 'same-origin' });
        if (!res.ok) throw new Error((await res.json()).error);
        toast('Evidence uploaded.'); viewTaskDetail(id);
      } catch (e) { toast(e.message, true); }
    };
  } else if (action.status === 'COMPLETED') {
    box.innerHTML = `<button class="btn btn-primary btn-block" id="submitVerifyBtn">Submit for Verification</button>`;
    document.getElementById('submitVerifyBtn').onclick = async () => { await apiJSON(`/actions/${id}/submit`, 'POST', {}); toast('Submitted for manager verification.'); viewTaskDetail(id); };
  } else if (action.status === 'VERIFICATION') {
    box.innerHTML = `<p class="text-muted">Waiting for manager to verify and close this issue.</p>`;
  } else {
    box.innerHTML = `<p class="text-muted">This task is closed.</p>`;
  }
}

/* ===================== RISK MONITORING ===================== */
async function viewRisk() {
  setCrumb('Risk Monitoring');
  const d = await api('/risk');
  const byLevel = { CRITICAL: [], HIGH: [], MODERATE: [], LOW: [] };
  d.areas.forEach(a => byLevel[a.risk_level].push(a));
  setContent(`
    <h1 class="page-title">Risk Monitoring</h1>
    <p class="page-sub">Weighted risk engine — severity 40% · previous occurrences 25% · overdue status 20% · compliance impact 15%.</p>
    ${d.alerts.length ? d.alerts.map(a => `
      <div class="card mb-16" style="border-left:4px solid var(--critical);">
        <div class="card-pad" style="padding:14px 18px;"><b style="color:var(--critical);">Risk Trend Alert</b><p style="margin:4px 0 0;font-size:13.5px;">${esc(a.message)}</p></div>
      </div>`).join('') : ''}
    ${d.insufficient_data_note ? `
      <div class="card mb-16"><div class="card-pad" style="padding:14px 18px;color:var(--paper-dim);font-size:13px;"><i data-lucide="info" width="14" height="14" style="vertical-align:-2px;"></i> ${esc(d.insufficient_data_note)}</div></div>` : ''}
    ${d.recurring_patterns && d.recurring_patterns.length ? `
      <div class="card mb-16">
        <div class="card-head"><h3>Recurring Patterns &amp; Early Warnings</h3><span class="text-muted" style="font-size:11.5px;">Explainable, rule-based — computed from actual records</span></div>
        ${d.recurring_patterns.map(p => `
          <div class="attn-item medium" style="cursor:default;">
            <div class="attn-dot"></div>
            <div>
              <div class="t">${esc(p.mine || '')}</div>
              <div class="s">${esc(p.pattern)}</div>
              <div class="s" style="margin-top:4px;"><b>Recommended:</b> ${esc(p.recommended_action)}</div>
            </div>
          </div>`).join('')}
      </div>` : ''}
    <div class="grid grid-4 mb-16">
      <div class="card"><div class="stat"><div class="icon icon-crit"><i data-lucide="octagon-alert" width="20" height="20" style="vertical-align:-2px;"></i></div><div><div class="label">Critical</div><div class="num">${byLevel.CRITICAL.length}</div></div></div></div>
      <div class="card"><div class="stat"><div class="icon icon-crit"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg></div><div><div class="label">High</div><div class="num">${byLevel.HIGH.length}</div></div></div></div>
      <div class="card"><div class="stat"><div class="icon icon-warn"><i data-lucide="alert-circle" width="20" height="20" style="vertical-align:-2px;"></i></div><div><div class="label">Moderate</div><div class="num">${byLevel.MODERATE.length}</div></div></div></div>
      <div class="card"><div class="stat"><div class="icon icon-ok"><i data-lucide="check" width="20" height="20" style="vertical-align:-2px;"></i></div><div><div class="label">Low</div><div class="num">${byLevel.LOW.length}</div></div></div></div>
    </div>
    <div class="card">
      <div class="card-head"><h3>Priority Areas</h3><span class="text-muted" style="font-size:11.5px;">Automated Analysis</span></div>
      <div class="table-wrap">
        <table>
          <thead><tr><th class="col-name">Mine</th><th>Area</th><th>Category</th><th>Score</th><th class="col-sev">Risk</th><th>Reason</th></tr></thead>
          <tbody>
            ${d.areas.length ? d.areas.map(a => `
              <tr><td>${esc(a.mine)}</td><td>${esc(a.location)}</td><td>${esc(a.category)}</td>
              <td><b>${a.score}</b></td>
              <td><span class="badge badge-${a.risk_level}">${a.risk_level}</span></td>
              <td class="text-muted">${esc(a.reason)}</td></tr>`).join('') : `<tr><td colspan="6" class="empty">Not enough data yet to compute risk areas.</td></tr>`}
          </tbody>
        </table>
      </div>
    </div>
  `);
}

/* ===================== HEAD OFFICE: MINES OVERVIEW ===================== */
async function viewMines() {
  setCrumb('Mines');
  const d = await api('/mines');
  const totalOpen = d.mines.reduce((s, m) => s + m.open_issues, 0);
  const totalHigh = d.mines.reduce((s, m) => s + m.high_risk, 0);
  const totalOverdue = d.mines.reduce((s, m) => s + m.overdue, 0);
  setContent(`
    <h1 class="page-title">Enterprise Overview</h1>
    <p class="page-sub">Monitoring ${d.mines.length} mine(s) across the organisation.</p>
    <div class="grid grid-4 mb-16">
      <div class="card"><div class="stat"><div class="icon icon-blue"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M2 20h20M5 20V8l7-5 7 5v12"/></svg></div><div><div class="label">Mines</div><div class="num">${d.mines.length}</div></div></div></div>
      <div class="card"><div class="stat"><div class="icon icon-blue"><i data-lucide="clipboard-list" width="20" height="20" style="vertical-align:-2px;"></i></div><div><div class="label">Open Issues</div><div class="num">${totalOpen}</div></div></div></div>
      <div class="card"><div class="stat"><div class="icon icon-crit"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg></div><div><div class="label">High Risk</div><div class="num">${totalHigh}</div></div></div></div>
      <div class="card"><div class="stat"><div class="icon icon-warn"><i data-lucide="clock" width="20" height="20" style="vertical-align:-2px;"></i></div><div><div class="label">Overdue</div><div class="num">${totalOverdue}</div></div></div></div>
    </div>
    <div class="card">
      <div class="card-head"><h3>Mine Performance</h3></div>
      <div class="table-wrap">
        <table>
          <thead><tr><th class="col-name">Mine</th><th>Location</th><th>Open</th><th>High Risk</th><th>Overdue</th><th>Resolution Rate</th></tr></thead>
          <tbody>
            ${d.mines.map(m => `
              <tr><td><b>${esc(m.name)}</b></td><td class="text-muted">${esc(m.location || '—')}</td>
              <td>${m.open_issues}</td><td>${m.high_risk}</td><td>${m.overdue}</td>
              <td style="width:160px;">
                <div style="background:var(--border);border-radius:20px;height:8px;overflow:hidden;">
                  <div style="width:${m.performance_pct}%;background:var(--success);height:100%;"></div>
                </div>
                <span class="text-muted" style="font-size:11.5px;">${m.performance_pct}%</span>
              </td></tr>`).join('')}
          </tbody>
        </table>
      </div>
    </div>
  `);
}

/* ===================== ADMIN: EMPLOYEES ===================== */
async function viewEmployees() {
  setCrumb('Users');
  const d = await api('/admin/employees');
  setContent(`
    <div style="display:flex;justify-content:space-between;align-items:center;">
      <div><h1 class="page-title">Employee Registry</h1><p class="page-sub">Only accounts listed here can log in — there is no public sign-up.</p></div>
      <button class="btn btn-primary" id="newEmpBtn">+ Add Employee</button>
    </div>
    <div class="card">
      <div class="table-wrap">
        <table>
          <thead><tr><th class="col-id">Employee ID</th><th class="col-name">Name</th><th>Role</th><th class="col-name">Mine</th><th>Department</th><th>Email</th><th class="col-status">Status</th><th></th></tr></thead>
          <tbody>
            ${d.employees.map(u => `
              <tr><td><b>${esc(u.employee_id)}</b></td><td>${esc(u.name)}</td><td>${esc(ROLE_LABEL[u.role] || u.role)}</td>
              <td>${esc(u.mine_name || '—')}</td><td>${esc(u.department || '—')}</td><td>${esc(u.email || '—')}</td>
              <td><span class="badge ${u.status === 'Active' ? 'badge-low' : 'badge-high'}" style="cursor:pointer;" onclick="toggleEmployeeStatus(${u.id}, '${u.status}')">${u.status}</span></td>
              <td><span class="link" style="cursor:pointer;" onclick="showEditEmployeeForm(${u.id}, ${esc(JSON.stringify(u.email || ''))})">Edit</span></td></tr>`).join('')}
          </tbody>
        </table>
      </div>
    </div>
    <div id="empModalHolder"></div>
  `);
  document.getElementById('newEmpBtn').onclick = () => showNewEmployeeForm(d.roles, [...new Set(d.employees.map(e => e.mine_name).filter(Boolean))]);
}
async function toggleEmployeeStatus(id, current) {
  const newStatus = current === 'Active' ? 'Inactive' : 'Active';
  try { await apiJSON(`/admin/employees/${id}`, 'PATCH', { status: newStatus }); toast(`Status set to ${newStatus}.`); viewEmployees(); }
  catch (e) { toast(e.message, true); }
}
async function showNewEmployeeForm(roles) {
  const mines = await api('/admin/mines');
  let contractors = [];
  try { contractors = (await api('/contractors')).contractors; } catch (e) {}
  const holder = document.getElementById('empModalHolder');
  holder.innerHTML = `
    <div class="card card-pad mb-16" style="max-width:480px;margin-top:16px;">
      <h3 style="margin-top:0;">Add Employee</h3>
      <div class="form-row"><div class="field"><label>Employee ID</label><input id="neId"></div><div class="field"><label>Name</label><input id="neName"></div></div>
      <div class="form-row">
        <div class="field"><label>Role</label><select id="neRole">${roles.map(r => `<option value="${r}">${ROLE_LABEL[r] || r}</option>`).join('')}</select></div>
        <div class="field"><label>Mine</label><select id="neMine"><option value="">—</option>${mines.mines.map(m => `<option value="${m.id}">${esc(m.name)}</option>`).join('')}</select></div>
      </div>
      <div class="form-row">
        <div class="field"><label>Department</label><input id="neDept"></div>
        <div class="field"><label>Contractor (if contractor-employed)</label><select id="neContractor"><option value="">— Direct employee —</option>${contractors.map(c => `<option value="${c.id}">${esc(c.company_name)} (${esc(c.contract_code)})</option>`).join('')}</select></div>
      </div>
      <div class="field"><label>Temporary Password</label><input id="nePass" type="text"></div>
      <button class="btn btn-primary btn-block" id="createEmpBtn">Create Account</button>
    </div>`;
  document.getElementById('createEmpBtn').onclick = async () => {
    try {
      await apiJSON('/admin/employees', 'POST', {
        employee_id: document.getElementById('neId').value.trim(),
        name: document.getElementById('neName').value.trim(),
        role: document.getElementById('neRole').value,
        mine_id: document.getElementById('neMine').value || null,
        contractor_id: document.getElementById('neContractor').value || null,
        department: document.getElementById('neDept').value,
        password: document.getElementById('nePass').value,
      });
      toast('Employee added.'); viewEmployees();
    } catch (e) { toast(e.message, true); }
  };
}
function showEditEmployeeForm(id, currentEmail) {
  const holder = document.getElementById('empModalHolder');
  holder.innerHTML = `
    <div class="card card-pad mb-16" style="max-width:480px;margin-top:16px;">
      <h3 style="margin-top:0;">Edit Login &amp; Email</h3>
      <div class="field"><label>Email</label><input id="eeEmail" type="email" value="${esc(currentEmail)}" placeholder="name@company.com"></div>
      <div class="field"><label>Set Password</label><input id="eePass" type="text" placeholder="Leave blank to keep current password"></div>
      <p class="text-muted" style="font-size:11.5px;margin:4px 0 12px;">Required the first time a real email is linked for this employee — it becomes both their MineGuard and Supabase password. Leave blank otherwise to leave the password unchanged.</p>
      <div style="display:flex;gap:8px;">
        <button class="btn btn-primary" id="saveEmpBtn">Save</button>
        <button class="btn" id="cancelEmpBtn" type="button">Cancel</button>
      </div>
    </div>`;
  document.getElementById('cancelEmpBtn').onclick = () => { holder.innerHTML = ''; };
  document.getElementById('saveEmpBtn').onclick = async () => {
    const body = { email: document.getElementById('eeEmail').value.trim() };
    const pass = document.getElementById('eePass').value;
    if (pass) body.password = pass;
    try {
      const res = await apiJSON(`/admin/employees/${id}`, 'PATCH', body);
      toast(res.warning || 'Employee updated.', !!res.warning); viewEmployees();
    } catch (e) { toast(e.message, true); }
  };
}

/* ===================== ADMIN: MINES ===================== */
async function viewMinesAdmin() {
  setCrumb('Mines');
  const d = await api('/admin/mines');
  const shiftsData = await api('/attendance/shifts').catch(() => ({ shifts: [] }));
  setContent(`
    <div style="display:flex;justify-content:space-between;align-items:center;">
      <div><h1 class="page-title">Mines</h1><p class="page-sub">Organisational structure, attendance geofencing and shifts.</p></div>
      <button class="btn btn-primary" id="newMineBtn">+ Add Mine</button>
    </div>
    <div class="card mb-16"><div class="table-wrap"><table><thead><tr><th class="col-name">Name</th><th>Location</th><th>Geofence</th><th></th></tr></thead>
      <tbody>${d.mines.map(m => `<tr>
        <td><b>${esc(m.name)}</b></td><td>${esc(m.location || '—')}</td>
        <td>${m.latitude != null && m.geofence_radius_m ? `${m.latitude.toFixed(4)}, ${m.longitude.toFixed(4)} &middot; ${m.geofence_radius_m}m` : '<span class="text-muted">Not configured</span>'}</td>
        <td><span class="link" onclick="showGeofenceForm(${m.id}, ${m.latitude ?? 'null'}, ${m.longitude ?? 'null'}, ${m.geofence_radius_m ?? 'null'})">Configure</span></td>
      </tr>`).join('')}</tbody>
    </table></div></div>
    <div id="mineModalHolder"></div>

    <div class="card">
      <div class="card-head"><h3>Shifts</h3><span class="text-muted" style="font-size:11.5px;">Used for automatic Absent marking — a mine with no shift configured is never auto-marked</span></div>
      <div class="table-wrap"><table><thead><tr><th class="col-name">Mine</th><th>Shift</th><th>Start</th><th>End</th><th>Grace</th></tr></thead>
        <tbody>${shiftsData.shifts.length ? shiftsData.shifts.map(s => `<tr><td>${esc(s.mine_name || '—')}</td><td>${esc(s.name)}</td><td>${esc(s.start_time)}</td><td>${esc(s.end_time)}</td><td>${s.grace_minutes} min</td></tr>`).join('') : `<tr><td colspan="5" class="empty">No shifts configured yet.</td></tr>`}</tbody>
      </table></div>
      <div class="card-pad" style="border-top:1px solid var(--line);">
        <div class="form-row">
          <div class="field"><label>Mine</label><select id="shMine">${d.mines.map(m => `<option value="${m.id}">${esc(m.name)}</option>`).join('')}</select></div>
          <div class="field"><label>Shift Name</label><input id="shName" value="General Shift"></div>
        </div>
        <div class="form-row">
          <div class="field"><label>Start (IST)</label><input type="time" id="shStart" value="08:00"></div>
          <div class="field"><label>End (IST)</label><input type="time" id="shEnd" value="17:00"></div>
          <div class="field"><label>Grace (minutes)</label><input type="number" id="shGrace" value="15"></div>
        </div>
        <button class="btn btn-primary" id="addShiftBtn">Add Shift</button>
      </div>
    </div>
  `);
  document.getElementById('newMineBtn').onclick = () => {
    document.getElementById('mineModalHolder').innerHTML = `
      <div class="card card-pad mb-16" style="max-width:420px;margin-top:16px;">
        <h3 style="margin-top:0;">Add Mine</h3>
        <div class="field"><label>Name</label><input id="mnName"></div>
        <div class="field"><label>Location</label><input id="mnLoc"></div>
        <button class="btn btn-primary btn-block" id="createMineBtn">Add Mine</button>
      </div>`;
    document.getElementById('createMineBtn').onclick = async () => {
      try { await apiJSON('/admin/mines', 'POST', { name: document.getElementById('mnName').value, location: document.getElementById('mnLoc').value }); invalidateMinesCache(); toast('Mine added.'); viewMinesAdmin(); }
      catch (e) { toast(e.message, true); }
    };
  };
  document.getElementById('addShiftBtn').onclick = async () => {
    try {
      await apiJSON('/attendance/shifts', 'POST', {
        mine_id: document.getElementById('shMine').value,
        name: document.getElementById('shName').value,
        start_time: document.getElementById('shStart').value,
        end_time: document.getElementById('shEnd').value,
        grace_minutes: document.getElementById('shGrace').value,
      });
      toast('Shift added.'); viewMinesAdmin();
    } catch (e) { toast(e.message, true); }
  };
}

function showGeofenceForm(mineId, lat, lng, radius) {
  document.getElementById('mineModalHolder').innerHTML = `
    <div class="card card-pad mb-16" style="max-width:460px;margin-top:16px;">
      <h3 style="margin-top:0;">Configure Attendance Geofence</h3>
      <p class="text-muted" style="font-size:12.5px;">Enter this mine's real coordinates — never invented. Leave blank to disable geofence enforcement.</p>
      <div class="form-row">
        <div class="field"><label>Latitude</label><input id="gfLat" value="${lat ?? ''}" placeholder="e.g. 23.7644"></div>
        <div class="field"><label>Longitude</label><input id="gfLng" value="${lng ?? ''}" placeholder="e.g. 86.4131"></div>
      </div>
      <div class="field"><label>Radius (metres)</label><input id="gfRadius" value="${radius ?? ''}" placeholder="e.g. 250"></div>
      <button class="btn btn-primary btn-block" id="saveGeofenceBtn">Save</button>
    </div>`;
  document.getElementById('saveGeofenceBtn').onclick = async () => {
    try {
      await apiJSON(`/admin/mines/${mineId}`, 'PATCH', {
        latitude: document.getElementById('gfLat').value || null,
        longitude: document.getElementById('gfLng').value || null,
        geofence_radius_m: document.getElementById('gfRadius').value || null,
      });
      invalidateMinesCache();
      toast('Geofence updated.'); viewMinesAdmin();
    } catch (e) { toast(e.message, true); }
  };
}

/* ===================== ADMIN: LOCATIONS (spatial hierarchy) ===================== */
async function viewLocationsAdmin() {
  setCrumb('Locations');
  const mines = await api('/admin/mines');
  const mineId = mines.mines[0]?.id;
  const [zones, locations] = await Promise.all([
    api(`/gis/zones?mine_id=${mineId}`), api(`/gis/locations?mine_id=${mineId}`),
  ]);
  setContent(`
    <h1 class="page-title">Locations</h1>
    <p class="page-sub">The spatial hierarchy behind Mine Map and structured issue/inspection reporting.</p>
    <div class="grid grid-2">
      <div>
        <div class="card mb-16">
          <div class="card-head"><h3>Zones — ${esc(mines.mines.find(m=>m.id===mineId)?.name||'')}</h3></div>
          <table><thead><tr><th>Name</th><th>Type</th></tr></thead>
          <tbody>${zones.zones.length ? zones.zones.map(z=>`<tr><td>${esc(z.name)}</td><td>${esc(z.zone_type||'—')}</td></tr>`).join('') : `<tr><td colspan="2" class="empty">No zones yet.</td></tr>`}</tbody></table>
        </div>
        <div class="card card-pad">
          <h3 style="margin-top:0;">Add Zone</h3>
          <div class="field"><label>Name</label><input id="znName" placeholder="e.g. North Zone"></div>
          <div class="field"><label>Type</label><input id="znType" placeholder="surface / underground / processing"></div>
          <button class="btn btn-primary btn-block" id="addZoneBtn">Add Zone</button>
        </div>
      </div>
      <div>
        <div class="card mb-16">
          <div class="card-head"><h3>Locations</h3></div>
          <table><thead><tr><th>Path</th><th>Type</th></tr></thead>
          <tbody>${locations.locations.length ? locations.locations.map(l=>`<tr><td>${esc(l.path)}</td><td>${esc(l.location_type||'—')}</td></tr>`).join('') : `<tr><td colspan="2" class="empty">No locations yet.</td></tr>`}</tbody></table>
        </div>
        <div class="card card-pad">
          <h3 style="margin-top:0;">Add Location</h3>
          <div class="field"><label>Name</label><input id="lcName" placeholder="e.g. Section 3"></div>
          <div class="form-row">
            <div class="field"><label>Type</label><input id="lcType" placeholder="section / facility / equipment"></div>
            <div class="field"><label>Zone</label><select id="lcZone"><option value="">—</option>${zones.zones.map(z=>`<option value="${z.id}">${esc(z.name)}</option>`).join('')}</select></div>
          </div>
          <div class="form-row">
            <div class="field"><label>Map X (0-100)</label><input type="number" id="lcX" placeholder="e.g. 30"></div>
            <div class="field"><label>Map Y (0-100)</label><input type="number" id="lcY" placeholder="e.g. 40"></div>
          </div>
          <button class="btn btn-primary btn-block" id="addLocBtn">Add Location</button>
        </div>
      </div>
    </div>
  `);
  document.getElementById('addZoneBtn').onclick = async () => {
    try { await apiJSON('/gis/zones', 'POST', { mine_id: mineId, name: document.getElementById('znName').value, zone_type: document.getElementById('znType').value }); toast('Zone added.'); viewLocationsAdmin(); }
    catch (e) { toast(e.message, true); }
  };
  document.getElementById('addLocBtn').onclick = async () => {
    try {
      await apiJSON('/gis/locations', 'POST', {
        mine_id: mineId, name: document.getElementById('lcName').value, location_type: document.getElementById('lcType').value,
        zone_id: document.getElementById('lcZone').value || null,
        map_x: parseFloat(document.getElementById('lcX').value) || null, map_y: parseFloat(document.getElementById('lcY').value) || null,
      });
      toast('Location added.'); viewLocationsAdmin();
    } catch (e) { toast(e.message, true); }
  };
}

/* ===================== ADMIN / REGULATORY: AUDIT HISTORY ===================== */
async function viewAudit() {
  const isRegulatory = ME.role === 'regulatory';
  setCrumb(isRegulatory ? 'Audit History' : 'Audit Logs');
  const d = await api('/admin/audit-logs');
  setContent(`
    <h1 class="page-title">${isRegulatory ? 'Audit History' : 'Audit Logs'}</h1>
    <p class="page-sub">${isRegulatory ? 'Read-only governance record of system activity across all mines.' : 'Full system activity trail.'}</p>
    <div class="card"><div class="table-wrap"><table><thead><tr>
      <th class="col-date">Time</th><th class="col-name">Actor</th><th>Role</th><th>Employee ID</th><th>Action</th><th>Entity</th><th>Mine</th>
    </tr></thead>
      <tbody>${d.logs.length ? d.logs.map(l => `<tr>
        <td>${fmtDateTime(l.timestamp)}</td>
        <td>${esc(l.user_name)}</td>
        <td>${esc(ROLE_LABEL[l.user_role] || l.user_role || '—')}</td>
        <td>${esc(l.employee_id || '—')}</td>
        <td>${esc(l.action)}</td>
        <td>${l.entity_type ? `${esc(l.entity_type)}${l.entity_id != null ? ' #' + esc(l.entity_id) : ''}` : '—'}</td>
        <td>${esc(l.mine_name || '—')}</td>
      </tr>`).join('') : `<tr><td colspan="7" class="empty">No activity yet.</td></tr>`}</tbody>
    </table></div></div>
  `);
}

/* ===================== COMPLIANCE ===================== */
async function viewCompliance(mineId) {
  setCrumb('Compliance');
  const qs = mineId ? `?mine_id=${encodeURIComponent(mineId)}` : '';
  const [{ mines }, d] = await Promise.all([getMinesCached(), api('/compliance' + qs)]);
  const filterHTML = mineFilterHTML(mines, mineId, 'viewCompliance');
  const statusBadge = { Compliant: 'badge-low', 'Due Soon': 'badge-medium', Overdue: 'badge-high', Pending: 'badge-medium', 'Under Review': 'badge-ASSIGNED' };
  setContent(`
    <div style="display:flex;justify-content:space-between;align-items:center;">
      <div><h1 class="page-title">Compliance Register</h1><p class="page-sub">Statutory requirements, deadlines and evidence.</p></div>
      ${ME.role === 'manager' ? `<button class="btn btn-primary" id="newReqBtn">+ Add Requirement</button>` : ''}
    </div>
    ${filterHTML}
    <div class="card">
      <div class="table-wrap">
        <table>
          <thead><tr><th>Requirement</th><th>Category</th><th class="col-date">Due Date</th><th class="col-status">Status</th><th>Certificate</th><th></th></tr></thead>
          <tbody>
            ${d.requirements.length ? d.requirements.map(r => `
              <tr>
                <td><b>${esc(r.title)}</b>${r.mine_name ? `<div class="text-muted" style="font-size:11.5px;">${esc(r.mine_name)}</div>` : ''}</td>
                <td>${esc(r.category || '—')}</td>
                <td>${fmtDate(r.due_date)}</td>
                <td><span class="badge ${statusBadge[r.status] || 'badge-medium'}">${r.status}</span></td>
                <td>${r.certificate_no ? esc(r.certificate_no) : (r.evidence_path ? 'Uploaded' : '—')}${r.manual_verification_required ? ' <span class="badge badge-medium" title="OCR confidence was low"><i data-lucide="alert-triangle" width="12" height="12" style="vertical-align:-2px;"></i> Verify</span>' : ''}</td>
                <td>${ME.role === 'manager' ? `<button class="btn btn-outline btn-sm" onclick="showUploadCert(${r.id})">Upload Document</button>` : ''}</td>
              </tr>`).join('') : `<tr><td colspan="6" class="empty">No compliance requirements recorded yet.</td></tr>`}
          </tbody>
        </table>
      </div>
    </div>
    <div id="complianceModalHolder"></div>
  `);
  if (ME.role === 'manager') {
    document.getElementById('newReqBtn').onclick = () => {
      document.getElementById('complianceModalHolder').innerHTML = `
        <div class="card card-pad mb-16" style="max-width:460px;margin-top:16px;">
          <h3 style="margin-top:0;">Add Compliance Requirement</h3>
          <div class="field"><label>Title</label><input id="crTitle" placeholder="e.g. Annual Safety Audit"></div>
          <div class="form-row">
            <div class="field"><label>Category</label><select id="crCategory"><option>Safety</option><option>Environmental</option><option>Labour</option><option>Production</option></select></div>
            <div class="field"><label>Due Date</label><input type="date" id="crDue"></div>
          </div>
          <button class="btn btn-primary btn-block" id="createReqBtn">Add Requirement</button>
        </div>`;
      document.getElementById('createReqBtn').onclick = async () => {
        try {
          await apiJSON('/compliance', 'POST', {
            title: document.getElementById('crTitle').value,
            category: document.getElementById('crCategory').value,
            due_date: new Date(document.getElementById('crDue').value).toISOString(),
          });
          toast('Requirement added.'); viewCompliance();
        } catch (e) { toast(e.message, true); }
      };
    };
  }
}
function showUploadCert(reqId) {
  document.getElementById('complianceModalHolder').innerHTML = `
    <div class="card card-pad mb-16" style="max-width:640px;margin-top:16px;">
      <h3 style="margin-top:0;">Upload Certificate / Document</h3>
      <p class="page-sub" style="margin-top:0;">The document will be scanned automatically to extract the certificate number, holder and expiry date.</p>
      <div class="field"><input type="file" id="certFile" accept="image/*,application/pdf"></div>
      <button class="btn btn-primary btn-block" id="uploadCertBtn">Upload &amp; Scan</button>
      <div id="ocrResult" style="margin-top:14px;"></div>
    </div>`;
  document.getElementById('uploadCertBtn').onclick = async () => {
    const f = document.getElementById('certFile').files[0];
    if (!f) return toast('Choose a file first', true);
    const fd = new FormData(); fd.append('document', f);
    document.getElementById('uploadCertBtn').textContent = 'Scanning...';
    try {
      const res = await fetch(`/api/compliance/${reqId}/document`, { method: 'POST', body: fd, credentials: 'same-origin' });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error);
      const conf = data.ocr_confidence;
      const lowConf = conf !== null && conf !== undefined && conf < 60;
      document.getElementById('ocrResult').innerHTML = `
        <div class="grid grid-2">
          <div class="card card-pad">
            <div class="text-muted" style="font-size:11px;text-transform:uppercase;margin-bottom:8px;">Original Document</div>
            ${renderEvidence(data.requirement.evidence_path)}
          </div>
          <div class="card card-pad">
            <div class="text-muted" style="font-size:11px;text-transform:uppercase;margin-bottom:8px;">Extracted Data</div>
            <p style="font-size:13px;margin:4px 0;"><b>Certificate No.</b><br>${data.ocr_fields.certificate_no ? esc(data.ocr_fields.certificate_no) : '<span class="text-muted">Not detected</span>'}</p>
            <p style="font-size:13px;margin:4px 0;"><b>Holder</b><br>${data.ocr_fields.holder ? esc(data.ocr_fields.holder) : '<span class="text-muted">Not detected</span>'}</p>
            <p style="font-size:13px;margin:4px 0;"><b>Expiry</b><br>${data.ocr_fields.valid_until ? fmtDate(data.ocr_fields.valid_until) : '<span class="text-muted">Not detected</span>'}</p>
            <p style="font-size:13px;margin:10px 0 0;">Confidence: ${conf !== null && conf !== undefined ? conf + '%' : 'n/a'}</p>
            ${lowConf ? `<div class="badge badge-medium" style="margin-top:8px;"><i data-lucide="alert-triangle" width="12" height="12" style="vertical-align:-2px;"></i> Manual Verification Required</div>` : conf !== null && conf !== undefined ? `<div class="badge badge-low" style="margin-top:8px;"><i data-lucide="check" width="12" height="12" style="vertical-align:-2px;"></i> OCR Confident</div>` : ''}
          </div>
        </div>
        <div style="text-align:right;margin-top:12px;"><span class="link" onclick="viewCompliance()">Done — back to Compliance Register</span></div>`;
      toast('Document uploaded — awaiting Head Office approval.');
    } catch (e) { toast(e.message, true); document.getElementById('uploadCertBtn').textContent = 'Upload & Scan'; }
  };
}

/* ===================== CONTRACTORS ===================== */
async function viewContractors(mineId) {
  setCrumb('Contractors');
  const qs = mineId ? `?mine_id=${encodeURIComponent(mineId)}` : '';
  const [{ mines }, d] = await Promise.all([getMinesCached(), api('/contractors' + qs)]);
  const filterHTML = mineFilterHTML(mines, mineId, 'viewContractors');
  setContent(`
    <div style="display:flex;justify-content:space-between;align-items:center;">
      <div><h1 class="page-title">Contractor Management</h1><p class="page-sub">Third-party contracts operating at your mine.</p></div>
      ${ME.role === 'manager' ? `<button class="btn btn-primary" id="newContractorBtn">+ Add Contractor</button>` : ''}
    </div>
    ${filterHTML}
    <div class="grid" style="grid-template-columns:repeat(auto-fill,minmax(280px,1fr));">
      ${d.contractors.length ? d.contractors.map(c => `
        <div class="card card-pad row-click" onclick="location.hash='#/contractors/${c.id}'">
          <h3 style="margin:0 0 2px;font-size:15px;">${esc(c.company_name)}</h3>
          <p class="text-muted" style="margin:0 0 12px;font-size:12.5px;">Contract: ${esc(c.contract_code)} · ${esc(c.mine_name || '')}</p>
          <p style="margin:0 0 4px;font-size:13px;"><b>Work:</b> ${esc(c.work_type || '—')}</p>
          <p style="margin:0 0 10px;font-size:13px;"><b>Period:</b> ${fmtDate(c.start_date)} – ${c.end_date ? fmtDate(c.end_date) : 'Ongoing'}</p>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            <span class="badge ${c.compliance_status === 'Compliant' ? 'badge-low' : 'badge-medium'}">${c.compliance_status}</span>
            <span class="badge ${c.is_active ? 'badge-low' : 'badge-high'}">${c.is_active ? 'Active' : 'Ended'}</span>
            <span class="badge ${c.safety_training_verified ? 'badge-low' : 'badge-medium'}">${c.safety_training_verified ? 'Safety <i data-lucide="check" width="12" height="12" style="vertical-align:-2px;"></i>' : 'Safety Pending'}</span>
          </div>
          <p class="text-muted" style="margin:10px 0 0;font-size:12px;">Documents: ${c.documents_verified}/${c.documents_total}</p>
        </div>`).join('') : `<div class="card empty" style="grid-column:1/-1;">No contractors recorded yet.</div>`}
    </div>
    <div id="contractorModalHolder"></div>
  `);
  if (ME.role === 'manager') {
    document.getElementById('newContractorBtn').onclick = () => {
      document.getElementById('contractorModalHolder').innerHTML = `
        <div class="card card-pad mb-16" style="max-width:460px;margin-top:16px;">
          <h3 style="margin-top:0;">Add Contractor</h3>
          <div class="form-row"><div class="field"><label>Company Name</label><input id="ctName"></div><div class="field"><label>Contract Code</label><input id="ctCode" placeholder="CT-024"></div></div>
          <div class="field"><label>Work Type</label><input id="ctWork" placeholder="Equipment Maintenance"></div>
          <div class="form-row"><div class="field"><label>Start Date</label><input type="date" id="ctStart"></div><div class="field"><label>End Date</label><input type="date" id="ctEnd"></div></div>
          <button class="btn btn-primary btn-block" id="createContractorBtn">Add Contractor</button>
        </div>`;
      document.getElementById('createContractorBtn').onclick = async () => {
        try {
          await apiJSON('/contractors', 'POST', {
            company_name: document.getElementById('ctName').value,
            contract_code: document.getElementById('ctCode').value,
            work_type: document.getElementById('ctWork').value,
            start_date: document.getElementById('ctStart').value,
            end_date: document.getElementById('ctEnd').value,
          });
          toast('Contractor added.'); viewContractors();
        } catch (e) { toast(e.message, true); }
      };
    };
  }
}

/* ===================== PRODUCTION ===================== */
async function viewProduction(mineId) {
  setCrumb('Production');
  const { mines } = await getMinesCached();
  if (!mineId && mines.length) mineId = mines[0].id; // per-mine figures need a mine picked; default to the first accessible one
  const qs = mineId ? `?mine_id=${encodeURIComponent(mineId)}` : '';
  const d = await api('/production/summary' + qs);
  const filterHTML = mineFilterHTML(mines, mineId, 'viewProduction');
  setContent(`
    <h1 class="page-title">Production Monitoring</h1>
    <p class="page-sub">Figures are stored per day and totalled from real records — nothing here is hardcoded.</p>
    ${filterHTML}
    <div class="grid grid-4 mb-16">
      <div class="card card-pad"><div class="label" style="font-size:11px;color:var(--text-muted);font-weight:700;">TODAY'S PRODUCTION</div><div class="num" style="font-size:24px;font-weight:700;color:var(--navy);">${d.today ? d.today.actual_tonnes.toLocaleString() + ' T' : '—'}</div></div>
      <div class="card card-pad"><div class="label" style="font-size:11px;color:var(--text-muted);font-weight:700;">TARGET</div><div class="num" style="font-size:24px;font-weight:700;color:var(--navy);">${d.today ? d.today.target_tonnes.toLocaleString() + ' T' : '—'}</div></div>
      <div class="card card-pad"><div class="label" style="font-size:11px;color:var(--text-muted);font-weight:700;">ACHIEVEMENT</div><div class="num" style="font-size:24px;font-weight:700;color:var(--navy);">${d.today ? d.today.achievement_pct + '%' : '—'}</div></div>
      <div class="card card-pad"><div class="label" style="font-size:11px;color:var(--text-muted);font-weight:700;">MONTH TO DATE</div><div class="num" style="font-size:24px;font-weight:700;color:var(--navy);">${d.month_achievement_pct}%</div></div>
    </div>
    <div class="card mb-16">
      <div class="card-head"><h3>Production Trend (last 30 days)</h3></div>
      <div class="card-pad"><div class="chart-scroll"><div class="chart-inner" style="min-width:${chartMinWidth(d.trend.map(r => r.date))}px;"><canvas id="prodChart"></canvas></div></div></div>
    </div>
    ${ME.role === 'manager' ? `
    <div class="card card-pad" style="max-width:420px;">
      <h3 style="margin-top:0;">Log Today's Production</h3>
      <div class="form-row"><div class="field"><label>Target (T)</label><input type="number" id="prTarget"></div><div class="field"><label>Actual (T)</label><input type="number" id="prActual"></div></div>
      <button class="btn btn-primary btn-block" id="logProdBtn">Save</button>
    </div>` : ''}
  `);
  if (d.trend.length) {
    new Chart(document.getElementById('prodChart'), {
      type: 'line',
      data: {
        labels: d.trend.map(r => r.date.slice(5)),
        datasets: [
          { label: 'Target', data: d.trend.map(r => r.target_tonnes), borderColor: '#DCE2E8', borderDash: [4, 4], fill: false },
          { label: 'Actual', data: d.trend.map(r => r.actual_tonnes), borderColor: '#1769AA', backgroundColor: 'rgba(23,105,170,0.08)', fill: true, tension: 0.3 },
        ],
      },
      options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { position: 'bottom', labels: { boxWidth: 10, font: { size: 11 } } } } },
    });
  }
  if (ME.role === 'manager') {
    document.getElementById('logProdBtn').onclick = async () => {
      try {
        await apiJSON('/production', 'POST', { target_tonnes: document.getElementById('prTarget').value, actual_tonnes: document.getElementById('prActual').value });
        toast('Production logged.'); viewProduction();
      } catch (e) { toast(e.message, true); }
    };
  }
}

/* ===================== MINE MAP (GIS) ===================== */
let _gisLeafletMap = null;

async function viewMineMap(mineIdOverride, category, severity, status) {
  setCrumb('Mine Map');
  const mines = await getMinesCached();
  let mineId = mineIdOverride || ME.mine_id || mines.mines[0]?.id;
  const mine = mines.mines.find(m => m.id == mineId);
  let mineOptions = '';
  if (mines.mines.length > 1) {
    mineOptions = `<select id="mapMineSelect" style="margin-right:10px;max-width:220px;">${mines.mines.map(m => `<option value="${m.id}" ${m.id===mineId?'selected':''}>${esc(m.name)}</option>`).join('')}</select>`;
  }
  if (!mineId) { setContent(`<div class="empty">No mines configured yet.</div>`); return; }

  const params = new URLSearchParams({ mine_id: mineId });
  if (category) params.set('category', category);
  if (severity) params.set('severity', severity);
  if (status) params.set('status', status);
  const d = await api(`/gis/map?${params.toString()}`);
  const colorHex = { red: '#C74646', orange: '#C58A18', yellow: '#E0A83C', green: '#2E7D5B', blue: '#2D6FA8', purple: '#8A5FC0', teal: '#2E9187' };

  const CATS = [['', 'All record types'], ['issue', 'Issues'], ['inspection', 'Inspections'], ['environmental', 'Environmental'], ['action', 'Corrective Actions']];
  const SEVS = [['', 'All severities'], ['High', 'High'], ['Medium', 'Medium'], ['Low', 'Low']];
  const hasRealMap = mine && mine.latitude != null && mine.longitude != null;
  const geotagged = d.markers.filter(m => m.latitude != null && m.longitude != null);
  const ungeotagged = d.markers.filter(m => m.latitude == null || m.longitude == null);

  setContent(`
    <h1 class="page-title">Mine Map</h1>
    <p class="page-sub">${hasRealMap
      ? 'Real basemap (OpenStreetMap) centered on this mine\'s configured coordinates. Only records with an actual recorded GPS point are plotted — click any marker to open the record.'
      : 'No real coordinates configured for this mine yet, so this is a schematic layout (Location registry positions, not a surveyed site plan) — an admin can set real coordinates under Admin \u2192 Mines to switch to an actual map. Click any marker to open the record.'}</p>
    <div class="mb-16" style="display:flex;flex-wrap:wrap;gap:10px;">
      ${mineOptions}
      <select id="mapCategorySelect">${CATS.map(([v, l]) => `<option value="${v}" ${v===(category||'')?'selected':''}>${l}</option>`).join('')}</select>
      <select id="mapSeveritySelect">${SEVS.map(([v, l]) => `<option value="${v}" ${v===(severity||'')?'selected':''}>${l}</option>`).join('')}</select>
    </div>
    <div class="card">
      <div class="card-pad">
        ${d.markers.length ? (hasRealMap
          ? `<div id="leafletMap" style="width:100%;height:420px;border-radius:8px;"></div>
             <div style="display:flex;gap:14px;flex-wrap:wrap;margin-top:12px;font-size:11.5px;color:var(--paper-dim);">
               <span><i data-lucide="circle" width="10" height="10" style="color:#C74646;fill:#C74646;vertical-align:-1px;"></i> High/Breach</span><span><i data-lucide="circle" width="10" height="10" style="color:#C58A18;fill:#C58A18;vertical-align:-1px;"></i> Medium</span><span><i data-lucide="circle" width="10" height="10" style="color:#E0A83C;fill:#E0A83C;vertical-align:-1px;"></i> Low</span><span><i data-lucide="circle" width="10" height="10" style="color:#2D6FA8;fill:#2D6FA8;vertical-align:-1px;"></i> Inspection pending</span><span><i data-lucide="circle" width="10" height="10" style="color:#2E7D5B;fill:#2E7D5B;vertical-align:-1px;"></i> Verified/Within limits</span><span><i data-lucide="circle" width="10" height="10" style="color:#8A5FC0;fill:#8A5FC0;vertical-align:-1px;"></i> Not assessed</span><span><i data-lucide="circle" width="10" height="10" style="color:#2E9187;fill:#2E9187;vertical-align:-1px;"></i> Corrective action evidence</span>
             </div>`
          : `<svg viewBox="0 0 100 70" style="width:100%;height:420px;background:var(--panel-2);border-radius:8px;">
              <rect x="1" y="1" width="98" height="68" fill="none" stroke="var(--line)" stroke-width="0.5"/>
              ${d.markers.map((m, idx) => `
                <g class="map-marker" style="cursor:pointer;" onclick="location.hash='${m.link}'">
                  <circle cx="${m.map_x ?? 50}" cy="${m.map_y ?? 35}" r="2.2" fill="${colorHex[m.marker_color] || '#888'}" stroke="#fff" stroke-width="0.4"/>
                  <title>${esc(m.label)} — ${esc(m.status || '')}${m.path ? ' — ' + esc(m.path) : ''}</title>
                </g>`).join('')}
            </svg>
            <div style="display:flex;gap:14px;flex-wrap:wrap;margin-top:12px;font-size:11.5px;color:var(--paper-dim);">
              <span><i data-lucide="circle" width="10" height="10" style="color:#C74646;fill:#C74646;vertical-align:-1px;"></i> High/Breach</span><span><i data-lucide="circle" width="10" height="10" style="color:#C58A18;fill:#C58A18;vertical-align:-1px;"></i> Medium</span><span><i data-lucide="circle" width="10" height="10" style="color:#E0A83C;fill:#E0A83C;vertical-align:-1px;"></i> Low</span><span><i data-lucide="circle" width="10" height="10" style="color:#2D6FA8;fill:#2D6FA8;vertical-align:-1px;"></i> Inspection pending</span><span><i data-lucide="circle" width="10" height="10" style="color:#2E7D5B;fill:#2E7D5B;vertical-align:-1px;"></i> Verified/Within limits</span><span><i data-lucide="circle" width="10" height="10" style="color:#8A5FC0;fill:#8A5FC0;vertical-align:-1px;"></i> Not assessed</span><span><i data-lucide="circle" width="10" height="10" style="color:#2E9187;fill:#2E9187;vertical-align:-1px;"></i> Corrective action evidence</span>
            </div>`)
          : `<div class="empty">No mapped records match this filter yet.</div>`}
        ${d.markers.length ? `
        <div class="card mb-16" style="margin-top:16px;">
          <div class="table-wrap">
            <table>
              <thead><tr><th class="col-name">Record</th><th>Type</th><th>Location</th><th class="col-status">Status</th><th>Geotagged</th></tr></thead>
              <tbody>
                ${d.markers.map(m => `<tr class="row-click" onclick="location.hash='${m.link}'"><td><b>${esc(m.label)}</b></td><td>${esc(m.record_type)}</td><td>${esc(m.name || '—')}</td><td>${esc(m.status || '—')}</td><td>${m.latitude != null ? '<i data-lucide="check" width="12" height="12" style="vertical-align:-2px;"></i> GPS' : 'Schematic only'}</td></tr>`).join('')}
              </tbody>
            </table>
          </div>
        </div>` : ''}
      </div>
    </div>
    ${d.unlocated_issues.length ? `
      <div class="card">
        <div class="card-head"><h3>Unmapped Open Issues</h3><span class="text-muted" style="font-size:11.5px;">No structured location or GPS assigned</span></div>
        <div class="table-wrap">
          <table><tbody>${d.unlocated_issues.map(i => `<tr class="row-click" onclick="location.hash='#/issues/${i.id}'"><td><b>${i.code}</b></td><td>${esc(i.category)}</td><td>${esc(i.location_text || '—')}</td><td><span class="badge ${sevClass(i.severity)}">${i.severity}</span></td></tr>`).join('')}</tbody></table>
        </div>
      </div>` : ''}
  `);

  if (hasRealMap && d.markers.length) {
    if (_gisLeafletMap) { _gisLeafletMap.remove(); _gisLeafletMap = null; }
    const map = L.map('leafletMap').setView([mine.latitude, mine.longitude], 14);
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '&copy; OpenStreetMap contributors', maxZoom: 19,
    }).addTo(map);
    L.circleMarker([mine.latitude, mine.longitude], { radius: 8, color: '#fff', weight: 2, fillColor: '#2F6FE4', fillOpacity: 1 })
      .addTo(map).bindTooltip(mine.name + ' (mine center)');
    geotagged.forEach(m => {
      L.circleMarker([m.latitude, m.longitude], {
        radius: 7, color: '#fff', weight: 1.5, fillColor: colorHex[m.marker_color] || '#888', fillOpacity: 0.9,
      }).addTo(map)
        .bindTooltip(`${m.label} — ${m.status || ''}`)
        .on('click', () => { location.hash = m.link; });
    });
    if (ungeotagged.length) {
      // Records with no real GPS still show at the mine center so they aren't
      // silently dropped from the map, clearly labeled as approximate.
      ungeotagged.forEach(m => {
        L.circleMarker([mine.latitude, mine.longitude], {
          radius: 5, color: colorHex[m.marker_color] || '#888', weight: 1, fillColor: 'transparent', fillOpacity: 0, dashArray: '2,2',
        }).addTo(map).bindTooltip(`${m.label} (no GPS recorded — shown at mine center)`).on('click', () => { location.hash = m.link; });
      });
    }
    _gisLeafletMap = map;
  }

  const sel = document.getElementById('mapMineSelect');
  if (sel) sel.onchange = () => viewMineMap(parseInt(sel.value), category, severity, status);
  document.getElementById('mapCategorySelect').onchange = (e) => viewMineMap(mineId, e.target.value || undefined, severity, status);
  document.getElementById('mapSeveritySelect').onchange = (e) => viewMineMap(mineId, category, e.target.value || undefined, status);
}

/* ===================== REGULATORY DASHBOARD ===================== */
async function viewRegulatoryDashboard() {
  setCrumb('Regulatory Overview');
  const [mines, risk, compliance] = await Promise.all([api('/mines'), api('/risk'), api('/compliance')]);
  const totalIssues = mines.mines.reduce((s, m) => s + m.total_issues, 0);
  const highRisk = risk.areas.filter(a => a.risk_level === 'HIGH' || a.risk_level === 'CRITICAL').length;
  const overdue = mines.mines.reduce((s, m) => s + m.overdue, 0);
  setContent(`
    <h1 class="page-title">Regulatory Dashboard</h1>
    <p class="page-sub">Read-only oversight across all monitored mines.</p>
    <div class="grid grid-4 mb-16">
      <div class="card"><div class="stat"><div class="icon icon-blue"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M2 20h20M5 20V8l7-5 7 5v12"/></svg></div><div><div class="label">Mines Monitored</div><div class="num">${mines.mines.length}</div></div></div></div>
      <div class="card"><div class="stat"><div class="icon icon-warn"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg></div><div><div class="label">Compliance Issues</div><div class="num">${totalIssues}</div></div></div></div>
      <div class="card"><div class="stat"><div class="icon icon-crit"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg></div><div><div class="label">High Risk</div><div class="num">${highRisk}</div></div></div></div>
      <div class="card"><div class="stat"><div class="icon icon-crit"><i data-lucide="clock" width="20" height="20" style="vertical-align:-2px;"></i></div><div><div class="label">Overdue Actions</div><div class="num">${overdue}</div></div></div></div>
    </div>
    <div class="card mb-16">
      <div class="card-head"><h3>Mine Compliance</h3></div>
      <div class="table-wrap">
        <table>
          <thead><tr><th class="col-name">Mine</th><th>Compliance</th><th>Open Issues</th><th>High Risk</th></tr></thead>
          <tbody>${mines.mines.map(m => `
            <tr><td><b>${esc(m.name)}</b></td>
            <td style="width:200px;"><div style="background:var(--border);border-radius:20px;height:8px;overflow:hidden;"><div style="width:${m.compliance_pct}%;background:${m.compliance_pct < 80 ? 'var(--warning)' : 'var(--success)'};height:100%;"></div></div><span class="text-muted" style="font-size:11.5px;">${m.compliance_pct}%${m.compliance_pct < 80 ? ' <i data-lucide="alert-triangle" width="12" height="12" style="vertical-align:-2px;"></i>' : ''}</span></td>
            <td>${m.open_issues}</td><td>${m.high_risk}</td></tr>`).join('')}</tbody>
        </table>
      </div>
    </div>
    <div class="card">
      <div class="card-head"><h3>Compliance Register (all mines)</h3></div>
      <div class="table-wrap">
        <table><thead><tr><th>Requirement</th><th class="col-name">Mine</th><th class="col-date">Due Date</th><th class="col-status">Status</th></tr></thead>
        <tbody>${compliance.requirements.length ? compliance.requirements.map(r => `<tr><td>${esc(r.title)}</td><td>${esc(r.mine_name||'—')}</td><td>${fmtDate(r.due_date)}</td><td><span class="badge ${r.status==='Compliant'?'badge-low':r.status==='Overdue'?'badge-high':'badge-medium'}">${r.status}</span></td></tr>`).join('') : `<tr><td colspan="4" class="empty">No compliance records yet.</td></tr>`}</tbody>
        </table>
      </div>
    </div>
  `);
}

/* ===================== PROFILE ===================== */
function viewProfile() {
  setCrumb('Profile');
  setContent(`
    <h1 class="page-title">My Profile</h1>
    <div class="card card-pad" style="max-width:420px;">
      <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">EMPLOYEE ID</p><p style="margin:0 0 12px;">${esc(ME.employee_id)}</p>
      <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">NAME</p><p style="margin:0 0 12px;">${esc(ME.name)}</p>
      <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">ROLE</p><p style="margin:0 0 12px;">${esc(ROLE_LABEL[ME.role] || ME.role)}</p>
      <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">MINE</p><p style="margin:0 0 12px;">${esc(ME.mine_name || '—')}</p>
      <p class="text-muted" style="margin:0 0 2px;font-size:11.5px;">DEPARTMENT</p><p style="margin:0;">${esc(ME.department || '—')}</p>
    </div>
  `);
}

/* ===================== ATTENDANCE ===================== */
async function viewAttendance() {
  setCrumb('Attendance');
  let d;
  try { d = await api('/attendance/today'); } catch (e) { return toast(e.message, true); }
  const a = d.attendance;
  const checkedIn = a && a.check_in_time;
  const checkedOut = a && a.check_out_time;

  function buildGpsBoxHTML(a) {
    if (!a || !a.check_in_time) return '<div class="gps-box" id="attGpsBox">Location: Not captured yet</div>';

    // Parse lat/lng from check_in_gps which may be:
    //   - GeoJSON object: { type: "Point", coordinates: [lng, lat] }
    //   - WKT string:     "POINT(lng lat)"
    //   - null/undefined: no GPS stored
    let lat = null, lng = null;
    try {
      const g = a.check_in_gps;
      if (g && typeof g === 'object' && Array.isArray(g.coordinates)) {
        lng = parseFloat(g.coordinates[0]);
        lat = parseFloat(g.coordinates[1]);
      } else if (g && typeof g === 'string') {
        const parts = g.replace('POINT(', '').replace(')', '').trim().split(/\s+/);
        lng = parseFloat(parts[0]); lat = parseFloat(parts[1]);
      }
    } catch (_) {}
    const hasGps = lat !== null && !isNaN(lat) && lng !== null && !isNaN(lng);

    if (a.check_in_within_geofence === true && hasGps) {
      return `<div class="gps-box ok" id="attGpsBox">
        <div style="font-weight:600;margin-bottom:3px;color:var(--ok);">Location Verified <i data-lucide="check" width="14" height="14" style="vertical-align:-2px;"></i></div>
        <div style="color:var(--paper);font-size:12.5px;font-weight:500;">${esc(ME.mine_name || 'Mine')}</div>
        <div style="font-family:monospace;font-size:12px;margin:2px 0;color:var(--paper-dim);">${lat.toFixed(4)}, ${lng.toFixed(4)}</div>
        <div style="font-size:11.5px;color:var(--paper-faint);">${Math.round(a.check_in_distance_m)}m from mine center · Checked in at ${esc(fmtDateTime(a.check_in_time))}</div>
      </div>`;
    }
    if (a.check_in_within_geofence === false && hasGps) {
      return `<div class="gps-box" id="attGpsBox" style="border-color:var(--amber);color:var(--amber-deep);">
        <div style="font-weight:600;margin-bottom:3px;">Location Recorded</div>
        <div style="color:var(--paper);font-size:12.5px;font-weight:500;">${esc(ME.mine_name || 'Mine')}</div>
        <div style="font-family:monospace;font-size:12px;margin:2px 0;color:var(--paper-dim);">${lat.toFixed(4)}, ${lng.toFixed(4)}</div>
        <div style="font-size:11.5px;color:var(--paper-faint);">${Math.round(a.check_in_distance_m)}m from mine center (outside zone) · ${esc(fmtDateTime(a.check_in_time))}</div>
      </div>`;
    }
    if (hasGps) {
      // GPS captured but no geofence configured
      return `<div class="gps-box ok" id="attGpsBox">
        <div style="font-weight:600;margin-bottom:3px;color:var(--ok);">Location captured</div>
        <div style="color:var(--paper);font-size:12.5px;font-weight:500;">${esc(ME.mine_name || 'Mine')}</div>
        <div style="font-family:monospace;font-size:12px;margin:2px 0;color:var(--paper-dim);">${lat.toFixed(4)}, ${lng.toFixed(4)}</div>
        <div style="font-size:11.5px;color:var(--paper-faint);">Checked in at ${esc(fmtDateTime(a.check_in_time))}</div>
      </div>`;
    }
    return `<div class="gps-box ok" id="attGpsBox">Recorded · ${esc(fmtDateTime(a.check_in_time))}</div>`;
  }

  setContent(`
    <h1 class="page-title">Today's Attendance</h1>
    <p class="page-sub">${esc(fmtDate(d.date || new Date().toISOString()))} &middot; ${esc(d.mine_name || 'No mine assigned')}</p>
    <div class="card card-pad" style="max-width:460px;">
      <div style="display:flex;flex-direction:column;gap:10px;">
        ${buildGpsBoxHTML(a)}
        <div style="display:flex;justify-content:space-between;font-size:13.5px;">
          <span class="text-muted">Shift</span><b>${esc((a && a.shift) || 'General Shift')}</b>
        </div>
        <div style="display:flex;justify-content:space-between;font-size:13.5px;">
          <span class="text-muted">Check-in</span><b>${checkedIn ? esc(fmtDateTime(a.check_in_time)) : '—'}</b>
        </div>
        <div style="display:flex;justify-content:space-between;font-size:13.5px;">
          <span class="text-muted">Check-out</span><b>${checkedOut ? esc(fmtDateTime(a.check_out_time)) : '—'}</b>
        </div>
        <div style="display:flex;justify-content:space-between;font-size:13.5px;">
          <span class="text-muted">Status</span><span class="badge ${(a ? a.status : 'Not Checked In') === 'Present' ? 'badge-CLOSED' : 'badge-medium'}">${esc((a && a.status) || 'Not Checked In')}</span>
        </div>
      </div>
      <div style="margin-top:20px;">
        ${!checkedIn
          ? `<button class="btn btn-primary btn-block" id="checkInBtn">Mark Attendance (Check In)</button>`
          : !checkedOut
            ? `<button class="btn btn-outline btn-block" id="checkOutBtn">Check Out</button>`
            : `<div class="empty">Today's shift is complete${a.duration_minutes ? ` &mdash; ${Math.floor(a.duration_minutes/60)}h ${a.duration_minutes%60}m on site` : ''}.</div>`}
      </div>
    </div>
  `);

  const inBtn = document.getElementById('checkInBtn');
  if (inBtn) inBtn.onclick = async () => {
    inBtn.disabled = true; inBtn.textContent = 'Capturing GPS…';
    // Show live GPS update in the box while waiting
    const gpsBox = document.getElementById('attGpsBox');
    if (gpsBox) { gpsBox.innerHTML = '<span style="color:var(--paper-dim);"><i data-lucide="locate-fixed" width="13" height="13" style="vertical-align:-2px;"></i> Capturing your location…</span>'; }
    const loc = await getLocation();
    if (!loc || loc.error) {
      if (gpsBox) {
        gpsBox.innerHTML = `
          <div style="color:var(--critical);font-weight:600;margin-bottom:4px;">Location permission is required for attendance.</div>
          <div style="font-size:12px;color:var(--paper-dim);margin-bottom:6px;">Please enable location permissions in your browser/device settings.</div>
          <button type="button" class="btn btn-sm btn-outline" onclick="viewAttendance()">Try Again</button>
        `;
        gpsBox.className = 'gps-box';
      }
      toast('Location permission is required for attendance.', true);
      inBtn.disabled = false; inBtn.textContent = 'Mark Attendance (Check In)'; return;
    }
    // Show live preview
    if (gpsBox) { gpsBox.innerHTML = formatGpsBox(loc, ME.mine_name); gpsBox.classList.add('ok'); }
    try {
      await apiJSON('/attendance/check-in', 'POST', { lat: loc.lat, lng: loc.lng });
      toast('Checked in');
      viewAttendance();
    } catch (e) { toast(e.message, true); inBtn.disabled = false; inBtn.textContent = 'Mark Attendance (Check In)'; }
  };
  const outBtn = document.getElementById('checkOutBtn');
  if (outBtn) outBtn.onclick = async () => {
    outBtn.disabled = true; outBtn.textContent = 'Capturing GPS…';
    const gpsBox = document.getElementById('attGpsBox');
    if (gpsBox) { gpsBox.innerHTML = '<span style="color:var(--paper-dim);"><i data-lucide="locate-fixed" width="13" height="13" style="vertical-align:-2px;"></i> Capturing your location…</span>'; }
    const loc = await getLocation();
    if (!loc || loc.error) {
      if (gpsBox) {
        gpsBox.innerHTML = `
          <div style="color:var(--critical);font-weight:600;margin-bottom:4px;">Location permission is required for attendance.</div>
          <div style="font-size:12px;color:var(--paper-dim);margin-bottom:6px;">Please enable location permissions in your browser/device settings.</div>
          <button type="button" class="btn btn-sm btn-outline" onclick="viewAttendance()">Try Again</button>
        `;
        gpsBox.className = 'gps-box';
      }
      toast('Location permission is required for attendance.', true);
      outBtn.disabled = false; outBtn.textContent = 'Check Out'; return;
    }
    try {
      await apiJSON('/attendance/check-out', 'POST', { lat: loc.lat, lng: loc.lng });
      toast('Checked out');
      viewAttendance();
    } catch (e) { toast(e.message, true); outBtn.disabled = false; outBtn.textContent = 'Check Out'; }
  };
}

async function viewWorkforceAttendance(mineId) {
  setCrumb('Workforce Attendance');
  let d, mines;
  try {
    const qs = mineId ? `?mine_id=${encodeURIComponent(mineId)}` : '';
    const [minesResp, attResp] = await Promise.all([getMinesCached(), api('/attendance/mine' + qs)]);
    mines = minesResp.mines;
    d = attResp;
  } catch (e) { return toast(e.message, true); }
  const s = d.summary;
  const canMark = (ME.role === 'manager' || ME.role === 'admin');
  const filterHTML = mineFilterHTML(mines, mineId, 'viewWorkforceAttendance');

  const byDept = {};
  d.employees.forEach(e => { const k = e.department || 'Unassigned'; (byDept[k] = byDept[k] || []).push(e); });

  setContent(`
    ${filterHTML}
    <h1 class="page-title">Workforce Attendance</h1>
    <p class="page-sub">Today's check-in status across ${esc(String(s.total))} employee${s.total === 1 ? '' : 's'} in your mine access.</p>
    <div class="grid grid-4 mb-16">
      <div class="card stat"><div class="icon icon-ok"><i data-lucide="check" width="20" height="20" style="vertical-align:-2px;"></i></div><div><div class="label">Present</div><div class="num">${s.present}</div></div></div>
      <div class="card stat"><div class="icon icon-crit"><i data-lucide="x" width="20" height="20" style="vertical-align:-2px;"></i></div><div><div class="label">Absent</div><div class="num">${s.absent}</div></div></div>
      <div class="card stat"><div class="icon icon-warn"><i data-lucide="pause-circle" width="20" height="20" style="vertical-align:-2px;"></i></div><div><div class="label">On Leave</div><div class="num">${s.on_leave}</div></div></div>
      <div class="card stat"><div class="icon icon-blue">?</div><div><div class="label">Not Checked In</div><div class="num">${s.not_checked_in}</div></div></div>
    </div>
    ${Object.keys(byDept).length ? Object.entries(byDept).map(([dept, rows]) => `
      <div class="card mb-16">
        <div class="card-head"><h3>${esc(dept)}</h3><span class="text-muted" style="font-size:12px;">${rows.length} employee${rows.length === 1 ? '' : 's'}</span></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th class="col-name">Employee</th><th>Role</th><th>Shift</th><th class="col-date">Check-in</th><th class="col-status">Status</th>${canMark ? '<th></th>' : ''}</tr></thead>
            <tbody>
              ${rows.map(e => `
                <tr>
                  <td><b>${esc(e.employee_id)}</b> &middot; ${esc(e.name)}</td>
                  <td>${esc(ROLE_LABEL[e.role] || e.role)}</td>
                  <td>${esc(e.shift)}</td>
                  <td>${e.check_in_time ? esc(fmtDateTime(e.check_in_time)) : '—'}</td>
                  <td><span class="badge ${e.status === 'Present' ? 'badge-CLOSED' : e.status === 'Not Checked In' ? 'badge-medium' : 'badge-high'}">${esc(e.status)}</span></td>
                  ${canMark ? `<td>${e.status === 'Not Checked In' ? `
                    <span class="link" onclick="markAttendance(${e.user_id}, 'Absent')" style="margin-right:10px;">Mark Absent</span>
                    <span class="link" onclick="markAttendance(${e.user_id}, 'On Leave')">Mark On Leave</span>` : ''}</td>` : ''}
                </tr>`).join('')}
            </tbody>
          </table>
        </div>
      </div>
    `).join('') : `<div class="empty">No mine-bound employees in your access yet.</div>`}
  `);
}

async function markAttendance(userId, status) {
  try {
    await apiJSON('/attendance/mark', 'POST', { user_id: userId, status });
    toast(`Marked ${status}`);
    viewWorkforceAttendance();
  } catch (e) { toast(e.message, true); }
}

/* ===================== GRIEVANCE MANAGEMENT ===================== */
const GRIEVANCE_STEPS = ['SUBMITTED', 'REVIEWED', 'ASSIGNED', 'UNDER_INVESTIGATION', 'RESOLUTION_PROPOSED', 'RESOLVED', 'CLOSED'];
const GRIEVANCE_STEP_LABEL = {
  SUBMITTED: 'Submitted', REVIEWED: 'Reviewed', ASSIGNED: 'Assigned',
  UNDER_INVESTIGATION: 'Under Investigation', RESOLUTION_PROPOSED: 'Resolution Proposed',
  RESOLVED: 'Resolved', CLOSED: 'Closed',
};
const GRIEVANCE_CATEGORIES = ['Workplace', 'Safety', 'Wages', 'Harassment', 'Facilities', 'Other'];

async function viewGrievances(mineId) {
  setCrumb('Grievances');
  const qs = mineId ? `?mine_id=${encodeURIComponent(mineId)}` : '';
  const [minesResp, d] = await Promise.all([
    ME.role !== 'worker' ? getMinesCached().catch(() => ({ mines: [] })) : Promise.resolve({ mines: [] }),
    api('/grievances' + qs),
  ]);
  const mines = minesResp.mines || [];
  const filterHTML = ME.role === 'worker' ? '' : mineFilterHTML(mines, mineId, 'viewGrievances');
  const statusBadge = { SUBMITTED: 'badge-medium', REVIEWED: 'badge-medium', ASSIGNED: 'badge-ASSIGNED', UNDER_INVESTIGATION: 'badge-IN_PROGRESS', RESOLUTION_PROPOSED: 'badge-VERIFICATION', RESOLVED: 'badge-CLOSED', CLOSED: 'badge-low' };

  setContent(`
    <div style="display:flex;justify-content:space-between;align-items:center;">
      <div><h1 class="page-title">Grievances</h1><p class="page-sub">${ME.role === 'worker' ? 'Grievances you have submitted.' : 'Workplace grievances within your mine access.'}</p></div>
      ${['worker', 'inspector', 'action_officer', 'manager'].includes(ME.role) ? `<button class="btn btn-primary" id="newGrievanceBtn">+ Submit Grievance</button>` : ''}
    </div>
    ${filterHTML}
    <div class="card">
      <div class="table-wrap">
        <table>
          <thead><tr><th class="col-id">Code</th><th>Category</th><th class="col-name">Mine</th><th class="col-sev">Priority</th><th class="col-name">Assigned To</th><th class="col-status">Status</th></tr></thead>
          <tbody>
            ${d.grievances.length ? d.grievances.map(g => `
              <tr class="row-click" onclick="location.hash='#/grievances/${g.id}'">
                <td><b>${esc(g.code)}</b></td>
                <td>${esc(g.category)}</td>
                <td>${esc(g.mine_name || '—')}</td>
                <td>${esc(g.priority || '—')}</td>
                <td>${esc(g.assignee_name || '—')}</td>
                <td><span class="badge ${statusBadge[g.status] || 'badge-medium'}">${esc(GRIEVANCE_STEP_LABEL[g.status] || g.status)}</span></td>
              </tr>`).join('') : `<tr><td colspan="6" class="empty">No grievances recorded yet.</td></tr>`}
          </tbody>
        </table>
      </div>
    </div>
  `);

  const btn = document.getElementById('newGrievanceBtn');
  if (btn) btn.onclick = showSubmitGrievanceForm;
}

function showSubmitGrievanceForm() {
  setCrumb('Submit Grievance');
  setContent(`
    <h1 class="page-title">Submit a Grievance</h1>
    <p class="page-sub">Confidential workplace grievance, routed to your Mine Manager for review.</p>
    <div class="card card-pad" style="max-width:640px;">
      <form id="grvForm">
        <div class="field">
          <label>Category</label>
          <div class="option-grid" id="grvCatGrid">
            ${GRIEVANCE_CATEGORIES.map(c => `<div class="opt" data-cat="${c}">${c}</div>`).join('')}
          </div>
        </div>
        <div class="field">
          <label>Describe the grievance</label>
          <textarea id="grvDescription" rows="4" placeholder="What happened, and where?" required></textarea>
        </div>
        <div class="field">
          <label>Add evidence (optional)</label>
          <div class="upload-box" id="grvUploadBox"><i data-lucide="camera" width="13" height="13" style="vertical-align:-2px;"></i> Tap to attach a photo/video</div>
          <input type="file" id="grvFileInput" accept="image/*,video/*" capture="environment" class="hidden">
        </div>
        <div class="field">
          <label>Location capture</label>
          <div class="gps-box" id="grvGpsBox"><i data-lucide="map-pin" width="13" height="13" style="vertical-align:-2px;"></i> Capturing device location...</div>
        </div>
        <button type="submit" class="btn btn-primary btn-block" id="grvSubmitBtn">Submit Grievance</button>
      </form>
    </div>
  `);

  document.querySelectorAll('#grvCatGrid .opt').forEach(el => el.onclick = () => {
    document.querySelectorAll('#grvCatGrid .opt').forEach(o => o.classList.remove('selected'));
    el.classList.add('selected');
  });

  const uploadBox = document.getElementById('grvUploadBox');
  const fileInput = document.getElementById('grvFileInput');
  uploadBox.onclick = () => fileInput.click();
  fileInput.onchange = () => { if (fileInput.files[0]) { uploadBox.innerHTML = '<i data-lucide="check" width="13" height="13" style="vertical-align:-2px;"></i> ' + esc(fileInput.files[0].name); uploadBox.classList.add('has-file'); } };

  let coords = null;
  setupFormLocationCapture('grvGpsBox', null, (c) => { coords = c; });

  document.getElementById('grvForm').onsubmit = async (e) => {
    e.preventDefault();
    const cat = document.querySelector('#grvCatGrid .opt.selected');
    if (!cat) return toast('Please select a category', true);
    if (!requireValidLocation(coords)) return;
    const btn = document.getElementById('grvSubmitBtn');
    btn.disabled = true; btn.textContent = 'Submitting...';

    const fd = new FormData();
    fd.append('category', cat.dataset.cat);
    fd.append('description', document.getElementById('grvDescription').value);
    fd.append('captured_at', new Date().toISOString());
    fd.append('latitude', coords.lat); fd.append('longitude', coords.lng);
    if (fileInput.files[0]) fd.append('evidence', fileInput.files[0]);

    try {
      const res = await fetch('/api/grievances', { method: 'POST', body: fd, credentials: 'same-origin' });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error);
      toast(`Grievance ${data.grievance.code} submitted`);
      location.hash = `#/grievances/${data.grievance.id}`;
    } catch (e2) { toast(e2.message, true); btn.disabled = false; btn.textContent = 'Submit Grievance'; }
  };
}

async function viewGrievanceDetail(id) {
  setCrumb('Grievance Details');
  setContent(`<div class="empty">Loading...</div>`);
  let g;
  try { ({ grievance: g } = await api(`/grievances/${id}`)); }
  catch (e) { setContent(`<div class="empty">Couldn't load this grievance — ${esc(e.message)}.</div>`); return; }

  const stepIdx = GRIEVANCE_STEPS.indexOf(g.status);
  setContent(`
    <h1 class="page-title">${esc(g.code)}</h1>
    <p class="page-sub">${esc(g.category)} &middot; ${esc(g.mine_name || '')} &middot; submitted by ${esc(g.worker_name || '—')}</p>
    <div class="grid grid-2">
      <div class="card card-pad">
        <p style="margin:0 0 14px;white-space:pre-wrap;">${esc(g.description)}</p>
        ${g.evidence_path ? renderEvidence(g.evidence_path) : ''}
        ${g.latitude ? `<p class="text-muted" style="font-size:12px;"><i data-lucide="map-pin" width="13" height="13" style="vertical-align:-2px;"></i> ${g.latitude.toFixed(4)}, ${g.longitude.toFixed(4)} &middot; ${fmtDateTime(g.captured_at)}</p>` : ''}
        <div style="display:flex;gap:20px;margin-top:16px;">
          <div><span class="text-muted" style="font-size:12px;">Priority</span><br><b>${esc(g.priority || '—')}</b></div>
          <div><span class="text-muted" style="font-size:12px;">Assigned to</span><br><b>${esc(g.assignee_name || '—')}</b></div>
        </div>
        ${g.resolution_notes ? `<div class="mb-16" style="margin-top:16px;"><span class="text-muted" style="font-size:12px;">Resolution notes</span><p style="white-space:pre-wrap;">${esc(g.resolution_notes)}</p></div>` : ''}
        <div id="grvActionBox" style="margin-top:20px;"></div>
      </div>
      <div class="card">
        <div class="card-head"><h3>Status</h3></div>
        <div class="card-pad">
          <div class="stepper">
            ${GRIEVANCE_STEPS.map((s, i) => `
              <div class="step ${i < stepIdx ? 'done' : i === stepIdx ? 'current' : ''}">
                <div class="node-wrap"><div class="node"></div>${i < GRIEVANCE_STEPS.length - 1 ? '<div class="stem"></div>' : ''}</div>
                <div class="label">${GRIEVANCE_STEP_LABEL[s]}</div>
              </div>`).join('')}
          </div>
        </div>
      </div>
    </div>
  `);

  renderGrievanceActionBox(g);
}

function renderGrievanceActionBox(g) {
  const box = document.getElementById('grvActionBox');
  if (!box) return;
  const isManager = ME.role === 'manager' || ME.role === 'admin';
  const isAssignee = ME.id === g.assigned_to;

  if (g.status === 'SUBMITTED' && isManager) {
    box.innerHTML = `
      <label style="font-size:12.5px;font-weight:600;color:var(--paper-dim);">Set priority and review</label>
      <select id="grvPriority" style="margin:8px 0;width:100%;padding:8px;border-radius:8px;border:1px solid var(--line);background:var(--panel-2);color:var(--paper);">
        <option>Low</option><option selected>Medium</option><option>High</option>
      </select>
      <button class="btn btn-primary btn-block" id="grvReviewBtn">Mark Reviewed</button>`;
    document.getElementById('grvReviewBtn').onclick = async () => {
      try { await apiJSON(`/grievances/${g.id}/review`, 'POST', { priority: document.getElementById('grvPriority').value }); viewGrievanceDetail(g.id); }
      catch (e) { toast(e.message, true); }
    };
  } else if (g.status === 'REVIEWED' && isManager) {
    box.innerHTML = `<div class="empty">Loading officers…</div>`;
    api('/issues/officers/available').then(({ officers }) => {
      box.innerHTML = `
        <label style="font-size:12.5px;font-weight:600;color:var(--paper-dim);">Assign to</label>
        <select id="grvOfficer" style="margin:8px 0;width:100%;padding:8px;border-radius:8px;border:1px solid var(--line);background:var(--panel-2);color:var(--paper);">
          ${officers.length ? officers.map(o => `<option value="${o.id}">${esc(o.name)} (${esc(o.mine_name || '')})</option>`).join('') : '<option value="">No officers available</option>'}
        </select>
        <button class="btn btn-primary btn-block" id="grvAssignBtn">Assign</button>`;
      document.getElementById('grvAssignBtn').onclick = async () => {
        const officerId = document.getElementById('grvOfficer').value;
        if (!officerId) return toast('No officer selected', true);
        try { await apiJSON(`/grievances/${g.id}/assign`, 'POST', { assigned_to: officerId }); viewGrievanceDetail(g.id); }
        catch (e) { toast(e.message, true); }
      };
    }).catch(() => { box.innerHTML = `<div class="empty">Couldn't load officers.</div>`; });
  } else if (g.status === 'ASSIGNED' && (isManager || isAssignee)) {
    box.innerHTML = `<button class="btn btn-primary btn-block" id="grvStartBtn">Start Investigation</button>`;
    document.getElementById('grvStartBtn').onclick = async () => {
      try { await apiJSON(`/grievances/${g.id}/start-investigation`, 'POST', {}); viewGrievanceDetail(g.id); }
      catch (e) { toast(e.message, true); }
    };
  } else if (g.status === 'UNDER_INVESTIGATION' && (isManager || isAssignee)) {
    box.innerHTML = `
      <label style="font-size:12.5px;font-weight:600;color:var(--paper-dim);">Resolution notes</label>
      <textarea id="grvResNotes" rows="3" style="width:100%;margin:8px 0;padding:8px;border-radius:8px;border:1px solid var(--line);background:var(--panel-2);color:var(--paper);"></textarea>
      <button class="btn btn-primary btn-block" id="grvProposeBtn">Propose Resolution</button>`;
    document.getElementById('grvProposeBtn').onclick = async () => {
      const notes = document.getElementById('grvResNotes').value.trim();
      if (!notes) return toast('Resolution notes are required', true);
      try { await apiJSON(`/grievances/${g.id}/propose-resolution`, 'POST', { resolution_notes: notes }); viewGrievanceDetail(g.id); }
      catch (e) { toast(e.message, true); }
    };
  } else if (g.status === 'RESOLUTION_PROPOSED' && isManager) {
    box.innerHTML = `
      <label style="font-size:12.5px;font-weight:600;color:var(--paper-dim);">Decision comment (optional)</label>
      <textarea id="grvComment" rows="2" style="width:100%;margin:8px 0;padding:8px;border-radius:8px;border:1px solid var(--line);background:var(--panel-2);color:var(--paper);"></textarea>
      <button class="btn btn-primary btn-block" id="grvResolveBtn">Mark Resolved</button>`;
    document.getElementById('grvResolveBtn').onclick = async () => {
      try { await apiJSON(`/grievances/${g.id}/resolve`, 'POST', { comment: document.getElementById('grvComment').value }); viewGrievanceDetail(g.id); }
      catch (e) { toast(e.message, true); }
    };
  } else if (g.status === 'RESOLVED' && isManager) {
    box.innerHTML = `<button class="btn btn-outline btn-block" id="grvCloseBtn">Close Grievance</button>`;
    document.getElementById('grvCloseBtn').onclick = async () => {
      try { await apiJSON(`/grievances/${g.id}/close`, 'POST', {}); viewGrievanceDetail(g.id); }
      catch (e) { toast(e.message, true); }
    };
  } else {
    box.innerHTML = '';
  }
}

/* ===================== ENVIRONMENTAL MONITORING ===================== */
const ENV_CATEGORIES = ['Air Quality', 'Water Monitoring', 'Dust Monitoring', 'Waste Management', 'Environmental Compliance'];

async function viewEnvironmental(mineId) {
  setCrumb('Environment');
  const qs = mineId ? `?mine_id=${encodeURIComponent(mineId)}` : '';
  const [minesResp, d] = await Promise.all([
    ME.role !== 'worker' ? getMinesCached().catch(() => ({ mines: [] })) : Promise.resolve({ mines: [] }),
    api('/environmental' + qs),
  ]);
  const mines = minesResp.mines || [];
  const filterHTML = mineFilterHTML(mines, mineId, 'viewEnvironmental');
  const canRecord = ['worker', 'inspector', 'manager'].includes(ME.role);

  setContent(`
    <div style="display:flex;justify-content:space-between;align-items:center;">
      <div><h1 class="page-title">Environmental Monitoring</h1><p class="page-sub">Field-recorded air, water, dust and waste observations.</p></div>
      ${canRecord ? `<button class="btn btn-primary" id="newEnvBtn">+ Record Observation</button>` : ''}
    </div>
    ${filterHTML}
    <div class="card">
      <div class="table-wrap">
        <table>
          <thead><tr><th class="col-id">Code</th><th>Category</th><th>Parameter</th><th class="col-name">Mine</th><th class="col-name">Recorded By</th><th class="col-status">Assessment</th></tr></thead>
          <tbody>
            ${d.observations.length ? d.observations.map(o => `
              <tr class="row-click" onclick="location.hash='#/environment/${o.id}'">
                <td><b>${esc(o.code)}</b></td>
                <td>${esc(o.category)}</td>
                <td>${o.parameter ? esc(o.parameter) + (o.value != null ? `: ${o.value}${o.unit ? ' ' + esc(o.unit) : ''}` : '') : '—'}</td>
                <td>${esc(o.mine_name || '—')}</td>
                <td>${esc(o.recorded_by_name || '—')}</td>
                <td>${o.within_limits === true ? '<span class="badge badge-low">Within Limits</span>' : o.within_limits === false ? '<span class="badge badge-high">Breach</span>' : '<span class="badge badge-medium">Not Assessed</span>'}</td>
              </tr>`).join('') : `<tr><td colspan="6" class="empty">No environmental observations recorded yet.</td></tr>`}
          </tbody>
        </table>
      </div>
    </div>
  `);

  const btn = document.getElementById('newEnvBtn');
  if (btn) btn.onclick = showRecordObservationForm;
}

async function showRecordObservationForm() {
  setCrumb('Record Observation');
  let complianceOptions = '';
  if (ME.role !== 'worker') {
    try {
      const c = await api('/compliance');
      const envReqs = c.requirements.filter(r => r.category === 'Environmental' || r.category === 'Environment');
      if (envReqs.length) {
        complianceOptions = `
          <div class="field">
            <label>Link to compliance requirement (optional)</label>
            <select id="envCompliance"><option value="">— None —</option>${envReqs.map(r => `<option value="${r.id}">${esc(r.title)}</option>`).join('')}</select>
          </div>`;
      }
    } catch (e) {}
  }

  setContent(`
    <h1 class="page-title">Record Environmental Observation</h1>
    <p class="page-sub">Field measurement or observation with evidence and GPS.</p>
    <div class="card card-pad" style="max-width:640px;">
      <form id="envForm">
        <div class="field">
          <label>Category</label>
          <div class="option-grid" id="envCatGrid">
            ${ENV_CATEGORIES.map(c => `<div class="opt" data-cat="${c}">${c}</div>`).join('')}
          </div>
        </div>
        <div class="form-row">
          <div class="field"><label>Parameter (optional)</label><input type="text" id="envParameter" placeholder="e.g. PM10, pH, Noise Level"></div>
          <div class="field"><label>Value</label><input type="number" step="any" id="envValue"></div>
          <div class="field"><label>Unit</label><input type="text" id="envUnit" placeholder="e.g. µg/m³, dB"></div>
        </div>
        <div class="field">
          <label>Observation notes</label>
          <textarea id="envNotes" rows="3" placeholder="What was observed?"></textarea>
        </div>
        ${complianceOptions}
        <div class="field">
          <label>Add evidence (optional)</label>
          <div class="upload-box" id="envUploadBox"><i data-lucide="camera" width="13" height="13" style="vertical-align:-2px;"></i> Tap to attach a photo/video</div>
          <input type="file" id="envFileInput" accept="image/*,video/*" capture="environment" class="hidden">
        </div>
        <div class="field">
          <label>Location capture</label>
          <div class="gps-box" id="envGpsBox"><i data-lucide="map-pin" width="13" height="13" style="vertical-align:-2px;"></i> Capturing device location...</div>
        </div>
        <button type="submit" class="btn btn-primary btn-block" id="envSubmitBtn">Submit Observation</button>
      </form>
    </div>
  `);

  document.querySelectorAll('#envCatGrid .opt').forEach(el => el.onclick = () => {
    document.querySelectorAll('#envCatGrid .opt').forEach(o => o.classList.remove('selected'));
    el.classList.add('selected');
  });

  const uploadBox = document.getElementById('envUploadBox');
  const fileInput = document.getElementById('envFileInput');
  uploadBox.onclick = () => fileInput.click();
  fileInput.onchange = () => { if (fileInput.files[0]) { uploadBox.innerHTML = '<i data-lucide="check" width="13" height="13" style="vertical-align:-2px;"></i> ' + esc(fileInput.files[0].name); uploadBox.classList.add('has-file'); } };

  let coords = null;
  setupFormLocationCapture('envGpsBox', 'envLocationText', (c) => { coords = c; });

  document.getElementById('envForm').onsubmit = async (e) => {
    e.preventDefault();
    const cat = document.querySelector('#envCatGrid .opt.selected');
    if (!cat) return toast('Please select a category', true);
    if (!requireValidLocation(coords)) return;
    const btn = document.getElementById('envSubmitBtn');
    btn.disabled = true; btn.textContent = 'Submitting...';

    const fd = new FormData();
    fd.append('category', cat.dataset.cat);
    fd.append('parameter', document.getElementById('envParameter').value);
    fd.append('value', document.getElementById('envValue').value);
    fd.append('unit', document.getElementById('envUnit').value);
    fd.append('notes', document.getElementById('envNotes').value);
    const compSel = document.getElementById('envCompliance');
    if (compSel && compSel.value) fd.append('compliance_requirement_id', compSel.value);
    fd.append('captured_at', new Date().toISOString());
    fd.append('latitude', coords.lat); fd.append('longitude', coords.lng);
    if (fileInput.files[0]) fd.append('evidence', fileInput.files[0]);

    try {
      const res = await fetch('/api/environmental', { method: 'POST', body: fd, credentials: 'same-origin' });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error);
      toast(`Observation ${data.observation.code} recorded`);
      location.hash = `#/environment/${data.observation.id}`;
    } catch (e2) { toast(e2.message, true); btn.disabled = false; btn.textContent = 'Submit Observation'; }
  };
}

async function viewEnvironmentalDetail(id) {
  setCrumb('Observation Details');
  setContent(`<div class="empty">Loading...</div>`);
  let o;
  try { ({ observation: o } = await api(`/environmental/${id}`)); }
  catch (e) { setContent(`<div class="empty">Couldn't load this observation — ${esc(e.message)}.</div>`); return; }

  setContent(`
    <h1 class="page-title">${esc(o.code)}</h1>
    <p class="page-sub">${esc(o.category)} &middot; ${esc(o.mine_name || '')} &middot; recorded by ${esc(o.recorded_by_name || '—')}</p>
    <div class="grid grid-2">
      <div class="card card-pad">
        ${o.parameter ? `<p style="margin:0 0 4px;"><b>${esc(o.parameter)}</b>${o.value != null ? `: ${o.value}${o.unit ? ' ' + esc(o.unit) : ''}` : ''}</p>` : ''}
        ${o.notes ? `<p style="white-space:pre-wrap;">${esc(o.notes)}</p>` : ''}
        ${o.evidence_path ? renderEvidence(o.evidence_path) : ''}
        ${o.latitude ? `<p class="text-muted" style="font-size:12px;margin-top:10px;"><i data-lucide="map-pin" width="13" height="13" style="vertical-align:-2px;"></i> ${o.latitude.toFixed(4)}, ${o.longitude.toFixed(4)} &middot; ${fmtDateTime(o.captured_at)}</p>` : ''}
        ${o.compliance_requirement_title ? `<p style="margin-top:10px;font-size:13px;">Linked compliance requirement: <span class="link" onclick="location.hash='#/compliance'">${esc(o.compliance_requirement_title)}</span></p>` : ''}
        ${o.inspection_code ? `<p style="font-size:13px;">Linked inspection: <span class="link" onclick="location.hash='#/inspections'">${esc(o.inspection_code)}</span></p>` : ''}
        <div id="envActionBox" style="margin-top:20px;"></div>
      </div>
      <div class="card card-pad">
        <h3 style="margin:0 0 12px;font-size:15px;">Assessment</h3>
        <div style="display:flex;justify-content:space-between;font-size:13.5px;margin-bottom:8px;">
          <span class="text-muted">Status</span>
          ${o.within_limits === true ? '<span class="badge badge-low">Within Limits</span>' : o.within_limits === false ? '<span class="badge badge-high">Breach</span>' : '<span class="badge badge-medium">Not Assessed</span>'}
        </div>
        ${o.assessed_by_name ? `<div style="display:flex;justify-content:space-between;font-size:13.5px;"><span class="text-muted">Assessed by</span><b>${esc(o.assessed_by_name)}</b></div>` : ''}
      </div>
    </div>
  `);

  const box = document.getElementById('envActionBox');
  if ((ME.role === 'manager' || ME.role === 'inspector' || ME.role === 'admin')) {
    box.innerHTML = `
      <label style="font-size:12.5px;font-weight:600;color:var(--paper-dim);">Assess against applicable limit</label>
      <div style="display:flex;gap:10px;margin-top:8px;">
        <button class="btn btn-outline" id="envWithinBtn" style="flex:1;">Within Limits</button>
        <button class="btn btn-outline" id="envBreachBtn" style="flex:1;">Breach</button>
      </div>`;
    document.getElementById('envWithinBtn').onclick = async () => {
      try { await apiJSON(`/environmental/${o.id}/assess`, 'POST', { within_limits: true }); viewEnvironmentalDetail(o.id); }
      catch (e) { toast(e.message, true); }
    };
    document.getElementById('envBreachBtn').onclick = async () => {
      try { await apiJSON(`/environmental/${o.id}/assess`, 'POST', { within_limits: false }); viewEnvironmentalDetail(o.id); }
      catch (e) { toast(e.message, true); }
    };
  }
}

/* ===================== DIGITAL APPROVALS ===================== */
const ENTITY_LINK = {
  compliance: () => '#/compliance',
  corrective_action: (id) => `#/issues/${id}`,
  inspection: (id) => `#/inspections/${id}`,
  grievance: (id) => `#/grievances/${id}`,
  report: () => '#/reports',
};
const ENTITY_LABEL = {
  compliance: 'Compliance submission', corrective_action: 'Corrective action', inspection: 'Inspection', grievance: 'Grievance', report: 'Report',
};

async function viewApprovals(status) {
  setCrumb('Approvals');
  status = status === undefined ? 'PENDING' : status;
  const qs = status ? `?status=${status}` : '';
  const d = await api('/approvals' + qs);
  const canDecide = ['manager', 'head_office', 'admin'].includes(ME.role);
  const statusBadge = { PENDING: 'badge-medium', APPROVED: 'badge-CLOSED', REJECTED: 'badge-high', REWORK_REQUIRED: 'badge-medium' };

  setContent(`
    <h1 class="page-title">Digital Approvals</h1>
    <p class="page-sub">Explicit approval records — every decision here is backend-enforced and audited, never a frontend-only status change.</p>
    <div class="mb-16">
      <select id="apprStatusSelect">
        <option value="PENDING" ${status==='PENDING'?'selected':''}>Pending</option>
        <option value="APPROVED" ${status==='APPROVED'?'selected':''}>Approved</option>
        <option value="REJECTED" ${status==='REJECTED'?'selected':''}>Rejected</option>
        <option value="REWORK_REQUIRED" ${status==='REWORK_REQUIRED'?'selected':''}>Rework Required</option>
        <option value="" ${status===''?'selected':''}>All</option>
      </select>
    </div>
    <div class="card">
      <table>
        <thead><tr><th>Reference</th><th>Mine</th><th>Requested By</th><th>Approver Role</th><th>Status</th><th>Decision</th>${canDecide ? '<th></th>' : ''}</tr></thead>
        <tbody>
          ${d.approvals.length ? d.approvals.map(a => `
            <tr>
              <td><span class="link" onclick="location.hash='${(ENTITY_LINK[a.entity_type] || (() => '#'))(a.entity_id)}'">${esc(ENTITY_LABEL[a.entity_type] || a.entity_type)} #${a.entity_id}</span></td>
              <td>${esc(a.mine_name || '—')}</td>
              <td>${esc(a.requested_by_name || '—')}</td>
              <td>${esc(a.approver_role || 'manager')}</td>
              <td><span class="badge ${statusBadge[a.status] || 'badge-medium'}">${esc(a.status.replace('_',' '))}</span></td>
              <td class="text-muted" style="font-size:12.5px;">${esc(a.decision_comment || a.comment || '—')}</td>
              ${canDecide ? `<td>${a.status === 'PENDING' && (!a.approver_role || a.approver_role === ME.role || ME.role === 'admin') ? `
                <span class="link" onclick="decideApproval(${a.id}, 'APPROVED')" style="margin-right:10px;">Approve</span>
                <span class="link" onclick="decideApproval(${a.id}, 'REJECTED')" style="margin-right:10px;">Reject</span>
                <span class="link" onclick="decideApproval(${a.id}, 'REWORK_REQUIRED')">Rework</span>` : ''}</td>` : ''}
            </tr>`).join('') : `<tr><td colspan="7" class="empty">No approvals in this status.</td></tr>`}
        </tbody>
      </table>
    </div>
  `);
  document.getElementById('apprStatusSelect').onchange = (e) => viewApprovals(e.target.value);
}

async function decideApproval(id, decision) {
  let comment = '';
  if (decision !== 'APPROVED') {
    comment = prompt(decision === 'REJECTED' ? 'Reason for rejection?' : 'What needs rework?') || '';
    if (!comment) return;
  }
  try {
    await apiJSON(`/approvals/${id}/decide`, 'POST', { decision, comment });
    toast(`Marked ${decision.replace('_', ' ').toLowerCase()}`);
    viewApprovals('PENDING');
  } catch (e) { toast(e.message, true); }
}

/* ===================== CONTRACTOR DETAIL ===================== */
async function viewContractorDetail(id) {
  setCrumb('Contractor Details');
  setContent(`<div class="empty">Loading...</div>`);
  let c;
  try { ({ contractor: c } = await api(`/contractors/${id}`)); }
  catch (e) { setContent(`<div class="empty">Couldn't load this contractor — ${esc(e.message)}.</div>`); return; }

  setContent(`
    <h1 class="page-title">${esc(c.company_name)}</h1>
    <p class="page-sub">Contract ${esc(c.contract_code)} &middot; ${esc(c.mine_name || '')} &middot; ${fmtDate(c.start_date)} – ${c.end_date ? fmtDate(c.end_date) : 'Ongoing'}</p>
    <div class="grid grid-4 mb-16">
      <div class="card stat"><div class="icon icon-ok"><i data-lucide="check" width="20" height="20" style="vertical-align:-2px;"></i></div><div><div class="label">Compliance</div><div class="num" style="font-size:18px;">${esc(c.compliance_status)}</div></div></div>
      <div class="card stat"><div class="icon icon-blue"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg></div><div><div class="label">Workers</div><div class="num">${c.workers.length}</div></div></div>
      <div class="card stat"><div class="icon icon-crit"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg></div><div><div class="label">Open Issues</div><div class="num">${c.open_issues.length}</div></div></div>
      <div class="card stat"><div class="icon icon-warn"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg></div><div><div class="label">Documents</div><div class="num">${c.documents.length}</div></div></div>
    </div>

    <div class="grid grid-2">
      <div>
        <div class="card mb-16">
          <div class="card-head"><h3>Linked Workers</h3></div>
          <table>
            <thead><tr><th>Employee</th><th>Role</th><th>Today's Attendance</th></tr></thead>
            <tbody>
              ${c.workers.length ? c.workers.map(w => `<tr><td><b>${esc(w.employee_id)}</b> · ${esc(w.name)}</td><td>${esc(ROLE_LABEL[w.role] || w.role)}</td><td><span class="badge ${w.attendance_today === 'Present' ? 'badge-CLOSED' : 'badge-medium'}">${esc(w.attendance_today)}</span></td></tr>`).join('') : `<tr><td colspan="3" class="empty">No employee-registry workers linked to this contractor yet.</td></tr>`}
            </tbody>
          </table>
        </div>
        <div class="card">
          <div class="card-head"><h3>Open Issues Traced to This Contractor</h3></div>
          <table>
            <thead><tr><th>Issue</th><th>Category</th><th>Severity</th><th>Status</th></tr></thead>
            <tbody>
              ${c.open_issues.length ? c.open_issues.map(i => `<tr class="row-click" onclick="location.hash='#/issues/${i.id}'"><td><b>${i.code}</b></td><td>${esc(i.category)}</td><td><span class="badge ${sevClass(i.severity)}">${i.severity}</span></td><td><span class="badge badge-${i.status}">${i.status.replace('_',' ')}</span></td></tr>`).join('') : `<tr><td colspan="4" class="empty">No open issues traced to this contractor.</td></tr>`}
            </tbody>
          </table>
        </div>
      </div>
      <div class="card card-pad">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
          <h3 style="margin:0;font-size:15px;">Compliance Documents</h3>
          ${ME.role === 'manager' ? `<span class="link" onclick="showUploadContractorDoc(${c.id})">+ Upload</span>` : ''}
        </div>
        ${c.documents.length ? c.documents.map(d => `
          <div style="padding:10px 0;border-bottom:1px solid var(--line);">
            <b style="font-size:13px;">${esc(d.doc_type)}</b>
            <div class="text-muted" style="font-size:12px;">Uploaded by ${esc(d.uploaded_by_name || '—')} on ${fmtDate(d.uploaded_at)}</div>
            ${d.expiry_date ? `<div class="text-muted" style="font-size:12px;">Expires ${fmtDate(d.expiry_date)}</div>` : ''}
            ${evidenceUrl(d.file_path) ? `<a class="link" href="${evidenceUrl(d.file_path)}" target="_blank">View file</a>` : `<span class="text-muted" style="font-size:12px;">Evidence unavailable</span>`}
          </div>`).join('') : `<div class="empty">No compliance documents uploaded yet.</div>`}
        <div id="contractorDocFormHolder"></div>
      </div>
    </div>
  `);
}

function showUploadContractorDoc(contractorId) {
  document.getElementById('contractorDocFormHolder').innerHTML = `
    <div class="mb-16" style="margin-top:14px;padding-top:14px;border-top:1px solid var(--line);">
      <div class="field"><label>Document Type</label><input id="cdocType" placeholder="e.g. Safety Training Certificate"></div>
      <div class="field"><label>Expiry Date (optional)</label><input type="date" id="cdocExpiry"></div>
      <div class="field"><label>File</label><input type="file" id="cdocFile"></div>
      <button class="btn btn-primary btn-block" id="cdocSubmitBtn">Upload</button>
    </div>`;
  document.getElementById('cdocSubmitBtn').onclick = async () => {
    const file = document.getElementById('cdocFile').files[0];
    const docType = document.getElementById('cdocType').value.trim();
    if (!docType || !file) return toast('Document type and file are required', true);
    const fd = new FormData();
    fd.append('doc_type', docType);
    fd.append('document', file);
    const expiry = document.getElementById('cdocExpiry').value;
    if (expiry) fd.append('expiry_date', expiry);
    try {
      const res = await fetch(`/api/contractors/${contractorId}/documents`, { method: 'POST', body: fd, credentials: 'same-origin' });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error);
      toast('Document uploaded');
      viewContractorDetail(contractorId);
    } catch (e) { toast(e.message, true); }
  };
}

/* ===================== STATUTORY / GOVERNANCE REPORTS ===================== */
const REPORT_DEFS = {
  compliance: { label: 'Compliance Report', endpoint: 'compliance', rows: 'requirements', cols: [['title','Requirement'],['category','Category'],['due_date','Due Date'],['status','Status']] },
  inspections: { label: 'Inspection Report', endpoint: 'inspections', rows: 'inspections', cols: [['code','Inspection'],['inspector_name','Inspector'],['location_text','Location'],['status','Status'],['inspection_date','Date']] },
  violations: { label: 'Safety / Violation Report', endpoint: 'violations', rows: 'issues', cols: [['code','Issue'],['category','Category'],['severity','Severity'],['status','Status'],['corrective_action_status','Corrective Action']] },
  environmental: { label: 'Environmental Monitoring Report', endpoint: 'environmental', rows: 'observations', cols: [['code','Observation'],['category','Category'],['parameter','Parameter'],['value','Value'],['within_limits','Within Limits']] },
  attendance: { label: 'Workforce Attendance Report', endpoint: 'attendance', rows: 'records', cols: [['employee_id','Employee'],['employee_name','Name'],['department','Department'],['date','Date'],['status','Status']] },
  contractors: { label: 'Contractor Compliance Report', endpoint: 'contractors', rows: 'contractors', cols: [['company_name','Contractor'],['contract_code','Contract'],['compliance_status','Compliance'],['document_count','Documents'],['open_issues','Open Issues']] },
  production: { label: 'Production Report', endpoint: 'production', rows: 'records', cols: [['date','Date'],['target_tonnes','Target'],['actual_tonnes','Actual']] },
  governance_summary: { label: 'Governance Summary', endpoint: 'governance_summary', rows: null, cols: [] },
};

async function viewReports(reportType, mineId, start, end) {
  setCrumb('Reports');
  reportType = reportType || 'compliance';
  let mines = [];
  try { mines = (await getMinesCached()).mines; } catch (e) {}

  setContent(`
    <h1 class="page-title">Statutory &amp; Governance Reports</h1>
    <p class="page-sub">Generated from live database records for the selected mine and period — never fabricated statistics.</p>
    <div class="card card-pad mb-16" style="display:flex;gap:12px;flex-wrap:wrap;align-items:end;">
      <div class="field" style="margin:0;"><label>Report</label>
        <select id="repType">${Object.entries(REPORT_DEFS).map(([k, v]) => `<option value="${k}" ${k===reportType?'selected':''}>${v.label}</option>`).join('')}</select>
      </div>
      ${mines.length > 1 ? `<div class="field" style="margin:0;"><label>Mine</label><select id="repMine"><option value="">All accessible mines</option>${mines.map(m => `<option value="${m.id}" ${mineId==m.id?'selected':''}>${esc(m.name)}</option>`).join('')}</select></div>` : ''}
      <div class="field" style="margin:0;"><label>From</label><input type="date" id="repStart" value="${start || ''}"></div>
      <div class="field" style="margin:0;"><label>To</label><input type="date" id="repEnd" value="${end || ''}"></div>
      <button class="btn btn-primary" id="repGenBtn">Generate</button>
    </div>
    <div id="repResultHolder"></div>
  `);

  document.getElementById('repGenBtn').onclick = () => {
    const t = document.getElementById('repType').value;
    const m = document.getElementById('repMine') ? document.getElementById('repMine').value : '';
    generateReport(t, m, document.getElementById('repStart').value, document.getElementById('repEnd').value);
  };
  generateReport(reportType, mineId || '', start, end);
}

async function generateReport(type, mineId, start, end) {
  const holder = document.getElementById('repResultHolder');
  holder.innerHTML = `<div class="empty">Generating report...</div>`;
  const def = REPORT_DEFS[type];
  const params = new URLSearchParams();
  if (mineId) params.set('mine_id', mineId);
  if (start) params.set('start', start);
  if (end) params.set('end', end);
  let d;
  try { d = await api(`/reports/${def.endpoint}?${params.toString()}`); }
  catch (e) { holder.innerHTML = `<div class="empty">Couldn't generate report — ${esc(e.message)}.</div>`; return; }

  const summaryRow = d.summary ? `
    <div class="grid" style="grid-template-columns:repeat(${Object.keys(d.summary).length},1fr);gap:12px;" class="mb-16">
      ${Object.entries(d.summary).map(([k, v]) => `<div class="card card-pad" style="text-align:center;"><div class="text-muted" style="font-size:11px;text-transform:uppercase;">${esc(k.replace(/_/g,' '))}</div><div style="font-size:22px;font-weight:700;">${v === null ? '—' : v}</div></div>`).join('')}
    </div>` : '';

  if (type === 'governance_summary') {
    holder.innerHTML = `
      <p class="text-muted mb-16">Mine: ${esc(d.meta.mine_name)} &middot; Period: ${d.meta.period_start} to ${d.meta.period_end} &middot; Generated ${fmtDateTime(d.meta.generated_at)} by ${esc(d.meta.generated_by)}</p>
      <div class="grid grid-4">
        <div class="card card-pad"><h3 style="margin:0 0 8px;font-size:14px;">Issues</h3><p>Total: ${d.issues.total} &middot; Open: ${d.issues.open} &middot; High severity: ${d.issues.high_severity}</p></div>
        <div class="card card-pad"><h3 style="margin:0 0 8px;font-size:14px;">Inspections</h3><p>Total: ${d.inspections.total} &middot; Verified: ${d.inspections.verified}</p></div>
        <div class="card card-pad"><h3 style="margin:0 0 8px;font-size:14px;">Compliance</h3><p>Total: ${d.compliance.total} &middot; Compliant: ${d.compliance.compliant} &middot; Overdue: ${d.compliance.overdue}</p></div>
        <div class="card card-pad"><h3 style="margin:0 0 8px;font-size:14px;">Environmental</h3><p>Total: ${d.environmental.total} &middot; Breaches: ${d.environmental.breaches}</p></div>
      </div>`;
    return;
  }

  const rows = d[def.rows] || [];
  holder.innerHTML = `
    <p class="text-muted mb-16">Mine: ${esc(d.meta.mine_name)} &middot; Period: ${d.meta.period_start} to ${d.meta.period_end} &middot; Generated ${fmtDateTime(d.meta.generated_at)} by ${esc(d.meta.generated_by)}</p>
    ${summaryRow}
    <div class="card">
      <table>
        <thead><tr>${def.cols.map(([, label]) => `<th>${label}</th>`).join('')}</tr></thead>
        <tbody>
          ${rows.length ? rows.map(r => `<tr>${def.cols.map(([key]) => `<td>${esc(String(r[key] === null || r[key] === undefined ? '—' : r[key]))}</td>`).join('')}</tr>`).join('') : `<tr><td colspan="${def.cols.length}" class="empty">No records in this period.</td></tr>`}
        </tbody>
      </table>
    </div>
    <p class="text-muted" style="font-size:11.5px;margin-top:10px;">Print or use your browser's "Save as PDF" to export this report.</p>
  `;
}

