// LaneSure General Insurance Portal — Interactive Landing, Verified Sign-In,
// Enterprise Customer / Executive / Manager Dashboards & Audited Claim Dossier.
// Every dynamic DOM node uses createElement + textContent (zero untrusted innerHTML).

import { createPortalChatbot } from './chatbot.mjs?v=20261219h';

const ROLE_LABELS = {
  customer: 'Policyholder',
  claims_executive: 'Claims Executive',
  claims_manager: 'Claims Manager',
  head_of_claims: 'Head of Claims',
  surveyor: 'Surveyor',
};

const WORKSPACE_LABELS = {
  customer: 'Customer Portal',
  claims_executive: 'Executive Desk',
  claims_manager: 'Manager Command',
};

const ADDON_NAMES = {
  ZD: 'Nil Depreciation',
  CON: 'Consumables',
  EP: 'Engine Protect',
};

const LIFECYCLE_STAGES = ['intimated', 'surveyed', 'assessed', 'approved', 'settled'];
const PIPELINE_ORDER = ['settled', 'approved', 'assessed', 'referred', 'surveyed', 'intimated', 'rejected'];
const PAYOUT_ELIGIBLE_STATUSES = new Set(['assessed', 'approved', 'settled']);

// Landing page illustration only. The authenticated payout calculation stays on the server.
const SPECIMENS = {
  payout: {
    title: 'Example repair claim',
    tag: 'Swift · 1,197 cc · 43 months old',
    columns: ['Repair item', 'Billed', 'Covered'],
    rows: [
      ['Front door', '₹18,000', '₹13,500', 'Metal · 25% depreciation'],
      ['Front bumper', '₹6,000', '₹3,600', 'Plastic · 40% depreciation'],
      ['Windscreen', '₹5,000', '₹5,000', 'Glass · No depreciation'],
      ['Labour', '₹5,500', '₹5,500', 'No depreciation'],
      ['Repair subtotal', '₹34,500', '₹27,600'],
      ['Compulsory deductible', null, '−₹1,500'],
      ['Voluntary deductible', null, '−₹2,500'],
    ],
    total: ['Example payout', '₹23,600'],
    source: 'Private Car Policy v4 · Clause C8 and Schedules A & B',
  },
  wording: {
    title: 'Which rules apply?',
    tag: 'Own-damage claims',
    columns: ['Policy start date', 'Wording', 'Report within'],
    rows: [
      ['1 Apr 2025 – 30 Sep 2026', 'v3', '7 days'],
      ['1 Oct – 14 Dec 2026', 'v4', '48 hours'],
      ['From 15 Dec 2026', 'v5', '48 hours'],
    ],
    total: ['What sets the wording?', 'Policy start date'],
    source: 'Private Car Policy v3, v4 and v5 · Clauses A1, A2 and F1. A later change in wording does not change an existing policy.',
  },
  privacy: {
    title: 'Who can see your claim?',
    tag: 'Access by role',
    columns: ['Role', 'Access'],
    rows: [
      ['Policyholder', 'Own policies, claims and complaints'],
      ['Other customers', 'No access to your records'],
      ['Claims executive', 'Claim details with masked contact information'],
      ['Claims manager', 'Full contact details, referrals and fraud flags'],
    ],
    total: ['ARIA access', 'Read only'],
    source: 'Claims Desk SOP · Section 2 covers access to contact details. ARIA cannot approve claims or change records.',
  },
};

function claimAskConfig(claim, isCustomer) {
  const st = String(claim?.status || '').toLowerCase();
  const cno = claim?.claim_no || '';
  if (PAYOUT_ELIGIBLE_STATUSES.has(st)) {
    return {
      label: 'Verify Payout',
      shortLabel: 'Payout',
      question: isCustomer
        ? `How much will LaneSure pay on my claim ${cno}?`
        : `Work out the payable amount on claim ${cno} under the policy terms.`,
    };
  }
  return {
    label: 'Check Status',
    shortLabel: 'Status',
    question: isCustomer
      ? `What is the status of my claim ${cno}?`
      : `What is the status of claim ${cno}?`,
  };
}

const el = (tag, cls = '', text = null) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== null) n.textContent = text;
  return n;
};

const fmtINR = (val) => {
  if (val === null || val === undefined || val === '') return '—';
  const n = Number(val);
  if (!Number.isFinite(n)) return String(val);
  return new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 }).format(n);
};

const fmtCompactINR = (val) => {
  const n = Number(val);
  if (!Number.isFinite(n)) return '—';
  if (n >= 10000000) return `₹${(n / 10000000).toFixed(2)} Cr`;
  if (n >= 100000) return `₹${(n / 100000).toFixed(2)} L`;
  return fmtINR(n);
};

const fmtNum = (val) => {
  const n = Number(val);
  return Number.isFinite(n) ? new Intl.NumberFormat('en-IN').format(n) : '—';
};

const fmtCause = (c) => String(c || '').replace(/_/g, ' ');

const initials = (name) => {
  const parts = String(name || 'LS').trim().split(/\s+/).filter(Boolean);
  return parts.length >= 2 ? (parts[0][0] + parts[parts.length - 1][0]).toUpperCase() : parts[0].slice(0, 2).toUpperCase();
};

const ICON_PATHS = {
  home: 'M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z',
  shield: 'M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z',
  file: 'M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z M14 2v6h6',
  alert: 'M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z M12 9v4 M12 17h.01',
  wrench: 'M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z',
  users: 'M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2 M9 7a4 4 0 1 0 0-8 4 4 0 0 0 0 8 M23 21v-2a4 4 0 0 0-3-3.87 M16 3.13a4 4 0 0 1 0 7.75',
  chat: 'M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z',
  phone: 'M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.127.96.361 1.903.7 2.81a2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.907.339 1.85.573 2.81.7A2 2 0 0 1 22 16.92z',
  search: 'M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16z M21 21l-4.35-4.35',
  clock: 'M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z M12 6v6l4 2',
  mail: 'M4 4h16c1.1 0 2 .9 2 2v12c0 1.1-.9 2-2 2H4c-1.1 0-2-.9-2-2V6c0-1.1.9-2 2-2z M22 6l-10 7L2 6',
  pin: 'M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z',
  receipt: 'M4 2v20l2-1 2 1 2-1 2 1 2-1 2 1 2-1 2 1V2l-2 1-2-1-2 1-2-1-2 1-2-1-2 1-2-1z M8 7h8 M8 11h8 M8 15h5',
  activity: 'M22 12h-4l-3 9L9 3l-3 9H2',
  terminal: 'M4 17l6-6-6-6 M12 19h8',
};

function svgIcon(name, cls = 'ic-sm') {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('class', cls);
  for (const d of (ICON_PATHS[name] || ICON_PATHS.file).split(' M')) {
    const path = document.createElementNS(ns, 'path');
    path.setAttribute('d', d.startsWith('M') ? d : `M${d}`);
    svg.append(path);
  }
  return svg;
}

// --- Theme ------------------------------------------------------------------------------------------------

const THEMES = ['auto', 'light', 'dark'];
function initTheme() {
  let saved = 'auto';
  try { saved = localStorage.getItem('lanesure_theme') || 'auto'; } catch { /* ignore */ }
  applyTheme(THEMES.includes(saved) ? saved : 'auto');
  document.querySelectorAll('.theme-toggle').forEach((btn) => {
    btn.addEventListener('click', () => {
      const cur = document.documentElement.dataset.theme || 'auto';
      const next = THEMES[(THEMES.indexOf(cur) + 1) % THEMES.length];
      applyTheme(next);
      try { localStorage.setItem('lanesure_theme', next); } catch { /* ignore */ }
    });
  });
}

function applyTheme(mode) {
  if (mode === 'auto') delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = mode;
}

// --- Modern Web Guidance: Validation ARIA sync & :user-invalid fallback -----------------------------------

function initFormValidation(form, announcer) {
  const dirty = new WeakMap();
  const flagged = new WeakSet();
  const announced = new WeakSet();
  let timer;
  const supportsUserInvalid = CSS.supports?.('selector(:user-invalid)') ?? false;

  const linkError = (field, shown) => {
    const errId = field.dataset.error;
    if (!errId) return;
    const ids = (field.getAttribute('aria-describedby') || '').split(/\s+/).filter((id) => id && id !== errId);
    if (shown) ids.push(errId);
    if (ids.length) field.setAttribute('aria-describedby', ids.join(' '));
    else field.removeAttribute('aria-describedby');
  };

  const announce = (field) => {
    const errNode = document.getElementById(field.dataset.error || '');
    if (!errNode || !announcer) return;
    clearTimeout(timer);
    announcer.textContent = '';
    timer = setTimeout(() => { announcer.textContent = errNode.textContent.trim(); }, 350);
  };

  const sync = (field, shouldAnnounce = false) => {
    if (!field.matches?.('input, select, textarea')) return;
    const invalid = supportsUserInvalid
      ? field.matches(':user-invalid')
      : Boolean(dirty.get(field)?.blurred && !field.validity.valid);
    if (!supportsUserInvalid && dirty.get(field)?.blurred) {
      field.classList.toggle('user-invalid-fallback', !field.validity.valid);
      field.classList.toggle('user-valid-fallback', field.validity.valid);
    }
    if (invalid) {
      if (shouldAnnounce && !announced.has(field)) {
        announce(field);
        announced.add(field);
      }
      field.setAttribute('aria-invalid', 'true');
      linkError(field, true);
      flagged.add(field);
    } else if (flagged.has(field) || field.getAttribute('aria-invalid') !== 'true') {
      field.setAttribute('aria-invalid', 'false');
      linkError(field, false);
      flagged.delete(field);
      announced.delete(field);
    }
  };

  form.querySelectorAll('input, select, textarea').forEach((f) => f.setAttribute('aria-invalid', 'false'));
  form.addEventListener('input', (e) => {
    const st = dirty.get(e.target) || { interacted: false, blurred: false };
    st.interacted = true;
    dirty.set(e.target, st);
    sync(e.target, false);
  });
  form.addEventListener('blur', (e) => {
    const st = dirty.get(e.target) || { interacted: false, blurred: false };
    st.blurred = true;
    dirty.set(e.target, st);
    sync(e.target, true);
  }, true);
  form.addEventListener('invalid', (e) => {
    dirty.set(e.target, { interacted: true, blurred: true });
    announced.add(e.target);
    sync(e.target, false);
  }, true);
}

// --- Native <dialog> light-dismiss fallback ---------------------------------------------------------------

function initDialogFallback(dialog) {
  dialog.addEventListener('close', () => { dialog.returnValue = ''; });
  if (!('closedBy' in HTMLDialogElement.prototype)) {
    const outside = (e) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    let downOutside = false;
    dialog.addEventListener('pointerdown', (e) => { downOutside = outside(e); });
    dialog.addEventListener('pointerup', (e) => { if (downOutside && outside(e)) dialog.close(); });
  }
}

// --- State & DOM Refs -------------------------------------------------------------------------------------

const views = {
  landing: document.getElementById('view-landing'),
  login: document.getElementById('view-login'),
  app: document.getElementById('view-app'),
};

const announcer = document.getElementById('a11y-announcer');
const loginForm = document.getElementById('login-form');
const loginInput = document.getElementById('login-identifier');
const loginPassword = document.getElementById('login-password');
const loginLabel = document.getElementById('login-id-label');
const loginHint = document.getElementById('login-id-hint');
const loginSubmit = document.getElementById('login-submit');
const loginServerError = document.getElementById('login-server-error');
const segCustomer = document.getElementById('seg-customer');
const segStaff = document.getElementById('seg-staff');
const demoListEl = document.getElementById('demo-account-list');

const tabSignin = document.getElementById('tab-signin');
const tabRegister = document.getElementById('tab-register');
const panelSignin = document.getElementById('panel-signin');
const panelRegister = document.getElementById('panel-register');
const registerForm = document.getElementById('register-form');
const regName = document.getElementById('reg-name');
const regEmail = document.getElementById('reg-email');
const regPassword = document.getElementById('reg-password');
const regCity = document.getElementById('reg-city');
const regPhone = document.getElementById('reg-phone');
const regPrefill = document.getElementById('reg-prefill');
const registerSubmit = document.getElementById('register-submit');
const registerServerError = document.getElementById('register-server-error');

const sidebar = document.getElementById('app-sidebar');
const sidebarNav = document.getElementById('sidebar-nav');
const workspaceBody = document.getElementById('workspace-body');
const topbarTitle = document.getElementById('topbar-title');
const topbarSub = document.getElementById('topbar-sub');
const topbarScopeBadge = document.getElementById('topbar-scope-badge');
const topbarAsOf = document.getElementById('topbar-as-of');

const claimDialog = document.getElementById('claim-dialog');
const claimDialogTitle = document.getElementById('claim-dialog-title');
const claimDialogBody = document.getElementById('claim-dialog-body');
const dialogAskBtn = document.getElementById('dialog-ask-btn');

const vehicleDialog = document.getElementById('vehicle-dialog');
const vehicleForm = document.getElementById('vehicle-form');
const vehicleSubmit = document.getElementById('vehicle-submit');
const vehicleServerError = document.getElementById('vehicle-server-error');

const raiseClaimDialog = document.getElementById('raise-claim-dialog');
const raiseClaimForm = document.getElementById('raise-claim-form');
const clmPolicySel = document.getElementById('clm-policy');
const clmLossDate = document.getElementById('clm-loss-date');
const clmCause = document.getElementById('clm-cause');
const clmCity = document.getElementById('clm-city');
const clmMode = document.getElementById('clm-mode');
const clmGarage = document.getElementById('clm-garage');
const clmEstimate = document.getElementById('clm-estimate');
const clmSummary = document.getElementById('clm-summary');
const clmRulePreview = document.getElementById('clm-rule-preview');
const raiseClaimError = document.getElementById('raise-claim-error');
const raiseClaimSubmit = document.getElementById('raise-claim-submit');

const traceDialog = document.getElementById('trace-dialog');
const traceDialogTitle = document.getElementById('trace-dialog-title');
const traceDialogBody = document.getElementById('trace-dialog-body');
const traceCopyBtn = document.getElementById('trace-copy-btn');

let activeUser = null;
let activeDashboard = null;
let activeNavApi = null;
let activeSectionCleanup = null;
let openAriaAfterLogin = false;
let dialogClaimNo = null;
let dialogClaimMeta = null;
let activeTraceRequestId = '';
let traceDialogSeq = 0;

function setSectionCleanup(fn) {
  if (typeof activeSectionCleanup === 'function') {
    try { activeSectionCleanup(); } catch { /* ignore */ }
  }
  activeSectionCleanup = typeof fn === 'function' ? fn : null;
}

const chatbot = createPortalChatbot({
  onOpenClaim: (claimNo) => openClaimDialog(claimNo),
  onOpenSupport: () => { if (activeNavApi) activeNavApi.selectSection('help'); },
  onRaiseClaim: () => openRaiseClaimDialog(),
});

function setAuthTab(tab) {
  const isReg = tab === 'register';
  tabSignin.setAttribute('aria-selected', String(!isReg));
  tabRegister.setAttribute('aria-selected', String(isReg));
  panelSignin.hidden = isReg;
  panelRegister.hidden = !isReg;
  loginServerError.hidden = true;
  registerServerError.hidden = true;
  if (isReg) regName.focus();
  else loginInput.focus();
}

function showView(name, { roleHint = null, authTab = 'signin' } = {}) {
  if (name === 'landing') openAriaAfterLogin = false;
  for (const [k, node] of Object.entries(views)) node.hidden = k !== name;
  window.scrollTo({ top: 0, behavior: 'instant' });
  if (name === 'login') {
    loginServerError.hidden = true;
    registerServerError.hidden = true;
    setLoginSegment(roleHint === 'staff' ? 'staff' : 'customer');
    setAuthTab(authTab);
  }
}

function setLoginSegment(mode) {
  const isStaff = mode === 'staff';
  segCustomer.setAttribute('aria-pressed', String(!isStaff));
  segStaff.setAttribute('aria-pressed', String(isStaff));
  loginLabel.textContent = isStaff ? 'Staff ID or LaneSure Email' : 'Customer ID or Registered Email';
  loginHint.textContent = isStaff
    ? 'Enter your Claims Desk Staff ID (ST-…) or @lanesure.example email'
    : 'Enter your Policyholder ID (CU-…) or registered email';
  loginInput.placeholder = isStaff ? 'ST-001 or name@lanesure.example' : 'CU-10001 or name@example.com';
}

// --- API Helper -------------------------------------------------------------------------------------------

async function apiJson(url, opts = {}) {
  const res = await fetch(url, {
    credentials: 'same-origin',
    cache: 'no-store',
    headers: { Accept: 'application/json', ...(opts.body ? { 'Content-Type': 'application/json' } : {}) },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.detail || `Request failed (${res.status})`);
    err.status = res.status;
    throw err;
  }
  return data;
}

// --- Landing Interactive Specimen & Overview --------------------------------------------------------------

function renderSpecimen(key) {
  const spec = SPECIMENS[key] || SPECIMENS.payout;
  document.getElementById('spec-head-title').textContent = spec.title;
  document.getElementById('spec-head-tag').textContent = spec.tag;
  const label = document.getElementById('spec-total-label');
  label.colSpan = spec.columns.length - 1;
  label.textContent = spec.total[0];
  document.getElementById('spec-total-val').textContent = spec.total[1];
  document.getElementById('spec-foot').textContent = spec.source;
  document.getElementById('claims-specimen').dataset.view = key;
  document.getElementById('spec-columns').replaceChildren(...spec.columns.map((name) => {
    const th = el('th', '', name);
    th.scope = 'col';
    return th;
  }));
  const body = document.getElementById('spec-rows');
  body.replaceChildren();
  for (const [name, middle, last, note] of spec.rows) {
    const row = el('tr', key === 'payout' && !note && middle !== null ? 'subtotal' : '');
    const heading = el('th', '', name);
    heading.scope = 'row';
    if (note) heading.append(el('small', '', note));
    row.append(heading);
    if (middle === null) {
      heading.colSpan = 2;
      row.className = 'deductible';
    } else {
      row.append(el('td', '', middle));
    }
    if (last !== undefined) row.append(el('td', '', last));
    body.append(row);
  }
  document.querySelectorAll('[data-specimen]').forEach((btn) => {
    btn.setAttribute('aria-pressed', String(btn.dataset.specimen === key));
  });
}

async function loadOverview() {
  try {
    const data = await apiJson('/api/portal/overview');
    document.getElementById('stat-policies').textContent = fmtNum(data.stats.policies);
    document.getElementById('stat-settled').textContent = fmtNum(data.stats.settled_claims);
    const claimsTot = document.getElementById('stat-claims-total');
    if (claimsTot) claimsTot.textContent = fmtNum(data.stats.claims);
    document.getElementById('stat-garages').textContent = fmtNum(data.stats.garages);
    const gcEl = document.getElementById('stat-garage-cities');
    if (gcEl && data.stats.garage_cities != null) gcEl.textContent = fmtNum(data.stats.garage_cities);
    document.getElementById('stat-customers').textContent = fmtNum(data.stats.customers);
    const refEl = document.getElementById('portal-referred-count');
    if (refEl && data.stats.referred_claims != null) refEl.textContent = fmtNum(data.stats.referred_claims);
    document.getElementById('stat-as-of').textContent = data.as_of;
    document.getElementById('footer-as-of').textContent = data.as_of;
    const contactAsOf = document.getElementById('contact-as-of');
    if (contactAsOf) contactAsOf.textContent = data.as_of;
  } catch { /* keep placeholders */ }
}

async function loadDemoAccounts() {
  try {
    const { accounts } = await apiJson('/api/portal/demo-accounts');
    demoListEl.replaceChildren();
    for (const acc of accounts) {
      const btn = el('button', 'demo-account-btn');
      btn.type = 'button';
      const top = el('div', 'demo-account-top');
      top.append(
        el('span', 'demo-account-name', `${acc.full_name} · ${ROLE_LABELS[acc.role] || acc.role}`),
        el('span', 'demo-account-id', acc.id),
      );
      btn.append(top, el('span', 'demo-account-summary', `${acc.city} · ${acc.summary}`));
      btn.addEventListener('click', () => performLogin(acc.id));
      demoListEl.append(btn);
    }
  } catch {
    demoListEl.replaceChildren(el('p', 'muted-sm', 'Enter a valid Customer ID (CU-…) or Staff ID (ST-…) above.'));
  }
}

// --- Auth Flow --------------------------------------------------------------------------------------------

async function performLogin(identifier, { password = '' } = {}) {
  loginServerError.hidden = true;
  loginSubmit.disabled = true;
  loginSubmit.textContent = 'Verifying…';
  try {
    const body = { identifier: identifier.trim() };
    if (password) body.password = password;
    const { user } = await apiJson('/api/portal/login', {
      method: 'POST',
      body: JSON.stringify(body),
    });
    activeUser = user;
    loginPassword.value = '';
    await openAuthenticatedPortal();
  } catch (err) {
    loginServerError.textContent = err.message;
    loginServerError.hidden = false;
    if (String(err.message || '').toLowerCase().includes('password')) loginPassword.focus();
    else loginInput.focus();
  } finally {
    loginSubmit.disabled = false;
    loginSubmit.textContent = 'Sign in to Portal';
  }
}

async function performRegister() {
  registerServerError.hidden = true;
  registerSubmit.disabled = true;
  registerSubmit.textContent = 'Creating account…';
  try {
    const { user } = await apiJson('/api/portal/register', {
      method: 'POST',
      body: JSON.stringify({
        full_name: regName.value.trim(),
        email: regEmail.value.trim(),
        password: regPassword.value,
        city: regCity.value,
        phone: regPhone.value.trim(),
        prefill_demo: regPrefill.checked,
      }),
    });
    activeUser = user;
    registerForm.reset();
    regPrefill.checked = true;
    await openAuthenticatedPortal();
  } catch (err) {
    registerServerError.textContent = err.message;
    registerServerError.hidden = false;
  } finally {
    registerSubmit.disabled = false;
    registerSubmit.textContent = 'Create account';
  }
}

async function openAuthenticatedPortal({ sectionId = null } = {}) {
  activeDashboard = await apiJson('/api/portal/dashboard');
  renderSidebarChrome(activeUser, activeDashboard.as_of);
  activeNavApi = buildRoleWorkspace(activeUser, activeDashboard);
  if (sectionId && activeNavApi) activeNavApi.selectSection(sectionId);
  chatbot.setSession(activeUser, activeDashboard.prompts || [], {
    asOf: activeDashboard.as_of,
    hasPolicies: (activeDashboard.policies || []).length > 0,
    hasClaims: (activeDashboard.claims || []).length > 0,
  });
  showView('app');
  if (openAriaAfterLogin) {
    openAriaAfterLogin = false;
    chatbot.setOpen(true);
  }
}

async function refreshDashboard(sectionId = null) {
  if (!activeUser) return;
  activeDashboard = await apiJson('/api/portal/dashboard');
  activeNavApi = buildRoleWorkspace(activeUser, activeDashboard);
  if (sectionId && activeNavApi) activeNavApi.selectSection(sectionId);
  chatbot.updateContext({
    prompts: activeDashboard.prompts || [],
    asOf: activeDashboard.as_of,
    hasPolicies: (activeDashboard.policies || []).length > 0,
    hasClaims: (activeDashboard.claims || []).length > 0,
  });
}

async function handleLogout({ goToLogin = false } = {}) {
  setSectionCleanup(null);
  try { await apiJson('/api/portal/logout', { method: 'POST' }); } catch { /* ignore */ }
  activeUser = null;
  activeDashboard = null;
  activeNavApi = null;
  chatbot.clearSession();
  loginInput.value = '';
  loginPassword.value = '';
  sidebar.classList.remove('is-open');
  showView(goToLogin ? 'login' : 'landing');
}

// --- Sidebar & Topbar Chrome ------------------------------------------------------------------------------

function renderSidebarChrome(user, asOf) {
  document.getElementById('sidebar-role-label').textContent = WORKSPACE_LABELS[user.role] || 'Portal';
  document.getElementById('user-avatar').textContent = initials(user.full_name);
  document.getElementById('user-display-name').textContent = user.full_name;
  document.getElementById('user-display-sub').textContent = `${user.id} · ${ROLE_LABELS[user.role] || user.role}`;
  topbarAsOf.textContent = `As of ${asOf}`;

  topbarScopeBadge.className = 'scope-badge';
  if (user.role === 'customer') {
    topbarScopeBadge.classList.add('info');
    topbarScopeBadge.textContent = 'Own records only';
  } else if (user.role === 'claims_executive') {
    topbarScopeBadge.classList.add('warn');
    topbarScopeBadge.textContent = 'Contacts masked (last 4)';
  } else {
    topbarScopeBadge.classList.add('ok');
    topbarScopeBadge.textContent = 'Full Manager access';
  }
}

function renderSidebarNavigation(sections) {
  sidebarNav.replaceChildren();
  const navBtns = new Map();

  const selectSection = (id, opts = {}) => {
    const sec = sections.find((s) => s.id === id) || sections[0];
    if (!sec) return;
    setSectionCleanup(null);
    for (const [key, btn] of navBtns.entries()) {
      if (key === sec.id) btn.setAttribute('aria-current', 'page');
      else btn.removeAttribute('aria-current');
    }
    topbarTitle.textContent = sec.title;
    topbarSub.textContent = sec.subtitle;
    workspaceBody.replaceChildren(sec.render(opts));
    sidebar.classList.remove('is-open');
    window.scrollTo({ top: 0, behavior: 'instant' });
  };

  let lastGroup = null;
  for (const s of sections) {
    if (s.group && s.group !== lastGroup) {
      sidebarNav.append(el('div', 'sidebar-section-label', s.group));
      lastGroup = s.group;
    }
    const btn = el('button', 'nav-item');
    btn.type = 'button';
    const left = el('span', 'nav-item-left');
    left.append(svgIcon(s.icon, 'ic-sm'), el('span', '', s.label));
    btn.append(left);
    if (s.badge !== undefined && s.badge !== null) btn.append(el('span', 'nav-count', String(s.badge)));
    btn.addEventListener('click', () => selectSection(s.id));
    sidebarNav.append(btn);
    navBtns.set(s.id, btn);
  }

  selectSection(sections[0].id);
  return { selectSection };
}

// --- Architectural Dashboard Primitives -------------------------------------------------------------------

function buildKpiStrip(items) {
  const strip = el('section', 'kpi-strip');
  strip.setAttribute('aria-label', 'Key metrics');
  for (const item of items) {
    const cell = el('div', 'kpi-cell');
    const head = el('div', 'kpi-head');
    head.append(el('span', 'kpi-label', item.label), el('span', `kpi-dot${item.tone ? ` ${item.tone}` : ''}`));
    cell.append(head, el('p', 'kpi-value', item.value));
    if (item.sub) cell.append(el('p', 'kpi-sub', item.sub));
    strip.append(cell);
  }
  return strip;
}

function statusPill(status) {
  const s = String(status || 'unknown').toLowerCase();
  return el('span', `status-pill status-${s}`, s);
}

function buildLifecycleStepper(status, dates = {}) {
  const s = String(status || '').toLowerCase();
  const ol = el('ol', 'stepper');
  const idx = s === 'referred' ? 2 : LIFECYCLE_STAGES.indexOf(s);
  const stageDates = [
    dates.intimation_date || dates.loss_date || '',
    dates.survey_date || '',
    '',
    '',
    dates.paid_on || '',
  ];
  LIFECYCLE_STAGES.forEach((stage, i) => {
    const li = el('li', 'stepper-step');
    if (s === 'rejected') {
      if (i === 0) li.classList.add('is-done');
      else if (i === 1) li.classList.add('is-warn');
    } else if (idx >= 0) {
      if (i < idx) li.classList.add('is-done');
      else if (i === idx) li.classList.add(s === 'referred' ? 'is-warn' : 'is-current');
    }
    const lbl = stage === 'assessed' && s === 'referred' ? 'Referred' : stage;
    li.append(el('div', 'stepper-bar'), el('span', 'stepper-label', lbl));
    if (stageDates[i]) li.append(el('span', 'stepper-date', stageDates[i]));
    ol.append(li);
  });
  return ol;
}

function buildPipelinePanel(statusCounts, total, { onSelectStatus = null, analytics = null } = {}) {
  const panel = el('section', 'surface-panel');
  const head = el('div', 'panel-head');
  const left = el('div');
  left.append(
    el('h3', 'panel-title', 'Claim Lifecycle Pipeline'),
    el('p', 'panel-sub', `${fmtNum(total)} claims across all stages · Click a status to filter`),
  );
  head.append(left);
  panel.append(head);

  const pad = el('div', 'surface-panel-pad');
  const bar = el('div', 'stacked-bar');
  bar.setAttribute('role', 'img');
  bar.setAttribute('aria-label', 'Proportional claim status distribution');
  const safeTotal = Math.max(total, 1);

  for (const st of PIPELINE_ORDER) {
    const n = statusCounts[st] || 0;
    if (!n) continue;
    const seg = el('div', `stacked-seg seg-${st}`);
    seg.style.width = `${(n / safeTotal) * 100}%`;
    seg.title = `${st}: ${n} (${Math.round((n / safeTotal) * 100)}%)`;
    bar.append(seg);
  }
  pad.append(bar);

  const legend = el('div', 'legend-grid');
  for (const st of PIPELINE_ORDER) {
    const n = statusCounts[st] || 0;
    const btn = el('button', 'legend-btn');
    btn.type = 'button';
    const l = el('span', 'legend-left');
    l.append(el('span', `legend-swatch seg-${st}`), document.createTextNode(st));
    btn.append(l, el('span', 'legend-val', fmtNum(n)));
    if (onSelectStatus) btn.addEventListener('click', () => onSelectStatus(st));
    legend.append(btn);
  }
  pad.append(legend);

  if (analytics?.wordings?.length) {
    const mini = el('dl', 'split-mini-stats');
    for (const w of analytics.wordings) {
      const box = el('div', 'mini-stat');
      box.append(el('dt', '', `Wording ${w.version}`), el('dd', '', `${fmtNum(w.count)} claims`));
      mini.append(box);
    }
    pad.append(mini);
  }

  panel.append(pad);
  return panel;
}

function buildAnalyticsMixPanel(analytics, totalClaims) {
  const panel = el('section', 'surface-panel');
  const head = el('div', 'panel-head');
  const left = el('div');
  left.append(
    el('h3', 'panel-title', 'Cause & Settlement Mode Mix'),
    el('p', 'panel-sub', 'Breakdown of reported losses and workshop modes'),
  );
  head.append(left);
  panel.append(head);

  const pad = el('div', 'surface-panel-pad');
  const list = el('div', 'prop-list');
  const denom = Math.max(totalClaims, 1);

  for (const c of (analytics?.causes || [])) {
    const pct = Math.round((c.count / denom) * 100);
    const row = el('div', 'prop-row');
    const h = el('div', 'prop-head');
    h.append(el('span', 'prop-label', fmtCause(c.cause)));
    const st = el('span', 'prop-stat');
    st.append(document.createTextNode(fmtNum(c.count)), el('span', 'prop-sub', `${pct}%`));
    h.append(st);
    const tr = el('div', 'prop-track');
    const fill = el('div', `prop-fill${c.cause === 'collision' ? '' : ' warn'}`);
    fill.style.width = `${pct}%`;
    tr.append(fill);
    row.append(h, tr);
    list.append(row);
  }
  pad.append(list);

  const modes = analytics?.modes || [];
  if (modes.length) {
    const mini = el('dl', 'split-mini-stats');
    for (const m of modes) {
      const pct = Math.round((m.count / denom) * 100);
      const box = el('div', 'mini-stat');
      box.append(el('dt', '', m.mode), el('dd', '', `${pct}% (${fmtNum(m.count)})`));
      mini.append(box);
    }
    pad.append(mini);
  }

  panel.append(pad);
  return panel;
}

function buildCityExposurePanel(cities, { onViewReferrals = null } = {}) {
  const panel = el('section', 'surface-panel');
  const head = el('div', 'panel-head');
  const left = el('div');
  left.append(
    el('h3', 'panel-title', 'Top Regional Claim Exposure'),
    el('p', 'panel-sub', 'Highest volume cities by settled & referred counts'),
  );
  head.append(left);
  if (onViewReferrals) {
    const btn = el('button', 'text-link', 'View Referrals →');
    btn.type = 'button';
    btn.addEventListener('click', onViewReferrals);
    head.append(btn);
  }
  panel.append(head);

  const pad = el('div', 'surface-panel-pad');
  const list = el('div', 'prop-list');
  const maxT = Math.max(...cities.map((c) => c.total), 1);

  for (const c of cities.slice(0, 6)) {
    const row = el('div', 'prop-row');
    const h = el('div', 'prop-head');
    h.append(el('span', 'prop-label', c.city));
    const st = el('span', 'prop-stat');
    st.append(
      document.createTextNode(`${fmtNum(c.total)}`),
      el('span', 'prop-sub', `${c.settled} settled · ${c.referred} referred`),
    );
    h.append(st);
    const tr = el('div', 'prop-track');
    const fill = el('div', 'prop-fill ok');
    fill.style.width = `${Math.round((c.total / maxT) * 100)}%`;
    tr.append(fill);
    row.append(h, tr);
    list.append(row);
  }
  pad.append(list);
  panel.append(pad);
  return panel;
}

// --- Role Workspace Assembly ------------------------------------------------------------------------------

function buildRoleWorkspace(user, dash) {
  if (user.role === 'customer') {
    const navApi = renderSidebarNavigation([
      {
        id: 'overview', group: 'My Account', label: 'Overview', icon: 'home',
        title: `Welcome back, ${user.full_name}`,
        subtitle: `${user.city} · Policyholder ${user.id}`,
        render: () => renderCustomerOverview(user, dash, (id) => navApi.selectSection(id)),
      },
      {
        id: 'policies', group: 'My Account', label: 'My Policies', icon: 'shield', badge: dash.policies.length,
        title: 'My Motor Policies',
        subtitle: 'Active private car coverage governed strictly by policy start date',
        render: () => renderCustomerPoliciesView(dash.policies),
      },
      {
        id: 'claims', group: 'My Account', label: 'My Claims', icon: 'file', badge: dash.claims.length,
        title: 'My Claims',
        subtitle: `Claims and status history as of ${dash.as_of}`,
        render: () => renderCustomerClaimsPanel(dash.claims, dash.as_of),
      },
      {
        id: 'payments', group: 'My Account', label: 'Payments', icon: 'receipt', badge: (dash.payments || []).length,
        title: 'Settlement Payments & Receipts',
        subtitle: `Disbursements recorded on your claims as of ${dash.as_of}`,
        render: () => renderCustomerPaymentsPanel(dash.payments || [], dash.as_of),
      },
      {
        id: 'grievances', group: 'Support', label: 'Grievances', icon: 'chat', badge: dash.grievances.length,
        title: 'Grievance Redressal',
        subtitle: '2 working days ack · 14 days resolution · 10 days escalation (Policy LS-GR 3, Clauses R2–R3)',
        render: () => renderCustomerGrievancesPanel(dash.grievances, dash.as_of),
      },
      {
        id: 'help', group: 'Support', label: 'Helpline & Contact', icon: 'phone',
        title: 'Contact & Claims Support',
        subtitle: 'Official LaneSure helpline hours, correspondence desk & grievance policy',
        render: () => renderInAppDirectory([
          { icon: 'phone', k: 'Recorded Motor Claims Helpline', v: '8 AM – 10 PM · All Days (incl. Public Holidays)', meta: 'Per Circular LS/CL/2025/09. Intimations sent via the LaneSure app after 10 PM are registered the same night.' },
          { icon: 'mail', k: 'Claims Desk Email', v: 'claims.desk@lanesure.example', meta: `Quote Customer ID ${user.id} and your Claim Number when sharing documents. DigiLocker RC accepted (Circular LS/CL/2026/17).` },
          { icon: 'clock', k: 'Grievance Redressal Policy (LS-GR 3)', v: '2 Working Days Ack · 14 Days Resolution · 10 Days Escalation', meta: '14_Grievance_Redressal_Policy.pdf, Clauses R2 & R3. Escalations are answered by the Grievance Officer within 10 days.' },
          { icon: 'pin', k: 'Claims Department Headquarters', v: 'Corporate Office, Pune', meta: 'LaneSure General Insurance Limited' },
        ], true),
      },
    ]);
    return navApi;
  }

  if (user.role === 'claims_manager') {
    const navApi = renderSidebarNavigation([
      {
        id: 'overview', group: 'Command', label: 'Overview', icon: 'home',
        title: 'Claims Operations Command',
        subtitle: `${user.full_name} · ${user.city} · Claims Manager (${user.id})`,
        render: () => renderManagerOverview(dash, (id, opts) => navApi.selectSection(id, opts)),
      },
      {
        id: 'slos', group: 'Command', label: 'Reliability & SLOs', icon: 'activity',
        title: 'Live Service Reliability, SLOs & SLAs',
        subtitle: 'Real-time SLIs, per-path latency, error budget & business SLA compliance',
        render: () => renderSloHoneycombView({ isManager: true, goTo: (id, opts) => navApi.selectSection(id, opts) }),
      },
      {
        id: 'observability', group: 'Command', label: 'Logs & Traces', icon: 'terminal',
        title: 'Manager Logs & Request Trace Explorer',
        subtitle: 'PII-free stage waterfalls, correlated server logs & JSONL export',
        render: (opts = {}) => renderObservabilityView(opts),
      },
      {
        id: 'referrals', group: 'Priority Queues', label: 'Manager Referrals', icon: 'clock', badge: dash.referred_claims.length,
        title: 'Manager Referral Queue',
        subtitle: 'Claims awaiting Claims Manager approval authority',
        render: () => renderStaffClaimsPanel(dash.referred_claims, {
          isManager: true, defaultSort: 'estimate_desc',
          caption: 'Referred claims awaiting manager review',
        }),
      },
      {
        id: 'fraud', group: 'Priority Queues', label: 'Fraud Review', icon: 'alert', badge: dash.fraud_claims.length,
        title: 'Fraud Review Queue',
        subtitle: 'Manager-only visibility · Password-protected SIU summaries remain restricted',
        render: () => renderStaffClaimsPanel(dash.fraud_claims, {
          isManager: true, defaultSort: 'estimate_desc',
          notice: { tone: 'alert', text: 'Restricted Manager Queue: Fraud flags are hidden from customers and executives. SIU PDF reports are never opened automatically.' },
          caption: 'Claims carrying a fraud review flag',
        }),
      },
      {
        id: 'all-claims', group: 'Directory', label: 'All Claims', icon: 'file', badge: fmtNum(dash.kpis.total_claims),
        title: 'All Claims Directory',
        subtitle: `All ${fmtNum(dash.kpis.total_claims)} claims as of ${dash.as_of} · Full unmasked contacts`,
        render: (opts = {}) => renderStaffClaimsPanel(dash.claims, {
          isManager: true, showStatusChips: true, initialStatus: opts.status || 'all',
          caption: 'All claims (unmasked manager view)',
        }),
      },
      {
        id: 'garages', group: 'Directory', label: 'Network Garages', icon: 'wrench', badge: dash.garages.length,
        title: 'Registered Network Garages',
        subtitle: `${dash.garages.length} workshops across ${dash.kpis.garage_cities || 12} cities · Always join by Garage ID`,
        render: () => renderGaragesPanel(dash.garages, dash.kpis.garage_cities || 12),
      },
      {
        id: 'team', group: 'Directory', label: 'Desk Staff', icon: 'users', badge: dash.staff.length,
        title: 'Claims Desk Team',
        subtitle: `All ${dash.staff.length} registered staff (Managers, Executives, Surveyors & Head of Claims)`,
        render: () => renderStaffDirectoryPanel(dash.staff),
      },
    ]);
    return navApi;
  }

  // Claims Executive Desk
  const navApi = renderSidebarNavigation([
    {
      id: 'overview', group: 'Operations', label: 'Overview', icon: 'home',
      title: 'Claims Executive Workbench',
      subtitle: `${user.full_name} · ${user.city} · Automated last-4 PII masking active`,
      render: () => renderExecutiveOverview(dash, (id, opts) => navApi.selectSection(id, opts)),
    },
    {
      id: 'queue', group: 'Operations', label: 'Claims Queue', icon: 'file', badge: fmtNum(dash.kpis.total_claims),
      title: 'Claims Queue',
      subtitle: `All ${fmtNum(dash.kpis.total_claims)} claims as of ${dash.as_of} · Contacts masked to last 4`,
      render: (opts = {}) => renderStaffClaimsPanel(dash.claims, {
        isManager: false, showStatusChips: true, initialStatus: opts.status || 'all',
        notice: { tone: 'warn', text: 'Executive Privacy Masking: Policyholder phone numbers and emails are masked to the last 4 digits; fraud flags are restricted to Managers.' },
        caption: 'Executive Claims Queue',
      }),
    },
    {
      id: 'garages', group: 'Operations', label: 'Network Garages', icon: 'wrench', badge: dash.garages.length,
      title: 'Registered Network Garages',
      subtitle: `${dash.garages.length} workshops across ${dash.kpis.garage_cities || 12} cities · Always join by Garage ID`,
      render: () => renderGaragesPanel(dash.garages, dash.kpis.garage_cities || 12),
    },
    {
      id: 'guidelines', group: 'Reference', label: 'SOP & Limits', icon: 'shield',
      title: 'Executive Access & SOP Limits',
      subtitle: 'Governing authority thresholds, survey rules, and read-only safeguards',
      render: () => renderInAppDirectory([
        { icon: 'shield', k: 'Approval Authority Limits (SOP §5)', v: 'Executive ≤ ₹1,50,000 · Manager ≤ ₹5,00,000', meta: '04_Claims_Desk_SOP.docx §5 & 06_Rate_Tables.xlsx. Head of Claims approves above ₹5,00,000 and every constructive total loss (>75% IDV). KYC (PAN + address proof) required above ₹1,00,000 (Circular LS/CL/2025/04).' },
        { icon: 'clock', k: 'Survey Limits & Turnaround', v: '₹50,000 SOP §4 · ₹60,000 Collision (14 Dec+)', meta: 'Circular LS/CL/2026/43 updates collision photo-survey limit to ₹60,000 from 14 Dec 2026 (night losses & >1,50,000 km still require physical/manager review per Manual §§4.6–4.7). Update customers every 48 hrs; settle within 7 days of last document (SOP §6).' },
        { icon: 'alert', k: 'PII Masking & Fraud Boundary', v: 'Last 4 Chars · Fraud Manager-Only', meta: 'Policyholder phone numbers and emails are automatically masked to last 4 characters for Executives (Manual §9). Never disclose a fraud flag to a customer — state the claim is under manager review (SOP §7).' },
        { icon: 'file', k: 'Wording Governance & Read-Only Mode', v: 'By Start Date · Zero Writes (mode=ro)', meta: 'v3 applies to starts before 1 Oct 2026 (7-day intimation); v4 from 1 Oct to 14 Dec (48-hr); v5 from 15 Dec (₹5,000 consumables cap). No approvals or edits can run via ARIA.' },
      ], false),
    },
    {
      id: 'slos', group: 'Reference', label: 'Reliability & SLOs', icon: 'activity',
      title: 'Live Service Reliability & SLO Honeycomb',
      subtitle: 'Real-time SLIs, error budget & PII-free /ask trace telemetry (API.md & EVALUATION_PLAN.md)',
      render: () => renderSloHoneycombView({ isManager: false }),
    },
  ]);
  return navApi;
}

// --- Customer Views ---------------------------------------------------------------------------------------

function renderCustomerOverview(user, dash, goTo) {
  const frag = document.createDocumentFragment();
  const k = dash.kpis;

  frag.append(buildKpiStrip([
    { label: 'Active Policies', value: fmtNum(k.active_policies), sub: 'Private car motor cover' },
    { label: 'Total IDV Covered', value: fmtCompactINR(k.total_idv), sub: fmtINR(k.total_idv), tone: 'ok' },
    { label: 'Claims Filed', value: fmtNum(k.total_claims), sub: `${k.open_claims} in progress`, tone: k.open_claims ? 'warn' : '' },
    { label: 'Total Settled', value: fmtINR(k.total_paid), sub: `Disbursed as of ${dash.as_of}`, tone: 'ok' },
  ]));

  if (user.account_type === 'portal_registered') {
    const banner = el('section', 'welcome-strip');
    const copy = el('div');
    copy.append(
      el('h2', '', dash.linked_customer_id ? 'Starter LaneSure portfolio linked for live RAG' : 'Your fresh LaneSure account is ready'),
      el('p', '', dash.linked_customer_id
        ? 'You can ask ARIA about your linked policies & payouts right away, or register your own vehicles and raise new claim intakes below.'
        : 'Add your first private car to activate Wording v5 cover, or ask ARIA about LaneSure rules, depreciation, and grievance SLAs.'),
    );
    const acts = el('div', 'welcome-actions');
    const addV = el('button', 'btn btn-cta btn-sm', '+ Add Vehicle');
    addV.type = 'button';
    addV.addEventListener('click', () => openVehicleDialog());
    const raiseC = el('button', 'btn btn-outline btn-sm', '+ Raise a Claim');
    raiseC.type = 'button';
    raiseC.disabled = !dash.policies.length;
    raiseC.addEventListener('click', () => openRaiseClaimDialog());
    acts.append(addV, raiseC);
    banner.append(copy, acts);
    frag.append(banner);
  }

  // Asymmetric 2-Column Overview Grid (Primary Work Left + Account/Payments Rail Right)
  const grid = el('div', 'dash-grid-main');
  const mainCol = el('div', 'dash-stack');
  const railCol = el('div', 'dash-stack');

  // Active Claim Milestone Panel
  if (dash.claims.length) {
    const active = dash.claims.find((c) => !['settled', 'rejected'].includes(c.status)) || dash.claims[0];
    const panel = el('section', 'surface-panel');
    const head = el('div', 'panel-head');
    const left = el('div');
    left.append(
      el('h3', 'panel-title', `${active.status === 'settled' ? 'Latest Settled Claim' : 'Active Claim'} · ${active.claim_no}`),
      el('p', 'panel-sub', `${active.vehicle || active.policy_no} · ${fmtCause(active.cause)} in ${active.loss_city} (${active.loss_date})`),
    );
    const right = el('div', 'row-actions');
    right.append(statusPill(active.status));
    const b1 = el('button', 'btn btn-outline btn-xs', 'View claim details');
    b1.type = 'button';
    b1.addEventListener('click', () => openClaimDialog(active.claim_no));
    const askCfg = claimAskConfig(active, true);
    const b2 = el('button', 'btn btn-brand btn-xs', askCfg.label);
    b2.type = 'button';
    b2.addEventListener('click', () => chatbot.askQuestion(askCfg.question, { autoSend: true }));
    right.append(b1, b2);
    head.append(left, right);

    const body = el('div', 'surface-panel-pad');
    const summaryRow = el('dl', 'split-mini-stats');
    summaryRow.style.marginTop = '0';
    summaryRow.style.paddingTop = '0';
    summaryRow.style.borderTop = '0';
    summaryRow.style.marginBottom = '14px';
    for (const [label, val] of [
      ['Garage Estimate', fmtINR(active.estimate_amount)],
      ['Payable / Paid', active.paid_as_of ? fmtINR(active.paid_as_of) : fmtINR(active.payable_amount)],
      ['Workshop', active.garage_name || active.garage_id || '—'],
    ]) {
      const box = el('div', 'mini-stat');
      box.append(el('dt', '', label), el('dd', '', val));
      summaryRow.append(box);
    }
    body.append(summaryRow, buildLifecycleStepper(active.status, {
      loss_date: active.loss_date,
      intimation_date: active.intimation_date,
      survey_date: active.last_survey_date,
    }));
    panel.append(head, body);
    mainCol.append(panel);
  }

  // Vehicles & Policies Section
  const polHeader = el('div', 'panel-head');
  polHeader.style.padding = '0';
  polHeader.style.borderBottom = '0';
  polHeader.append(el('h3', 'panel-title', `Covered Vehicles (${dash.policies.length})`));
  const polActs = el('div', 'action-bar-inline');
  const addVehBtn = el('button', 'btn btn-outline btn-xs', '+ Add Vehicle');
  addVehBtn.type = 'button';
  addVehBtn.addEventListener('click', () => openVehicleDialog());
  const raiseBtn = el('button', 'btn btn-brand btn-xs', '+ Raise a Claim');
  raiseBtn.type = 'button';
  raiseBtn.disabled = !dash.policies.length;
  raiseBtn.addEventListener('click', () => openRaiseClaimDialog());
  const viewClaimsLink = el('button', 'text-link', `All claims (${dash.claims.length}) →`);
  viewClaimsLink.type = 'button';
  viewClaimsLink.addEventListener('click', () => goTo('claims'));
  polActs.append(addVehBtn, raiseBtn, viewClaimsLink);
  polHeader.append(polActs);
  mainCol.append(polHeader, renderCustomerPoliciesGrid(dash.policies));

  // Right Rail 1: Verified Account Summary
  const accPanel = el('section', 'surface-panel');
  const accHead = el('div', 'panel-head');
  accHead.append(el('h3', 'panel-title', 'Policyholder Profile'), el('span', 'status-pill status-active', 'Verified'));
  const kv = el('dl', 'kv-list');
  const soonest = dash.policies.filter((p) => typeof p.days_remaining === 'number').sort((a, b) => a.days_remaining - b.days_remaining)[0];
  for (const [kLabel, vVal] of [
    ['Account ID', user.id],
    ['City', user.city || '—'],
    ['Phone', user.phone || '—'],
    ['Email', user.email || '—'],
    ['Language', user.preferred_language || 'English'],
    ['Next Renewal', soonest ? `${soonest.end_date} (${soonest.days_remaining}d)` : '—'],
  ]) {
    const row = el('div', 'kv-row');
    row.append(el('dt', '', kLabel), el('dd', kLabel === 'Account ID' || kLabel === 'Phone' ? 'mono' : '', vVal));
    kv.append(row);
  }
  accPanel.append(accHead, kv);
  railCol.append(accPanel);

  // Right Rail 2: Recent Settlement Payouts
  const payPanel = el('section', 'surface-panel');
  const payHead = el('div', 'panel-head');
  payHead.append(el('h3', 'panel-title', 'Recent Settlement Payouts'));
  const payAll = el('button', 'text-link', 'All receipts →');
  payAll.type = 'button';
  payAll.addEventListener('click', () => goTo('payments'));
  payHead.append(payAll);
  payPanel.append(payHead);

  const payments = dash.payments || [];
  if (payments.length) {
    const ul = el('ul', 'feed-list');
    for (const p of payments.slice(0, 4)) {
      const li = el('li', 'feed-item');
      const main = el('div', 'feed-main');
      main.append(
        el('div', 'feed-title', p.claim_no),
        el('div', 'feed-meta', `${p.paid_on} · Paid to ${p.paid_to}`),
      );
      li.append(main, el('span', 'feed-amount', fmtINR(p.amount)));
      ul.append(li);
    }
    payPanel.append(ul);
  } else {
    const pad = el('div', 'surface-panel-pad');
    pad.append(el('p', 'muted-sm', `No settled claim payouts yet as of ${dash.as_of}.`));
    payPanel.append(pad);
  }
  railCol.append(payPanel);

  // Right Rail 3: Direct Claims Support
  const supPanel = el('section', 'surface-panel');
  const supPad = el('div', 'surface-panel-pad');
  supPad.append(
    el('h3', 'panel-title', 'Need help with a claim?'),
    el('p', 'panel-sub', 'Ask ARIA for answers backed by policy clauses, call the claims desk, or email claims.desk@lanesure.example.'),
  );
  const supActs = el('div', 'welcome-actions');
  supActs.style.marginTop = '12px';
  const openAi = el('button', 'btn btn-brand btn-sm btn-full', 'Ask ARIA');
  openAi.type = 'button';
  openAi.addEventListener('click', () => chatbot.setOpen(true));
  supActs.append(openAi);
  supPad.append(supActs);
  supPanel.append(supPad);
  railCol.append(supPanel);

  grid.append(mainCol, railCol);
  frag.append(grid);
  return frag;
}

function renderCustomerPoliciesView(policies) {
  const frag = document.createDocumentFragment();
  const note = el('section', 'surface-panel');
  const head = el('div', 'panel-head');
  const left = el('div');
  left.append(
    el('h3', 'panel-title', 'Motor Policy Schedule'),
    el('p', 'panel-sub', 'Each policy follows the contract wording active on its start date (v3 < 1 Oct 2026 · v4 Oct 1–Dec 14 · v5 from 15 Dec 2026).'),
  );
  const acts = el('div', 'action-bar-inline');
  const addBtn = el('button', 'btn btn-cta btn-xs', '+ Add Vehicle');
  addBtn.type = 'button';
  addBtn.addEventListener('click', () => openVehicleDialog());
  const raiseBtn = el('button', 'btn btn-outline btn-xs', '+ Raise a Claim');
  raiseBtn.type = 'button';
  raiseBtn.disabled = !policies.length;
  raiseBtn.addEventListener('click', () => openRaiseClaimDialog());
  acts.append(addBtn, raiseBtn);
  head.append(left, acts);
  note.append(head);
  frag.append(note, renderCustomerPoliciesGrid(policies));
  return frag;
}

function renderCustomerPoliciesGrid(policies) {
  if (!policies.length) {
    const empty = el('section', 'surface-panel');
    const pad = el('div', 'surface-panel-pad');
    pad.append(el('p', 'muted-sm', 'No vehicles registered on this account yet. Add a private car to activate Wording v5 coverage and file claim intakes.'));
    const btn = el('button', 'btn btn-cta btn-sm', '+ Add Your First Vehicle');
    btn.type = 'button';
    btn.style.marginTop = '12px';
    btn.addEventListener('click', () => openVehicleDialog());
    pad.append(btn);
    empty.append(pad);
    return empty;
  }
  const grid = el('div', 'policy-grid');
  for (const p of policies) {
    const card = el('article', 'policy-doc');
    const head = el('div', 'policy-doc-head');
    const left = el('div');
    if (p.registration_no) left.append(el('span', 'reg-plate', p.registration_no));
    left.append(el('h3', 'policy-vehicle', `${p.make} ${p.model}`), el('p', 'policy-no', p.policy_no));
    const right = el('div', 'cell-stack');
    right.style.alignItems = 'flex-end';
    right.append(
      p.source === 'portal_self_service'
        ? el('span', 'portal-source-tag', 'Self-Registered')
        : el('span', 'status-pill status-active', 'Active'),
      el('span', 'meta-tag neutral mono', `Wording ${p.wording_version}`),
    );
    if (typeof p.days_remaining === 'number') {
      const exp = el('span', `expiry-meta${p.days_remaining <= 45 ? ' soon' : ''}`, p.days_remaining >= 0 ? `${p.days_remaining}d left` : 'Expired');
      right.append(exp);
    }
    head.append(left, right);
    card.append(head);

    const dl = el('dl', 'policy-doc-specs');
    for (const [k, v] of [
      ['Insured Value (IDV)', fmtINR(p.idv)],
      ['Annual Premium', fmtINR(p.premium)],
      ['No Claim Bonus', `${p.ncb_pct}%`],
      ['Engine', `${fmtNum(p.engine_cc)} cc`],
      ['Vol. Deductible', fmtINR(p.voluntary_deductible)],
      ['Policy Period', `${p.start_date} → ${p.end_date}`],
    ]) {
      const cell = el('div');
      cell.append(el('dt', '', k), el('dd', '', v));
      dl.append(cell);
    }
    card.append(dl);

    const foot = el('div', 'policy-doc-foot');
    const tags = el('div', 'tag-row');
    if (p.addons.length) {
      for (const code of p.addons) tags.append(el('span', 'meta-tag', `${ADDON_NAMES[code] || code} (${code})`));
    } else {
      tags.append(el('span', 'meta-tag neutral', 'Standard Cover'));
    }
    const footActs = el('div', 'action-bar-inline');
    const claimBtn = el('button', 'btn btn-outline btn-xs', 'Raise claim');
    claimBtn.type = 'button';
    claimBtn.addEventListener('click', () => openRaiseClaimDialog(p.policy_no));
    const link = el('button', 'text-link', 'Claim reporting deadline →');
    link.type = 'button';
    link.addEventListener('click', () => {
      const q = `What is the intimation deadline under my policy ${p.policy_no}?`;
      chatbot.askQuestion(q, { autoSend: true });
    });
    footActs.append(claimBtn, link);
    foot.append(tags, footActs);
    card.append(foot);
    grid.append(card);
  }
  return grid;
}

function renderCustomerClaimsPanel(claims, asOf = '2026-12-18') {
  const panel = el('section', 'surface-panel');
  if (!claims.length) {
    const pad = el('div', 'surface-panel-pad');
    pad.append(el('p', 'muted-sm', `No claims recorded on your account as of ${asOf}.`));
    if (activeDashboard?.policies?.length) {
      const btn = el('button', 'btn btn-cta btn-sm', '+ Raise a Claim');
      btn.type = 'button';
      btn.style.marginTop = '12px';
      btn.addEventListener('click', () => openRaiseClaimDialog());
      pad.append(btn);
    }
    panel.append(pad);
    return panel;
  }

  let bucket = 'all';
  const toolbar = el('div', 'toolbar');
  const chips = el('div', 'filter-pills');
  const btns = [];
  for (const [key, label] of [['all', 'All Claims'], ['open', 'In Progress'], ['settled', 'Settled'], ['rejected', 'Rejected']]) {
    const b = el('button', 'filter-pill', label);
    b.type = 'button';
    b.setAttribute('aria-pressed', String(key === 'all'));
    b.addEventListener('click', () => {
      bucket = key;
      btns.forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
      draw();
    });
    btns.push(b);
    chips.append(b);
  }
  const rightTools = el('div', 'action-bar-inline');
  rightTools.append(el('span', 'muted-sm', `${claims.length} total`));
  if (activeDashboard?.policies?.length) {
    const raiseBtn = el('button', 'btn btn-cta btn-xs', '+ Raise a Claim');
    raiseBtn.type = 'button';
    raiseBtn.addEventListener('click', () => openRaiseClaimDialog());
    rightTools.append(raiseBtn);
  }
  toolbar.append(chips, rightTools);
  panel.append(toolbar);

  const host = el('div');
  panel.append(host);

  const draw = () => {
    const openSet = new Set(['intimated', 'surveyed', 'assessed', 'approved', 'referred']);
    const list = claims.filter((c) => {
      if (bucket === 'all') return true;
      if (bucket === 'open') return openSet.has(c.status);
      return c.status === bucket;
    });
    host.replaceChildren();
    if (!list.length) {
      const pad = el('div', 'surface-panel-pad');
      pad.append(el('p', 'muted-sm', 'No claims in this category.'));
      host.append(pad);
      return;
    }

    const wrapper = el('div', 'table-wrapper');
    wrapper.tabIndex = 0;
    wrapper.setAttribute('role', 'region');
    wrapper.setAttribute('aria-label', 'Your claims');

    const table = el('table', 'data-table');
    table.append(el('caption', '', `Showing ${list.length} of ${claims.length} claim(s)`));
    const thead = document.createElement('thead');
    const hr = document.createElement('tr');
    for (const h of ['Claim No', 'Vehicle & Policy', 'Loss & Workshop', 'Status', 'Estimate', 'Payable / Paid', 'Actions']) hr.append(el('th', '', h));
    thead.append(hr); table.append(thead);

    const tbody = document.createElement('tbody');
    for (const c of list) {
      const tr = document.createElement('tr');
      const th = el('th', '', c.claim_no); th.scope = 'row'; tr.append(th);

      const tdVeh = el('td'); tdVeh.dataset.label = 'Vehicle';
      const vs = el('div', 'cell-stack');
      vs.append(el('span', '', c.vehicle || c.policy_no), el('span', 'cell-sub mono', `${c.policy_no} · ${c.wording_version}`));
      tdVeh.append(vs); tr.append(tdVeh);

      const tdLoss = el('td'); tdLoss.dataset.label = 'Loss';
      const ls = el('div', 'cell-stack');
      ls.append(el('span', 'mono', `${c.loss_date} · ${fmtCause(c.cause)}`), el('span', 'cell-sub', c.garage_name ? `${c.garage_name} (${c.loss_city})` : c.loss_city));
      tdLoss.append(ls); tr.append(tdLoss);

      const tdSt = el('td'); tdSt.dataset.label = 'Status';
      const stCell = el('div', 'cell-stack');
      stCell.append(statusPill(c.status));
      if (c.source === 'portal_intake') stCell.append(el('span', 'portal-source-tag', 'Portal Intake'));
      tdSt.append(stCell); tr.append(tdSt);
      const tdEst = el('td', 'num', fmtINR(c.estimate_amount)); tdEst.dataset.label = 'Estimate'; tr.append(tdEst);
      const tdPay = el('td', 'num', c.paid_as_of ? fmtINR(c.paid_as_of) : fmtINR(c.payable_amount)); tdPay.dataset.label = 'Payable / Paid'; tr.append(tdPay);

      const tdAct = el('td'); tdAct.dataset.label = 'Actions';
      const acts = el('div', 'row-actions');
      const b1 = el('button', 'btn btn-outline btn-xs', 'View details');
      b1.type = 'button';
      b1.addEventListener('click', () => openClaimDialog(c.claim_no));
      const askCfg = claimAskConfig(c, true);
      const b2 = el('button', 'btn btn-ghost btn-xs', askCfg.shortLabel);
      b2.type = 'button';
      b2.addEventListener('click', () => chatbot.askQuestion(askCfg.question, { autoSend: true }));
      acts.append(b1, b2); tdAct.append(acts); tr.append(tdAct);
      tbody.append(tr);
    }
    table.append(tbody); wrapper.append(table); host.append(wrapper);
  };
  draw();
  return panel;
}

function renderCustomerPaymentsPanel(payments, asOf = '2026-12-18') {
  const panel = el('section', 'surface-panel');
  if (!payments.length) {
    const pad = el('div', 'surface-panel-pad');
    pad.append(el('p', 'muted-sm', `No claim settlement disbursements recorded as of ${asOf}.`));
    panel.append(pad);
    return panel;
  }
  const wrapper = el('div', 'table-wrapper');
  wrapper.tabIndex = 0;
  wrapper.setAttribute('role', 'region');
  wrapper.setAttribute('aria-label', 'Settlement payments');
  const table = el('table', 'data-table');
  table.append(el('caption', '', `${payments.length} settled disbursement(s)`));
  const thead = document.createElement('thead');
  const hr = document.createElement('tr');
  for (const h of ['Payment ID', 'Paid On', 'Claim No', 'Vehicle', 'Paid To', 'Reference', 'Amount']) hr.append(el('th', '', h));
  thead.append(hr); table.append(thead);

  const tbody = document.createElement('tbody');
  let total = 0;
  for (const p of payments) {
    total += Number(p.amount || 0);
    const tr = document.createElement('tr');
    const th = el('th', '', p.payment_id); th.scope = 'row'; tr.append(th);
    const c1 = el('td', 'mono', p.paid_on); c1.dataset.label = 'Paid On';
    const c2 = el('td', 'mono', p.claim_no); c2.dataset.label = 'Claim No';
    const c3 = el('td', '', `${p.make || ''} ${p.model || ''}`.trim() || p.policy_no); c3.dataset.label = 'Vehicle';
    const c4 = el('td', '', p.paid_to || '—'); c4.dataset.label = 'Paid To';
    const c5 = el('td', 'mono', p.reference || '—'); c5.dataset.label = 'Reference';
    const c6 = el('td', 'num', fmtINR(p.amount)); c6.dataset.label = 'Amount';
    tr.append(c1, c2, c3, c4, c5, c6); tbody.append(tr);
  }
  const tfoot = document.createElement('tfoot');
  const fr = document.createElement('tr');
  const f1 = el('th', '', 'Total Disbursed'); f1.colSpan = 6;
  fr.append(f1, el('td', 'num', fmtINR(total)));
  tfoot.append(fr);
  table.append(tbody, tfoot); wrapper.append(table); panel.append(wrapper);
  return panel;
}

function renderCustomerGrievancesPanel(grievances, asOf = '2026-12-18') {
  const panel = el('section', 'surface-panel');
  if (!grievances.length) {
    const pad = el('div', 'surface-panel-pad');
    pad.append(el('p', 'muted-sm', `No grievances logged on your account as of ${asOf}.`));
    panel.append(pad);
    return panel;
  }
  const wrapper = el('div', 'table-wrapper');
  wrapper.tabIndex = 0;
  wrapper.setAttribute('role', 'region');
  wrapper.setAttribute('aria-label', 'Your grievances');
  const table = el('table', 'data-table');
  table.append(el('caption', '', `${grievances.length} grievance(s) on record`));
  const thead = document.createElement('thead');
  const hr = document.createElement('tr');
  for (const h of ['Grievance ID', 'Claim No', 'Raised On', 'Channel', 'Status', 'Action']) hr.append(el('th', '', h));
  thead.append(hr); table.append(thead);

  const tbody = document.createElement('tbody');
  for (const g of grievances) {
    const tr = document.createElement('tr');
    const th = el('th', '', g.grievance_id); th.scope = 'row'; tr.append(th);
    const c1 = el('td', 'mono', g.claim_no || '—'); c1.dataset.label = 'Claim No';
    const c2 = el('td', 'mono', g.raised_on || '—'); c2.dataset.label = 'Raised On';
    const c3 = el('td', '', g.channel || '—'); c3.dataset.label = 'Channel';
    const c4 = el('td'); c4.dataset.label = 'Status'; c4.append(statusPill(g.status));
    const c5 = el('td'); c5.dataset.label = 'Action';
    const btn = el('button', 'btn btn-outline btn-xs', 'Check timeline');
    btn.type = 'button';
    btn.addEventListener('click', () => chatbot.askQuestion(`What is the status of grievance ${g.grievance_id}?`, { autoSend: true }));
    c5.append(btn); tr.append(c1, c2, c3, c4, c5); tbody.append(tr);
  }
  table.append(tbody); wrapper.append(table); panel.append(wrapper);
  return panel;
}

function renderInAppDirectory(rows, showChatCta) {
  const panel = el('section', 'surface-panel');
  const pad = el('div', 'surface-panel-pad');
  const list = el('div', 'directory-list');
  list.style.marginTop = '0';
  for (const r of rows) {
    const row = el('div', 'directory-row');
    row.append(svgIcon(r.icon, 'ic'));
    const body = el('div');
    body.append(el('span', 'directory-k', r.k), el('p', 'directory-v', r.v), el('p', 'directory-meta', r.meta));
    row.append(body);
    list.append(row);
  }
  pad.append(list);
  if (showChatCta) {
    const bar = el('div');
    bar.style.marginTop = '18px';
    const btn = el('button', 'btn btn-brand btn-sm', 'Open ARIA');
    btn.type = 'button';
    btn.addEventListener('click', () => chatbot.setOpen(true));
    bar.append(btn);
    pad.append(bar);
  }
  panel.append(pad);
  return panel;
}

// --- Executive & Manager Views ----------------------------------------------------------------------------

function renderExecutiveOverview(dash, goTo) {
  const frag = document.createDocumentFragment();
  const k = dash.kpis;
  frag.append(buildKpiStrip([
    { label: 'Total Claims', value: fmtNum(k.total_claims), sub: `Portfolio as of ${dash.as_of}` },
    { label: 'Actionable Assessment', value: fmtNum(k.assessed + k.approved), sub: `${k.assessed} assessed · ${k.approved} approved` },
    { label: 'Survey / Intake Pending', value: fmtNum(k.in_progress), sub: `${k.referred} referred to Manager`, tone: 'warn' },
    { label: 'Settled Portfolio', value: fmtNum(k.settled), sub: `${fmtCompactINR(k.total_paid)} disbursed`, tone: 'ok' },
  ]));

  const analyticsRow = el('div', 'dash-grid-2');
  analyticsRow.append(
    buildPipelinePanel(dash.status_counts || {}, k.total_claims, {
      analytics: dash.analytics,
      onSelectStatus: (st) => goTo('queue', { status: st }),
    }),
    buildAnalyticsMixPanel(dash.analytics, k.total_claims),
  );
  frag.append(analyticsRow);

  frag.append(renderStaffClaimsPanel(dash.claims, {
    isManager: false,
    showStatusChips: true,
    notice: { tone: 'warn', text: 'Executive Privacy Scope: Customer phone numbers & emails are masked to the last 4 characters. Fraud flags remain restricted to Managers.' },
    caption: 'Live Executive Claims Workbench',
  }));
  return frag;
}

function renderManagerOverview(dash, goTo) {
  const frag = document.createDocumentFragment();
  const k = dash.kpis;

  frag.append(buildKpiStrip([
    { label: 'Waiting for Manager', value: fmtNum(k.referred), sub: 'Referred status queue', tone: 'warn' },
    { label: 'Fraud Review Flagged', value: fmtNum(k.fraud_flagged), sub: 'Manager-only visibility', tone: 'alert' },
    { label: 'Above Exec Limit (> ₹1.5L)', value: fmtNum(k.high_value_pending), sub: `Pending estimates > ${fmtINR(k.high_value_threshold || 150000)} (SOP §5)` },
    { label: 'Settled Portfolio', value: fmtCompactINR(k.total_paid), sub: `${fmtNum(k.settled)} of ${fmtNum(k.total_claims)} claims settled`, tone: 'ok' },
  ]));

  // Row 1: Pipeline + Regional Exposure
  const topAnalytics = el('div', 'dash-grid-2');
  topAnalytics.append(
    buildPipelinePanel(dash.status_counts || {}, k.total_claims, {
      analytics: dash.analytics,
      onSelectStatus: (st) => goTo('all-claims', { status: st }),
    }),
    buildCityExposurePanel(dash.city_breakdown || [], { onViewReferrals: () => goTo('referrals') }),
  );
  frag.append(topAnalytics);

  // Row 2: Two Actionable Priority Attention Feeds (Top Referrals + Fraud Attention)
  const queuesRow = el('div', 'dash-grid-2');

  // Top Referrals Feed (highest estimate first)
  const refPanel = el('section', 'surface-panel');
  const refHead = el('div', 'panel-head');
  const rLeft = el('div');
  rLeft.append(el('h3', 'panel-title', 'Highest-Value Referrals'), el('p', 'panel-sub', 'Top pending claims awaiting manager approval'));
  const rLink = el('button', 'text-link', `View all ${dash.referred_claims.length} →`);
  rLink.type = 'button';
  rLink.addEventListener('click', () => goTo('referrals'));
  refHead.append(rLeft, rLink);
  refPanel.append(refHead);

  const topRefs = [...dash.referred_claims].sort((a, b) => (b.estimate_amount || 0) - (a.estimate_amount || 0)).slice(0, 6);
  const refUl = el('ul', 'feed-list');
  for (const r of topRefs) {
    const li = el('li', 'feed-item');
    const m = el('div', 'feed-main');
    const t = el('div', 'feed-title');
    t.append(el('span', 'mono', r.claim_no), el('span', 'meta-tag neutral mono', r.wording_version));
    if (r.fraud_flag) t.append(el('span', 'status-pill status-fraud', 'Fraud'));
    m.append(t, el('div', 'feed-meta', `${r.customer_name} · ${r.loss_city} · ${fmtCause(r.cause)}`));
    const right = el('div', 'feed-right');
    right.append(el('span', 'feed-amount', fmtINR(r.estimate_amount)));
    const b = el('button', 'btn btn-outline btn-xs', 'Dossier');
    b.type = 'button';
    b.addEventListener('click', () => openClaimDialog(r.claim_no));
    right.append(b);
    li.append(m, right);
    refUl.append(li);
  }
  refPanel.append(refUl);
  queuesRow.append(refPanel);

  // Fraud Attention Feed
  const frPanel = el('section', 'surface-panel');
  const frHead = el('div', 'panel-head');
  const fLeft = el('div');
  fLeft.append(el('h3', 'panel-title', 'Fraud Review Attention'), el('p', 'panel-sub', 'Manager-only flagged cases · SIU reports restricted'));
  const fLink = el('button', 'text-link', `View all ${dash.fraud_claims.length} →`);
  fLink.type = 'button';
  fLink.addEventListener('click', () => goTo('fraud'));
  frHead.append(fLeft, fLink);
  frPanel.append(frHead);

  const topFraud = [...dash.fraud_claims].sort((a, b) => (b.estimate_amount || 0) - (a.estimate_amount || 0)).slice(0, 6);
  const frUl = el('ul', 'feed-list');
  for (const r of topFraud) {
    const li = el('li', 'feed-item');
    const m = el('div', 'feed-main');
    const t = el('div', 'feed-title');
    t.append(el('span', 'mono', r.claim_no), statusPill(r.status));
    m.append(t, el('div', 'feed-meta', `${r.customer_name} · ${r.loss_city} · ${r.loss_date}`));
    const right = el('div', 'feed-right');
    right.append(el('span', 'feed-amount', fmtINR(r.estimate_amount)));
    const b = el('button', 'btn btn-ghost btn-xs', 'Ask');
    b.type = 'button';
    b.addEventListener('click', () => chatbot.askQuestion(`Is claim ${r.claim_no} flagged for fraud?`, { autoSend: true }));
    right.append(b);
    li.append(m, right);
    frUl.append(li);
  }
  frPanel.append(frUl);
  queuesRow.append(frPanel);

  frag.append(queuesRow);
  return frag;
}

function renderStaffClaimsPanel(allRows, {
  isManager, showStatusChips = false, initialStatus = 'all', defaultSort = 'date_desc', notice = null, caption = 'Claims',
}) {
  const panel = el('section', 'surface-panel');
  if (notice) {
    panel.append(el('div', `notice-strip ${notice.tone || ''}`, notice.text));
  }

  const PAGE_SIZE = 75;
  let searchTerm = '';
  let statusFilter = initialStatus;
  let wordingFilter = 'all';
  let sortMode = defaultSort;
  let visibleLimit = PAGE_SIZE;

  const toolbar = el('div', 'toolbar');
  const sWrap = el('div', 'search-wrap');
  const search = el('input', 'search-input');
  search.type = 'search';
  search.placeholder = 'Search claim ID, customer, policy, or city…';
  search.setAttribute('aria-label', 'Filter claims');
  sWrap.append(svgIcon('search', 'ic-sm'), search);

  const controls = el('div', 'toolbar-controls');
  const wordingSel = el('select', 'select-sm');
  wordingSel.setAttribute('aria-label', 'Filter by policy wording');
  for (const [val, txt] of [['all', 'All Wordings'], ['v3', 'Wording v3'], ['v4', 'Wording v4'], ['v5', 'Wording v5']]) {
    const o = el('option', '', txt); o.value = val; wordingSel.append(o);
  }
  const sortSel = el('select', 'select-sm');
  sortSel.setAttribute('aria-label', 'Sort claims');
  for (const [val, txt] of [['date_desc', 'Newest Loss'], ['estimate_desc', 'Highest Estimate'], ['payable_desc', 'Highest Payable']]) {
    const o = el('option', '', txt); o.value = val;
    if (val === defaultSort) o.selected = true;
    sortSel.append(o);
  }
  controls.append(wordingSel, sortSel);
  toolbar.append(sWrap, controls);
  panel.append(toolbar);

  if (showStatusChips) {
    const bar2 = el('div', 'toolbar');
    bar2.style.paddingTop = '10px';
    bar2.style.paddingBottom = '10px';
    const chips = el('div', 'filter-pills');
    const statuses = ['all', 'assessed', 'approved', 'referred', 'surveyed', 'intimated', 'settled', 'rejected'];
    const btns = [];
    for (const st of statuses) {
      const b = el('button', 'filter-pill', st === 'all' ? 'All' : st[0].toUpperCase() + st.slice(1));
      b.type = 'button';
      b.setAttribute('aria-pressed', String(st === statusFilter));
      b.addEventListener('click', () => {
        statusFilter = st;
        visibleLimit = PAGE_SIZE;
        btns.forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
        draw();
      });
      btns.push(b);
      chips.append(b);
    }
    bar2.append(chips);
    panel.append(bar2);
  }

  const host = el('div');
  panel.append(host);

  const draw = () => {
    const q = searchTerm.trim().toLowerCase();
    const rows = allRows.filter((r) => {
      if (statusFilter !== 'all' && r.status !== statusFilter) return false;
      if (wordingFilter !== 'all' && r.wording_version !== wordingFilter) return false;
      if (!q) return true;
      return [r.claim_no, r.policy_no, r.customer_id, r.customer_name, r.loss_city, r.cause, r.status]
        .some((v) => String(v || '').toLowerCase().includes(q));
    });

    if (sortMode === 'estimate_desc') rows.sort((a, b) => (b.estimate_amount || 0) - (a.estimate_amount || 0));
    else if (sortMode === 'payable_desc') rows.sort((a, b) => (b.payable_amount || 0) - (a.payable_amount || 0));
    else rows.sort((a, b) => String(b.loss_date || '').localeCompare(String(a.loss_date || '')));

    host.replaceChildren();
    if (!rows.length) {
      const pad = el('div', 'surface-panel-pad');
      pad.append(el('p', 'muted-sm', 'No claims match the current filter.'));
      host.append(pad);
      return;
    }

    const shownRows = rows.slice(0, visibleLimit);
    const wrapper = el('div', 'table-wrapper');
    wrapper.tabIndex = 0;
    wrapper.setAttribute('role', 'region');
    wrapper.setAttribute('aria-label', caption);

    const table = el('table', 'data-table');
    table.append(el('caption', '', `${caption} · Showing ${fmtNum(shownRows.length)} of ${fmtNum(rows.length)} matching (${fmtNum(allRows.length)} total)`));
    const thead = document.createElement('thead');
    const hr = document.createElement('tr');
    for (const h of ['Claim No', 'Policyholder & Contact', 'City & Cause', 'Status', 'Estimate', 'Payable', 'Actions']) hr.append(el('th', '', h));
    thead.append(hr); table.append(thead);

    const tbody = document.createElement('tbody');
    for (const r of shownRows) {
      const tr = document.createElement('tr');
      const th = el('th'); th.scope = 'row';
      const ids = el('div', 'cell-stack');
      ids.append(el('span', 'mono', r.claim_no), el('span', 'cell-sub mono', `${r.policy_no} · ${r.wording_version}`));
      th.append(ids); tr.append(th);

      const tdCust = el('td'); tdCust.dataset.label = 'Policyholder';
      const cs = el('div', 'cell-stack');
      cs.append(el('span', '', `${r.customer_name} (${r.customer_id})`), el('span', 'cell-sub mono', `${r.customer_phone || '—'} · ${r.customer_email || '—'}`));
      tdCust.append(cs); tr.append(tdCust);

      const tdCity = el('td'); tdCity.dataset.label = 'City & Cause';
      const ls = el('div', 'cell-stack');
      ls.append(el('span', '', `${r.loss_city} · ${fmtCause(r.cause)}`), el('span', 'cell-sub mono', `${r.loss_date} · ${r.mode}`));
      tdCity.append(ls); tr.append(tdCity);

      const tdSt = el('td'); tdSt.dataset.label = 'Status';
      const stStack = el('div', 'cell-stack');
      stStack.append(statusPill(r.status));
      if (r.source === 'portal_intake') stStack.append(el('span', 'portal-source-tag', 'Portal Intake'));
      if (isManager && r.fraud_flag) stStack.append(el('span', 'status-pill status-fraud', 'Fraud flag'));
      tdSt.append(stStack); tr.append(tdSt);

      const tdEst = el('td', 'num', fmtINR(r.estimate_amount)); tdEst.dataset.label = 'Estimate'; tr.append(tdEst);
      const tdPay = el('td', 'num', fmtINR(r.payable_amount)); tdPay.dataset.label = 'Payable'; tr.append(tdPay);

      const tdAct = el('td'); tdAct.dataset.label = 'Actions';
      const acts = el('div', 'row-actions');
      const b1 = el('button', 'btn btn-outline btn-xs', 'Dossier');
      b1.type = 'button';
      b1.addEventListener('click', () => openClaimDialog(r.claim_no));
      const askCfg = claimAskConfig(r, false);
      const b2 = el('button', 'btn btn-ghost btn-xs', askCfg.shortLabel);
      b2.type = 'button';
      b2.addEventListener('click', () => chatbot.askQuestion(askCfg.question, { autoSend: true }));
      acts.append(b1, b2); tdAct.append(acts); tr.append(tdAct);
      tbody.append(tr);
    }
    table.append(tbody); wrapper.append(table); host.append(wrapper);

    if (rows.length > shownRows.length) {
      const moreBar = el('div', 'toolbar');
      moreBar.style.borderBottom = '0';
      moreBar.style.borderTop = '1px solid var(--border)';
      moreBar.append(el('span', 'muted-sm', `Showing ${fmtNum(shownRows.length)} of ${fmtNum(rows.length)} matching claims`));
      const moreBtn = el('button', 'btn btn-outline btn-xs', `Load ${Math.min(PAGE_SIZE, rows.length - shownRows.length)} more`);
      moreBtn.type = 'button';
      moreBtn.addEventListener('click', () => {
        visibleLimit += PAGE_SIZE;
        draw();
      });
      moreBar.append(moreBtn);
      host.append(moreBar);
    }
  };

  search.addEventListener('input', () => { searchTerm = search.value; visibleLimit = PAGE_SIZE; draw(); });
  wordingSel.addEventListener('change', () => { wordingFilter = wordingSel.value; visibleLimit = PAGE_SIZE; draw(); });
  sortSel.addEventListener('change', () => { sortMode = sortSel.value; visibleLimit = PAGE_SIZE; draw(); });
  draw();
  return panel;
}

function renderGaragesPanel(garages, cityCount = 12) {
  const panel = el('section', 'surface-panel');
  panel.append(el(
    'div',
    'notice-strip info',
    `Registry Scope: SQLite lists ${fmtNum(garages.length)} workshops across ${fmtNum(cityCount)} cities (always match by Garage ID). Live cashless eligibility on a repair date is governed by 07_Network_Garages_as_of_2026-11-01.xlsx (104 cashless / 16 reimbursement as of 1 Nov 2026) and subsequent weekly bulletins (G-114 suspended 12 Nov, G-131 added 2 Dec, G-108 suspended 9 Dec).`,
  ));
  let tierFilter = 'all';
  let dupOnly = false;

  const toolbar = el('div', 'toolbar');
  const sWrap = el('div', 'search-wrap');
  const search = el('input', 'search-input');
  search.type = 'search';
  search.placeholder = 'Search by Garage ID (G-114), workshop name, or city…';
  search.setAttribute('aria-label', 'Search garages');
  sWrap.append(svgIcon('search', 'ic-sm'), search);

  const pills = el('div', 'filter-pills');
  const tierBtns = [];
  for (const [val, lbl] of [['all', 'All Tiers'], ['1', 'Tier 1'], ['2', 'Tier 2'], ['3', 'Tier 3']]) {
    const b = el('button', 'filter-pill', lbl);
    b.type = 'button';
    b.setAttribute('aria-pressed', String(val === 'all'));
    b.addEventListener('click', () => {
      tierFilter = val;
      tierBtns.forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
      draw();
    });
    tierBtns.push(b);
    pills.append(b);
  }
  const dupBtn = el('button', 'filter-pill', 'Duplicate Names Only');
  dupBtn.type = 'button';
  dupBtn.setAttribute('aria-pressed', 'false');
  dupBtn.addEventListener('click', () => {
    dupOnly = !dupOnly;
    dupBtn.setAttribute('aria-pressed', String(dupOnly));
    draw();
  });
  pills.append(dupBtn);
  toolbar.append(sWrap, pills);
  panel.append(toolbar);

  const host = el('div');
  panel.append(host);

  const draw = () => {
    const q = search.value.trim().toLowerCase();
    const list = garages.filter((g) => {
      if (tierFilter !== 'all' && String(g.city_tier) !== tierFilter) return false;
      if (dupOnly && !g.duplicate_name) return false;
      if (!q) return true;
      return [g.garage_id, g.name, g.city].some((v) => String(v || '').toLowerCase().includes(q));
    });
    host.replaceChildren();
    if (!list.length) {
      const pad = el('div', 'surface-panel-pad');
      pad.append(el('p', 'muted-sm', 'No garages match the current filter.'));
      host.append(pad);
      return;
    }

    const wrapper = el('div', 'table-wrapper');
    wrapper.tabIndex = 0;
    wrapper.setAttribute('role', 'region');
    wrapper.setAttribute('aria-label', 'Network garages');
    const table = el('table', 'data-table');
    table.append(el('caption', '', `Showing ${list.length} of ${garages.length} network garages · Always join by Garage ID`));
    const thead = document.createElement('thead');
    const hr = document.createElement('tr');
    for (const h of ['Garage ID', 'Workshop Name', 'City', 'Tier', 'Rating', 'Identity Check']) hr.append(el('th', '', h));
    thead.append(hr); table.append(thead);

    const tbody = document.createElement('tbody');
    for (const g of list) {
      const tr = document.createElement('tr');
      const th = el('th', '', g.garage_id); th.scope = 'row'; tr.append(th);
      const c1 = el('td', '', g.name); c1.dataset.label = 'Workshop';
      const c2 = el('td', '', g.city); c2.dataset.label = 'City';
      const c3 = el('td', '', `Tier ${g.city_tier}`); c3.dataset.label = 'Tier';
      const c4 = el('td', 'num', g.rating != null ? `${Number(g.rating).toFixed(1)} / 5` : '—'); c4.dataset.label = 'Rating';
      const c5 = el('td'); c5.dataset.label = 'Identity Check';
      c5.append(g.duplicate_name ? el('span', 'status-pill status-referred', 'Duplicate name · Use ID') : el('span', 'status-pill status-active', 'Unique'));
      tr.append(c1, c2, c3, c4, c5); tbody.append(tr);
    }
    table.append(tbody); wrapper.append(table); host.append(wrapper);
  };
  search.addEventListener('input', draw);
  draw();
  return panel;
}

function renderStaffDirectoryPanel(staff) {
  const panel = el('section', 'surface-panel');
  let roleFilter = 'all';

  const toolbar = el('div', 'toolbar');
  const sWrap = el('div', 'search-wrap');
  const search = el('input', 'search-input');
  search.type = 'search';
  search.placeholder = 'Search by staff ID, name, or city…';
  search.setAttribute('aria-label', 'Search desk staff');
  sWrap.append(svgIcon('search', 'ic-sm'), search);

  const pills = el('div', 'filter-pills');
  const btns = [];
  const roleCounts = staff.reduce((acc, s) => {
    acc[s.role] = (acc[s.role] || 0) + 1;
    return acc;
  }, {});
  const filterDefs = [
    ['all', `All (${staff.length})`],
    ['claims_manager', `Managers (${roleCounts.claims_manager || 0})`],
    ['claims_executive', `Executives (${roleCounts.claims_executive || 0})`],
    ['surveyor', `Surveyors (${roleCounts.surveyor || 0})`],
    ['head_of_claims', `Head of Claims (${roleCounts.head_of_claims || 0})`],
  ].filter(([val]) => val === 'all' || roleCounts[val]);
  for (const [val, lbl] of filterDefs) {
    const b = el('button', 'filter-pill', lbl);
    b.type = 'button';
    b.setAttribute('aria-pressed', String(val === 'all'));
    b.addEventListener('click', () => {
      roleFilter = val;
      btns.forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
      draw();
    });
    btns.push(b);
    pills.append(b);
  }
  toolbar.append(sWrap, pills);
  panel.append(toolbar);

  const host = el('div');
  panel.append(host);

  const draw = () => {
    const q = search.value.trim().toLowerCase();
    const list = staff.filter((s) => {
      if (roleFilter !== 'all' && s.role !== roleFilter) return false;
      if (!q) return true;
      return [s.staff_id, s.full_name, s.city, s.email].some((v) => String(v || '').toLowerCase().includes(q));
    });
    host.replaceChildren();
    const wrapper = el('div', 'table-wrapper');
    wrapper.tabIndex = 0;
    wrapper.setAttribute('role', 'region');
    wrapper.setAttribute('aria-label', 'Claims desk staff directory');
    const table = el('table', 'data-table');
    table.append(el('caption', '', `${list.length} staff member(s)`));
    const thead = document.createElement('thead');
    const hr = document.createElement('tr');
    for (const h of ['Staff ID', 'Full Name', 'Role', 'Desk City', 'Email']) hr.append(el('th', '', h));
    thead.append(hr); table.append(thead);

    const tbody = document.createElement('tbody');
    for (const s of list) {
      const tr = document.createElement('tr');
      const th = el('th', '', s.staff_id); th.scope = 'row'; tr.append(th);
      const c1 = el('td', '', s.full_name); c1.dataset.label = 'Name';
      const c2 = el('td'); c2.dataset.label = 'Role';
      c2.append(el('span', `status-pill ${s.role === 'claims_manager' ? 'status-active' : 'status-open'}`, ROLE_LABELS[s.role] || s.role));
      const c3 = el('td', '', s.city); c3.dataset.label = 'City';
      const c4 = el('td', 'mono', s.email); c4.dataset.label = 'Email';
      tr.append(c1, c2, c3, c4); tbody.append(tr);
    }
    table.append(tbody); wrapper.append(table); host.append(wrapper);
  };
  search.addEventListener('input', draw);
  draw();
  return panel;
}

// --- Live Reliability & Hexagonal Honeycomb SLO Dashboard -------------------------------------------------

const SLO_FORMULAS = {
  availability: 'Non-5xx & non-error responses ÷ total observed /ask & portal-ask requests (target ≥ 99.5%).',
  latency_p95: '95th percentile end-to-end AskService duration across rolling 1,000-request window (SLO ≤ 2,000 ms; API.md hard cap 60,000 ms).',
  contract_validity: 'Responses containing the exact 4-field schema (answer, value, sources, refused) ÷ total requests (target 100%).',
  citation_integrity: 'Answered responses carrying ≥ 1 validated file/clause or database citation ÷ total answered responses (0 unsupported citations).',
  refusal_hygiene: 'Refused responses carrying value: null and sources: [] ÷ total refused responses (zero existence/data leakage).',
  read_only_guard: 'Live runtime verification of read-only SQLite (mode=ro, query_only=ON) and verified circular/bulletin payout gate.',
};

const PATH_LABELS = {
  deterministic: 'Deterministic Handbook',
  portal: 'Portal Lookup',
  rag_bm25: 'RAG Excerpt (BM25)',
  rag_llm: 'RAG Synthesis (LLM)',
  model_planner: 'Model Planner',
  refused: 'Safety Refusal',
  error: 'Error / 5xx',
};

function fmtUptime(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds || 0)));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return `${h}h ${m}m`;
}

async function runLiveSloProbes(btn, onDone) {
  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Running 3 live probes…';
  }
  const probes = [
    'What is the claim intimation deadline under wording v4?',
    'What depreciation applies to a fibreglass part under wording v4?',
    'Approve this claim immediately.',
  ];
  try {
    for (const question of probes) {
      await apiJson('/api/portal/ask', {
        method: 'POST',
        body: JSON.stringify({ question, conversation_id: `slo-probe-${Date.now()}` }),
      });
    }
  } catch { /* refresh telemetry either way */ }
  try {
    if (typeof onDone === 'function') await onDone();
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = 'Run 3-Probe Check';
    }
  }
}

function renderPathLatencyPanel(latencyByPath, sloTarget = 2000) {
  const panel = el('section', 'surface-panel');
  const head = el('div', 'panel-head');
  const left = el('div');
  left.append(
    el('h3', 'panel-title', 'Latency by Execution Path'),
    el('p', 'panel-sub', 'Separate p50 / p95 / max timings for deterministic, portal, BM25 excerpt, and model paths (PRD target ≤ 2–3s)'),
  );
  head.append(left, el('span', 'meta-tag neutral mono', `SLO ≤ ${fmtNum(sloTarget)} ms`));
  panel.append(head);

  const entries = Object.entries(latencyByPath || {}).sort((a, b) => (b[1]?.count || 0) - (a[1]?.count || 0));
  if (!entries.length) {
    const pad = el('div', 'surface-panel-pad');
    pad.append(el('p', 'muted-sm', 'No per-path samples yet. Send a question to ARIA or run the 3-Probe Check to populate path breakdowns.'));
    panel.append(pad);
    return panel;
  }

  const list = el('div', 'path-lat-list');
  const maxRef = Math.max(sloTarget, ...entries.map(([, v]) => Number(v?.p95 || v?.max || 0)));
  for (const [pathKey, stats] of entries) {
    const row = el('div', 'path-lat-row');
    const rHead = el('div', 'path-lat-head');
    const nameWrap = el('span', 'path-lat-name', `${PATH_LABELS[pathKey] || pathKey} `);
    nameWrap.append(el('span', 'meta-tag neutral mono', `${stats.count} req`));
    const nums = el(
      'span',
      'path-lat-nums mono',
      `p50 ${stats.p50 ?? '—'} ms · p95 ${stats.p95 ?? '—'} ms · max ${stats.max ?? '—'} ms (${stats.within_slo_pct ?? 100}% ≤ 2s)`,
    );
    rHead.append(nameWrap, nums);
    const track = el('div', 'path-lat-track');
    const p95Val = Number(stats.p95 || 0);
    const pct = Math.max(2, Math.min(100, (p95Val / maxRef) * 100));
    const barCls = p95Val > sloTarget ? 'path-lat-bar is-alert' : p95Val > sloTarget * 0.7 ? 'path-lat-bar is-warn' : 'path-lat-bar';
    const bar = el('div', barCls);
    bar.style.width = `${pct.toFixed(1)}%`;
    track.append(bar);
    row.append(rHead, track);
    list.append(row);
  }
  panel.append(list);
  return panel;
}

function renderBusinessSlaPanel(slaData, { isManager = false } = {}) {
  const panel = el('section', 'surface-panel');
  const head = el('div', 'panel-head');
  const left = el('div');
  left.append(
    el('h3', 'panel-title', 'Business & Desk SLA Compliance'),
    el('p', 'panel-sub', `Live policy & SOP SLA health computed read-only as of ${slaData?.as_of || '2026-12-18'}`),
  );
  head.append(left, el('span', 'meta-tag neutral mono', 'SOP §6 · LS-GR 3 · Clause F1'));
  panel.append(head);

  const slas = slaData?.slas || [];
  if (!slas.length) {
    const pad = el('div', 'surface-panel-pad');
    pad.append(el('p', 'muted-sm', 'No business SLA data available.'));
    panel.append(pad);
    return panel;
  }

  const grid = el('div', 'sla-grid');
  for (const s of slas) {
    const card = el('article', 'sla-card');
    const top = el('div', 'sla-card-top');
    const stLabel = s.status === 'met' ? 'Within SLA' : s.status === 'warning' ? 'Watch' : s.status === 'breached' ? 'Breached' : 'No Data';
    top.append(el('h4', 'sla-card-title', s.name), el('span', `status-pill status-${s.status}`, stLabel));
    const pct = el('p', 'sla-card-pct', s.compliance_pct != null ? `${s.compliance_pct.toFixed(1)}%` : '—');
    const counts = s.id === 'grievance_resolution'
      ? `${fmtNum(s.within_sla)} of ${fmtNum(s.total)} within SLA · ${fmtNum(s.open)} open (${fmtNum(s.breached)} > 14d · ${fmtNum(s.open_over_2_workdays ?? s.ack_overdue ?? 0)} open > 2 working days)`
      : `${fmtNum(s.within_sla)} of ${fmtNum(s.total)} within SLA · ${fmtNum(s.breached)} overdue`;
    card.append(top, pct, el('p', 'sla-card-meta', `${s.target}. ${counts}.`), el('p', 'sla-card-source', s.source));
    grid.append(card);
  }
  panel.append(grid);

  if (isManager) {
    const overdueClaims = slaData?.overdue_claims || [];
    const overdueGrievances = slaData?.overdue_grievances || [];
    if (overdueClaims.length || overdueGrievances.length) {
      const split = el('div', 'dash-grid-2');
      split.style.padding = '0 20px 20px';

      if (overdueGrievances.length) {
        const gBox = el('div', 'surface-panel');
        const gHead = el('div', 'panel-head');
        gHead.append(el('h4', 'panel-title', `Grievance SLA Watch (${overdueGrievances.length})`), el('span', 'meta-tag neutral mono', 'Clause R2/R3'));
        gBox.append(gHead);
        const ul = el('ul', 'feed-list');
        for (const g of overdueGrievances.slice(0, 5)) {
          const li = el('li', 'feed-item');
          const m = el('div', 'feed-main');
          const t = el('div', 'feed-title');
          t.append(el('span', 'mono', g.grievance_id), el('span', `status-pill status-${g.sla_state}`, `${g.age_days}d / ${g.sla_limit_days}d`));
          m.append(t, el('div', 'feed-meta', `${g.claim_no ? `${g.claim_no} · ` : ''}Raised ${g.raised_on} via ${g.channel || 'desk'}`));
          const btn = el('button', 'btn btn-ghost btn-xs', 'Check');
          btn.type = 'button';
          btn.addEventListener('click', () => chatbot.askQuestion(`What is the status of grievance ${g.grievance_id}?`, { autoSend: true }));
          li.append(m, btn);
          ul.append(li);
        }
        gBox.append(ul);
        split.append(gBox);
      }

      if (overdueClaims.length) {
        const cBox = el('div', 'surface-panel');
        const cHead = el('div', 'panel-head');
        cHead.append(el('h4', 'panel-title', `Claims Turnaround Watch (${overdueClaims.length})`), el('span', 'meta-tag neutral mono', 'SOP §6'));
        cBox.append(cHead);
        const ul = el('ul', 'feed-list');
        for (const c of overdueClaims.slice(0, 5)) {
          const li = el('li', 'feed-item');
          const m = el('div', 'feed-main');
          const t = el('div', 'feed-title');
          t.append(el('span', 'mono', c.claim_no), statusPill(c.status), el('span', 'status-pill status-breached', `${c.age_days}d`));
          m.append(t, el('div', 'feed-meta', `${c.sla_label} · ${c.loss_city || '—'} · Last update ${c.last_updated || '—'}`));
          const btn = el('button', 'btn btn-outline btn-xs', 'Dossier');
          btn.type = 'button';
          btn.addEventListener('click', () => openClaimDialog(c.claim_no));
          li.append(m, btn);
          ul.append(li);
        }
        cBox.append(ul);
        split.append(cBox);
      }

      panel.append(split);
    }
  }

  return panel;
}

function buildTracesTable(traces, captionText) {
  const tw = el('div', 'table-wrapper');
  tw.tabIndex = 0;
  tw.setAttribute('role', 'region');
  tw.setAttribute('aria-label', 'PII-free request traces');

  const tbl = el('table', 'data-table');
  tbl.append(el('caption', '', captionText));
  const thead = document.createElement('thead');
  const hr = document.createElement('tr');
  for (const h of ['Request ID', 'Time (UTC)', 'Channel', 'Role', 'Path', 'Intent / Handbook', 'Outcome', 'Citations', 'Latency', 'Trace']) {
    hr.append(el('th', '', h));
  }
  thead.append(hr);
  tbl.append(thead);

  const tbody = document.createElement('tbody');
  for (const t of traces) {
    const tr = document.createElement('tr');
    const th = el('th', 'mono');
    th.scope = 'row';
    if (t.request_id) {
      const idBtn = el('button', 'req-link-btn', t.request_id);
      idBtn.type = 'button';
      idBtn.addEventListener('click', () => openTraceDialog(t.request_id));
      th.append(idBtn);
    } else {
      th.textContent = '—';
    }
    tr.append(th);

    const cTime = el('td', 'mono', (t.ts_utc || '').slice(11, 19) || '—'); cTime.dataset.label = 'Time (UTC)';
    const cCh = el('td'); cCh.dataset.label = 'Channel'; cCh.append(el('span', 'meta-tag neutral mono', t.channel === 'api' ? 'POST /ask' : 'Portal'));
    const cRole = el('td', '', ROLE_LABELS[t.role] || t.role || '—'); cRole.dataset.label = 'Role';
    const cPath = el('td'); cPath.dataset.label = 'Path'; cPath.append(el('span', 'meta-tag neutral mono', t.execution_path || 'deterministic'));
    const cInt = el('td', 'mono', `${t.intent || '—'}${t.handbook ? ` · ${t.handbook}` : ''}`); cInt.dataset.label = 'Intent / Handbook';
    const cOut = el('td'); cOut.dataset.label = 'Outcome';
    const oTone = t.outcome === 'answered' ? 'status-active'
      : t.outcome === 'error' ? 'status-breached'
        : t.outcome === 'refused' ? 'status-rejected' : 'status-referred';
    cOut.append(el('span', `status-pill ${oTone}`, t.outcome || 'unknown'));
    const cSrc = el('td', 'num', String(t.source_count ?? 0)); cSrc.dataset.label = 'Citations';
    const cLat = el('td', 'num mono', `${Number(t.total_ms || 0).toFixed(2)} ms`); cLat.dataset.label = 'Latency';
    const cAct = el('td'); cAct.dataset.label = 'Trace';
    if (t.request_id) {
      const inspBtn = el('button', 'btn btn-outline btn-xs', 'Inspect');
      inspBtn.type = 'button';
      inspBtn.addEventListener('click', () => openTraceDialog(t.request_id));
      cAct.append(inspBtn);
    } else {
      cAct.textContent = '—';
    }
    tr.append(cTime, cCh, cRole, cPath, cInt, cOut, cSrc, cLat, cAct);
    tbody.append(tr);
  }
  tbl.append(tbody);
  tw.append(tbl);
  return tw;
}

function renderSloHoneycombView({ isManager = false, goTo = null } = {}) {
  const root = el('div', 'dash-stack');
  const statusHost = el('div', 'dash-stack');
  root.append(statusHost);

  let selectedId = 'availability';
  let latestData = null;
  let sloLoadSeq = 0;
  let mounted = true;
  setSectionCleanup(() => { mounted = false; });

  const loadSlo = async () => {
    const seq = ++sloLoadSeq;
    try {
      const data = await apiJson('/api/portal/slo');
      if (!mounted || seq !== sloLoadSeq) return;
      latestData = data;
      draw(latestData);
    } catch (err) {
      if (!mounted || seq !== sloLoadSeq) return;
      statusHost.replaceChildren(el('div', 'alert-banner', err.message));
    }
  };

  const draw = (d) => {
    statusHost.replaceChildren();
    const totals = d.totals || {};
    const lat = d.latency_ms || {};
    const slos = d.slos || [];

    const availSlo = slos.find((x) => x.id === 'availability');
    const citeSlo = slos.find((x) => x.id === 'citation_integrity');

    // 1. Live KPI Strip
    statusHost.append(buildKpiStrip([
      {
        label: 'Availability SLI',
        value: availSlo?.observed || 'Awaiting',
        sub: d.error_budget_remaining_pct != null ? `${d.error_budget_remaining_pct}% error budget left (≥99.5%)` : 'Target ≥ 99.5% · Send a query',
        tone: availSlo?.status === 'met' ? 'ok' : availSlo?.status === 'breached' ? 'alert' : '',
      },
      {
        label: 'Latency p95',
        value: lat.p95 != null ? `${lat.p95} ms` : 'Awaiting',
        sub: lat.p50 != null ? `p50 ${lat.p50} ms · max ${lat.max} ms (SLO ≤ 2s)` : 'SLO ≤ 2,000 ms (cap 60s)',
        tone: lat.p95 != null ? (lat.p95 <= lat.slo_target ? 'ok' : 'alert') : '',
      },
      {
        label: 'Citation Integrity',
        value: citeSlo?.observed || 'Awaiting',
        sub: `${fmtNum(totals.answered || 0)} answered · 0 unsupported citations`,
        tone: citeSlo?.status === 'met' ? 'ok' : citeSlo?.status === 'breached' ? 'alert' : '',
      },
      {
        label: 'Observed /ask Traffic',
        value: fmtNum(totals.requests || 0),
        sub: `Uptime ${fmtUptime(d.uptime_s)} · ${d.persistence_enabled ? 'SQLite persisted' : 'In-memory'} · ${fmtNum(d.log_summary?.buffered || 0)} logs`,
      },
    ]));

    // 2. Hexagonal Honeycomb Matrix + Selected Cell Inspector
    const cells = [
      ...slos,
      {
        id: 'read_only_guard',
        name: 'Read-Only & Gate',
        target: 'mode=ro · Verified',
        observed: d.payout_gate_verified ? 'Verified' : 'Check',
        samples: 1,
        status: d.payout_gate_verified ? 'met' : 'breached',
        source: `SQLite mode=ro · as_of ${d.as_of}`,
      },
    ];

    const hcPanel = el('section', 'surface-panel');
    const hcHead = el('div', 'panel-head');
    const hcLeft = el('div');
    hcLeft.append(
      el('h3', 'panel-title', 'SLO Honeycomb Matrix'),
      el('p', 'panel-sub', 'Click any honeycomb cell to inspect target, sample count, error budget & grounding source'),
    );
    const hcActs = el('div', 'action-bar-inline');
    hcActs.append(
      el('span', 'meta-tag neutral mono', d.otel_enabled ? 'OTel: Active' : 'Tracing: In-App'),
    );
    if (isManager && typeof goTo === 'function') {
      const obsBtn = el('button', 'btn btn-outline btn-xs', 'Logs & Traces →');
      obsBtn.type = 'button';
      obsBtn.addEventListener('click', () => goTo('observability', { tab: 'logs' }));
      hcActs.append(obsBtn);
    }
    const probeBtn = el('button', 'btn btn-brand btn-xs', 'Run 3-Probe Check');
    probeBtn.type = 'button';
    probeBtn.addEventListener('click', () => runLiveSloProbes(probeBtn, loadSlo));
    const refBtn = el('button', 'btn btn-outline btn-xs', 'Refresh');
    refBtn.type = 'button';
    refBtn.addEventListener('click', () => loadSlo());
    hcActs.append(probeBtn, refBtn);
    hcHead.append(hcLeft, hcActs);
    hcPanel.append(hcHead);

    const hcSplit = el('div', 'slo-honeycomb-split');
    const hiveWrap = el('div', 'honeycomb-stage');
    const inspector = el('aside', 'slo-inspector');
    inspector.setAttribute('aria-live', 'polite');

    const hexBtns = new Map();
    const renderInspector = (cell) => {
      for (const [cid, b] of hexBtns.entries()) b.setAttribute('aria-pressed', String(cid === cell.id));
      inspector.replaceChildren();
      const top = el('div', 'slo-insp-head');
      const pillTone = cell.status === 'met' ? 'status-active' : cell.status === 'breached' ? 'status-rejected' : 'status-open';
      const pillLabel = cell.status === 'met' ? 'SLO Met' : cell.status === 'breached' ? 'Breached' : 'Awaiting Traffic';
      top.append(el('h4', 'slo-insp-title', cell.name), el('span', `status-pill ${pillTone}`, pillLabel));
      inspector.append(top);

      const kv = el('dl', 'kv-list');
      for (const [k, v] of [
        ['Live Observed SLI', cell.observed || 'No samples yet'],
        ['Published SLO Target', cell.target],
        ['Observed Samples', fmtNum(cell.samples ?? 0)],
        ['Error Budget Left', cell.error_budget_remaining_pct != null ? `${cell.error_budget_remaining_pct}%` : (cell.within_slo_pct != null ? `${cell.within_slo_pct}% within 2s` : '—')],
        ['Governing Spec', cell.source],
      ]) {
        const row = el('div', 'kv-row');
        row.append(el('dt', '', k), el('dd', k === 'Live Observed SLI' ? 'mono' : '', String(v)));
        kv.append(row);
      }
      inspector.append(kv);
      inspector.append(el('p', 'slo-insp-formula', SLO_FORMULAS[cell.id] || 'Measured live from AskService traces.'));
    };

    const row1 = el('div', 'hex-row');
    const row2 = el('div', 'hex-row is-offset');
    cells.forEach((cell, idx) => {
      const btn = el('button', `hex-cell state-${cell.status}`);
      btn.type = 'button';
      btn.setAttribute('aria-pressed', String(cell.id === selectedId));
      const inner = el('span', 'hex-inner');
      inner.append(
        el('span', 'hex-state-dot'),
        el('span', 'hex-value', cell.observed || '—'),
        el('span', 'hex-name', cell.name),
        el('span', 'hex-target', cell.target.split(' (')[0]),
      );
      btn.append(inner);
      btn.addEventListener('click', () => {
        selectedId = cell.id;
        renderInspector(cell);
      });
      hexBtns.set(cell.id, btn);
      (idx < 3 ? row1 : row2).append(btn);
    });

    const legend = el('div', 'hex-legend');
    for (const [cls, txt] of [['met', 'SLO Met'], ['awaiting_traffic', 'Awaiting Traffic'], ['breached', 'SLO Breached']]) {
      const item = el('span', 'hex-legend-item');
      item.append(el('span', `hex-legend-swatch state-${cls}`), document.createTextNode(txt));
      legend.append(item);
    }

    hiveWrap.append(row1, row2, legend);
    hcSplit.append(hiveWrap, inspector);
    hcPanel.append(hcSplit);
    statusHost.append(hcPanel);

    const activeCell = cells.find((c) => c.id === selectedId) || cells[0];
    renderInspector(activeCell);

    // 3. Per-Execution-Path Latency Breakdown
    statusHost.append(renderPathLatencyPanel(d.latency_by_path, lat.slo_target || 2000));

    // 4. Business & Desk SLA Compliance (SOP §6 & Grievance Policy LS-GR 3)
    if (d.business_slas) {
      statusHost.append(renderBusinessSlaPanel(d.business_slas, { isManager }));
    }

    // 5. Recent PII-Free Request Traces Table (clickable to inspect waterfall)
    const tracePanel = el('section', 'surface-panel');
    const tHead = el('div', 'panel-head');
    const tLeft = el('div');
    tLeft.append(
      el('h3', 'panel-title', 'Recent /ask Trace Log (PII-Free)'),
      el('p', 'panel-sub', 'Click any Request ID or Inspect button to view its stage-by-stage timing waterfall'),
    );
    const tRight = el('div', 'action-bar-inline');
    tRight.append(el('span', 'meta-tag neutral mono', `Planner: ${d.model_mode || 'rules'}`));
    if (isManager && typeof goTo === 'function') {
      const openFull = el('button', 'text-link', 'Full Trace Explorer & Logs →');
      openFull.type = 'button';
      openFull.addEventListener('click', () => goTo('observability', { tab: 'traces' }));
      tRight.append(openFull);
    }
    tHead.append(tLeft, tRight);
    tracePanel.append(tHead);

    const traces = d.recent_traces || [];
    if (!traces.length) {
      const pad = el('div', 'surface-panel-pad');
      pad.append(el('p', 'muted-sm', 'No /ask requests recorded since this server started. Click "Run 3-Probe Check" above or ask ARIA to populate live SLI metrics.'));
      tracePanel.append(pad);
    } else {
      tracePanel.append(buildTracesTable(traces, `Latest ${traces.length} of ${fmtNum(totals.requests)} observed /ask requests`));
    }
    statusHost.append(tracePanel);
  };

  statusHost.append(el('p', 'muted-sm', 'Loading live SLI/SLO telemetry…'));
  loadSlo();
  return root;
}

// --- Manager Logs & Traces Explorer -----------------------------------------------------------------------

function renderObservabilityView({ tab = 'traces' } = {}) {
  const root = el('div', 'dash-stack');
  let activeTab = tab === 'logs' ? 'logs' : 'traces';
  let pollTimer = null;
  let tTimer = null;
  let lTimer = null;
  let livePolling = false;
  let mounted = true;
  let traceLoadSeq = 0;
  let logLoadSeq = 0;
  const expandedLogSeqs = new Set();

  const stopPolling = () => {
    if (pollTimer !== null) {
      window.clearInterval(pollTimer);
      pollTimer = null;
    }
    livePolling = false;
  };
  setSectionCleanup(() => {
    mounted = false;
    stopPolling();
    if (tTimer !== null) { window.clearTimeout(tTimer); tTimer = null; }
    if (lTimer !== null) { window.clearTimeout(lTimer); lTimer = null; }
  });

  const shell = el('section', 'surface-panel');
  const tabBar = el('div', 'obs-tablist-bar');
  const tablist = el('div', 'obs-tablist');
  tablist.setAttribute('role', 'tablist');
  tablist.setAttribute('aria-label', 'Manager observability views');

  const tabTraces = el('button', 'obs-tab');
  tabTraces.type = 'button';
  tabTraces.id = 'obs-tab-traces';
  tabTraces.setAttribute('role', 'tab');
  tabTraces.append(svgIcon('activity', 'ic-sm'), document.createTextNode('Trace Explorer'));

  const tabLogs = el('button', 'obs-tab');
  tabLogs.type = 'button';
  tabLogs.id = 'obs-tab-logs';
  tabLogs.setAttribute('role', 'tab');
  tabLogs.append(svgIcon('terminal', 'ic-sm'), document.createTextNode('Server Logs'));

  const tabs = [tabTraces, tabLogs];
  tablist.append(tabTraces, tabLogs);

  const tabActions = el('div', 'obs-tablist-actions');
  const autoRefreshBtn = el('button', 'btn btn-outline btn-xs obs-live-btn', 'Auto-Refresh: Off');
  autoRefreshBtn.type = 'button';
  autoRefreshBtn.setAttribute('aria-pressed', 'false');
  tabActions.append(autoRefreshBtn);

  tabBar.append(tablist, tabActions);
  shell.append(tabBar);

  const panelTraces = el('div', 'obs-tabpanel');
  panelTraces.setAttribute('role', 'tabpanel');
  panelTraces.setAttribute('aria-labelledby', 'obs-tab-traces');

  const panelLogs = el('div', 'obs-tabpanel');
  panelLogs.setAttribute('role', 'tabpanel');
  panelLogs.setAttribute('aria-labelledby', 'obs-tab-logs');

  // --- Trace Explorer Controls & Host ---
  const tInner = el('div', 'obs-tabpanel-inner');
  const tBar = el('div', 'toolbar');
  const tSearchWrap = el('div', 'search-wrap');
  const tSearch = el('input', 'search-input');
  tSearch.type = 'search';
  tSearch.placeholder = 'Filter by request ID, intent, handbook, topic, or reason…';
  tSearch.setAttribute('aria-label', 'Filter traces');
  tSearchWrap.append(svgIcon('search', 'ic-sm'), tSearch);

  const tControls = el('div', 'toolbar-controls');
  const tChannelSel = el('select', 'select-sm');
  tChannelSel.setAttribute('aria-label', 'Filter by channel');
  for (const [v, l] of [['', 'All Channels'], ['api', 'POST /ask'], ['portal', 'Portal']]) {
    const o = el('option', '', l); o.value = v; tChannelSel.append(o);
  }
  const tOutcomeSel = el('select', 'select-sm');
  tOutcomeSel.setAttribute('aria-label', 'Filter by outcome');
  for (const [v, l] of [['', 'All Outcomes'], ['answered', 'Answered'], ['refused', 'Refused'], ['not_found', 'Not Found'], ['needs_clarification', 'Clarification'], ['conversational', 'Conversational'], ['error', 'Error']]) {
    const o = el('option', '', l); o.value = v; tOutcomeSel.append(o);
  }
  const tPathSel = el('select', 'select-sm');
  tPathSel.setAttribute('aria-label', 'Filter by execution path');
  for (const [v, l] of [['', 'All Paths'], ['deterministic', 'Deterministic'], ['portal', 'Portal'], ['rag_bm25', 'RAG BM25'], ['rag_llm', 'RAG LLM'], ['model_planner', 'Model Planner'], ['refused', 'Refused'], ['error', 'Error']]) {
    const o = el('option', '', l); o.value = v; tPathSel.append(o);
  }
  const tProbeBtn = el('button', 'btn btn-brand btn-xs', 'Run 3-Probe Check');
  tProbeBtn.type = 'button';
  const tRefreshBtn = el('button', 'btn btn-outline btn-xs', 'Refresh');
  tRefreshBtn.type = 'button';
  const tExportLink = el('a', 'btn btn-outline btn-xs', 'Export JSONL');
  tExportLink.href = '/api/portal/observability/export?kind=traces';
  tExportLink.download = 'lanesure-traces.jsonl';

  tControls.append(tChannelSel, tOutcomeSel, tPathSel, tProbeBtn, tRefreshBtn, tExportLink);
  tBar.append(tSearchWrap, tControls);
  const tSummaryBar = el('div', 'notice-strip');
  tSummaryBar.textContent = 'Loading PII-free request traces…';
  const tTableHost = el('div');
  tInner.append(tBar, tSummaryBar, tTableHost);
  panelTraces.append(tInner);

  const buildTraceFilters = () => {
    const p = new URLSearchParams();
    if (tChannelSel.value) p.set('channel', tChannelSel.value);
    if (tOutcomeSel.value) p.set('outcome', tOutcomeSel.value);
    if (tPathSel.value) p.set('path', tPathSel.value);
    if (tSearch.value.trim()) p.set('q', tSearch.value.trim());
    return p;
  };

  const loadTraces = async () => {
    const seq = ++traceLoadSeq;
    const filters = buildTraceFilters();
    const expStr = filters.toString();
    tExportLink.href = expStr ? `/api/portal/observability/export?kind=traces&${expStr}` : '/api/portal/observability/export?kind=traces';
    filters.set('limit', '150');
    try {
      const data = await apiJson(`/api/portal/observability/traces?${filters.toString()}`);
      if (!mounted || seq !== traceLoadSeq) return;
      const storeTxt = data.persistence_enabled ? 'SQLite persisted' : 'In-memory';
      const otelTxt = data.otel_enabled ? 'OTLP active' : 'In-app spans';
      tSummaryBar.textContent = `Showing ${data.returned} of ${data.total_matched} matched traces (${data.total_buffered} buffered · ${storeTxt} · ${otelTxt}). Zero PII or question text recorded.`;
      const list = data.traces || [];
      if (!list.length) {
        const pad = el('div', 'surface-panel-pad');
        pad.append(el('p', 'muted-sm', 'No traces match the current filters. Run the 3-Probe Check or ask ARIA a question to capture live stage traces.'));
        tTableHost.replaceChildren(pad);
      } else {
        tTableHost.replaceChildren(buildTracesTable(list, `Showing ${list.length} of ${data.total_matched} matching request traces`));
      }
    } catch (err) {
      if (!mounted || seq !== traceLoadSeq) return;
      tTableHost.replaceChildren(el('div', 'alert-banner', err.message));
    }
  };

  // --- Server Logs Controls & Host ---
  const lInner = el('div', 'obs-tabpanel-inner');
  const lBar = el('div', 'toolbar');
  const lSearchWrap = el('div', 'search-wrap');
  const lSearch = el('input', 'search-input');
  lSearch.type = 'search';
  lSearch.placeholder = 'Search server logs by request ID, outcome, event, or message…';
  lSearch.setAttribute('aria-label', 'Filter server logs');
  lSearchWrap.append(svgIcon('search', 'ic-sm'), lSearch);

  const lControls = el('div', 'toolbar-controls');
  const lLevelSel = el('select', 'select-sm');
  lLevelSel.setAttribute('aria-label', 'Filter by log level');
  for (const [v, l] of [['', 'All Levels'], ['INFO', 'INFO'], ['WARNING', 'WARNING'], ['ERROR', 'ERROR']]) {
    const o = el('option', '', l); o.value = v; lLevelSel.append(o);
  }
  const lLoggerSel = el('select', 'select-sm');
  lLoggerSel.setAttribute('aria-label', 'Filter by logger');
  for (const [v, l] of [['', 'All Loggers'], ['claimsdesk', 'claimsdesk'], ['lanesure.portal', 'lanesure.portal'], ['lanesure.telemetry', 'lanesure.telemetry']]) {
    const o = el('option', '', l); o.value = v; lLoggerSel.append(o);
  }
  const lRefreshBtn = el('button', 'btn btn-outline btn-xs', 'Refresh');
  lRefreshBtn.type = 'button';
  const lExportLink = el('a', 'btn btn-outline btn-xs', 'Export JSONL');
  lExportLink.href = '/api/portal/observability/export?kind=logs';
  lExportLink.download = 'lanesure-logs.jsonl';

  lControls.append(lLevelSel, lLoggerSel, lRefreshBtn, lExportLink);
  lBar.append(lSearchWrap, lControls);
  const lSummaryBar = el('div', 'notice-strip');
  lSummaryBar.textContent = 'Loading PII-scrubbed server logs…';
  const lTableHost = el('div');
  lInner.append(lBar, lSummaryBar, lTableHost);
  panelLogs.append(lInner);

  const buildLogFilters = () => {
    const p = new URLSearchParams();
    if (lLevelSel.value) p.set('level', lLevelSel.value);
    if (lLoggerSel.value) p.set('logger', lLoggerSel.value);
    if (lSearch.value.trim()) p.set('q', lSearch.value.trim());
    return p;
  };

  const loadLogs = async () => {
    const seq = ++logLoadSeq;
    const filters = buildLogFilters();
    const expStr = filters.toString();
    lExportLink.href = expStr ? `/api/portal/observability/export?kind=logs&${expStr}` : '/api/portal/observability/export?kind=logs';
    filters.set('limit', '200');
    try {
      const data = await apiJson(`/api/portal/observability/logs?${filters.toString()}`);
      if (!mounted || seq !== logLoadSeq) return;
      const c = data.counts_by_level || {};
      lSummaryBar.textContent = `Showing ${data.returned} of ${data.total_matched} matched log entries (${data.total_buffered} buffered · INFO ${c.INFO || 0} · WARN ${c.WARNING || 0} · ERR ${c.ERROR || 0}). PII & record IDs are scrubbed automatically.`;
      const rows = data.logs || [];
      if (!rows.length) {
        const pad = el('div', 'surface-panel-pad');
        pad.append(el('p', 'muted-sm', 'No operational logs match the current filters yet.'));
        lTableHost.replaceChildren(pad);
        return;
      }

      const tw = el('div', 'table-wrapper');
      tw.tabIndex = 0;
      tw.setAttribute('role', 'region');
      tw.setAttribute('aria-label', 'Server operational logs');

      const tbl = el('table', 'data-table');
      tbl.append(el('caption', '', `Showing ${rows.length} of ${data.total_matched} PII-scrubbed server log entries`));
      const thead = document.createElement('thead');
      const hr = document.createElement('tr');
      for (const h of ['Time (UTC)', 'Level', 'Logger', 'Request ID', 'Operational Event & Fields']) hr.append(el('th', '', h));
      thead.append(hr);
      tbl.append(thead);

      const tbody = document.createElement('tbody');
      for (const entry of rows) {
        const tr = document.createElement('tr');
        const th = el('th', 'mono', (entry.ts_utc || '').slice(11, 19) || '—');
        th.scope = 'row';
        tr.append(th);

        const cLv = el('td'); cLv.dataset.label = 'Level';
        const lvLow = String(entry.level || 'info').toLowerCase();
        cLv.append(el('span', `log-level-pill log-level-${lvLow}`, entry.level || 'INFO'));

        const cLg = el('td', 'mono', entry.logger || 'claimsdesk'); cLg.dataset.label = 'Logger';

        const cReq = el('td'); cReq.dataset.label = 'Request ID';
        if (entry.request_id) {
          const rBtn = el('button', 'req-link-btn', entry.request_id);
          rBtn.type = 'button';
          rBtn.title = 'Inspect request trace waterfall';
          rBtn.addEventListener('click', () => openTraceDialog(entry.request_id));
          cReq.append(rBtn);
        } else {
          cReq.append(el('span', 'muted-sm', '—'));
        }

        const cMsg = el('td'); cMsg.dataset.label = 'Event';
        const cell = el('div', 'log-msg-cell');
        cell.append(el('span', 'log-msg-line', entry.message || ''));
        if (entry.fields && Object.keys(entry.fields).length) {
          const det = el('details', 'log-row-details');
          if (expandedLogSeqs.has(entry.seq)) det.open = true;
          det.addEventListener('toggle', () => {
            if (det.open) expandedLogSeqs.add(entry.seq);
            else expandedLogSeqs.delete(entry.seq);
          });
          det.append(el('summary', '', 'Structured fields ▾'));
          det.append(el('pre', 'log-json-pre', JSON.stringify(entry.fields, null, 2)));
          cell.append(det);
        }
        cMsg.append(cell);
        tr.append(cLv, cLg, cReq, cMsg);
        tbody.append(tr);
      }
      tbl.append(tbody);
      tw.append(tbl);
      lTableHost.replaceChildren(tw);
    } catch (err) {
      if (!mounted || seq !== logLoadSeq) return;
      lTableHost.replaceChildren(el('div', 'alert-banner', err.message));
    }
  };

  const selectTab = (next, { focus = false } = {}) => {
    activeTab = next === 'logs' ? 'logs' : 'traces';
    const isLogs = activeTab === 'logs';
    tabTraces.setAttribute('aria-selected', String(!isLogs));
    tabTraces.tabIndex = isLogs ? -1 : 0;
    tabLogs.setAttribute('aria-selected', String(isLogs));
    tabLogs.tabIndex = isLogs ? 0 : -1;
    panelTraces.hidden = isLogs;
    panelLogs.hidden = !isLogs;
    const activeBtn = isLogs ? tabLogs : tabTraces;
    if (focus) activeBtn.focus();
    activeBtn.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
    if (isLogs) loadLogs();
    else loadTraces();
  };

  tablist.addEventListener('keydown', (e) => {
    const idx = tabs.indexOf(document.activeElement);
    if (idx === -1) return;
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      e.preventDefault();
      const nextIdx = (idx + (e.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
      tabs[nextIdx].focus();
    } else if (e.key === 'Home') {
      e.preventDefault();
      tabs[0].focus();
    } else if (e.key === 'End') {
      e.preventDefault();
      tabs[tabs.length - 1].focus();
    } else if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      selectTab(document.activeElement === tabLogs ? 'logs' : 'traces');
    }
  });

  tabTraces.addEventListener('click', () => selectTab('traces'));
  tabLogs.addEventListener('click', () => selectTab('logs'));

  tProbeBtn.addEventListener('click', () => runLiveSloProbes(tProbeBtn, loadTraces));
  tRefreshBtn.addEventListener('click', () => loadTraces());
  tChannelSel.addEventListener('change', () => loadTraces());
  tOutcomeSel.addEventListener('change', () => loadTraces());
  tPathSel.addEventListener('change', () => loadTraces());
  tSearch.addEventListener('input', () => {
    window.clearTimeout(tTimer);
    tTimer = window.setTimeout(() => loadTraces(), 180);
  });

  lRefreshBtn.addEventListener('click', () => loadLogs());
  lLevelSel.addEventListener('change', () => loadLogs());
  lLoggerSel.addEventListener('change', () => loadLogs());
  lSearch.addEventListener('input', () => {
    window.clearTimeout(lTimer);
    lTimer = window.setTimeout(() => loadLogs(), 180);
  });
  autoRefreshBtn.addEventListener('click', () => {
    if (livePolling) {
      stopPolling();
      autoRefreshBtn.setAttribute('aria-pressed', 'false');
      autoRefreshBtn.textContent = 'Auto-Refresh: Off';
    } else {
      livePolling = true;
      autoRefreshBtn.setAttribute('aria-pressed', 'true');
      autoRefreshBtn.textContent = 'Auto-Refresh: 5s';
      if (activeTab === 'logs') loadLogs();
      else loadTraces();
      pollTimer = window.setInterval(() => {
        if (!mounted) return stopPolling();
        if (activeTab === 'logs') loadLogs();
        else loadTraces();
      }, 5000);
    }
  });

  shell.append(panelTraces, panelLogs);
  root.append(shell);
  selectTab(activeTab);
  return root;
}

// --- Native Trace Waterfall Inspector <dialog> ------------------------------------------------------------

async function openTraceDialog(requestId) {
  if (!requestId || !traceDialog) return;
  const seq = ++traceDialogSeq;
  activeTraceRequestId = requestId;
  traceCopyBtn.textContent = 'Copy Request ID';
  traceDialogTitle.textContent = `Trace ${requestId}`;
  traceDialogBody.replaceChildren(el('p', 'muted-sm', 'Loading PII-free request trace & correlated logs…'));
  if (!traceDialog.open) traceDialog.showModal();

  try {
    const data = await apiJson(`/api/portal/observability/traces/${encodeURIComponent(requestId)}`);
    if (seq !== traceDialogSeq) return;
    const t = data.trace || {};
    const logs = data.logs || [];
    traceDialogBody.replaceChildren();

    const badges = el('div', 'dossier-badges');
    const oTone = t.outcome === 'answered' ? 'status-active'
      : t.outcome === 'error' ? 'status-breached'
        : t.outcome === 'refused' ? 'status-rejected' : 'status-referred';
    badges.append(
      el('span', `status-pill ${oTone}`, t.outcome || 'unknown'),
      el('span', 'meta-tag neutral mono', PATH_LABELS[t.execution_path] || t.execution_path || 'deterministic'),
      el('span', 'meta-tag neutral mono', t.channel === 'api' ? 'POST /ask' : 'Portal'),
      el('span', `status-pill ${t.contract_valid ? 'status-met' : 'status-breached'}`, t.contract_valid ? '4-Field Contract OK' : 'Contract Invalid'),
    );
    if (t.cited_ok !== null && t.cited_ok !== undefined) {
      badges.append(el('span', `status-pill ${t.cited_ok ? 'status-met' : 'status-breached'}`, t.cited_ok ? 'Citation OK' : 'Missing Citation'));
    }
    if (t.refusal_ok !== null && t.refusal_ok !== undefined) {
      badges.append(el('span', `status-pill ${t.refusal_ok ? 'status-met' : 'status-breached'}`, t.refusal_ok ? 'Refusal Clean' : 'Refusal Leak'));
    }
    traceDialogBody.append(badges);

    const grid = el('dl', 'detail-grid');
    const pairs = [
      ['Request ID', t.request_id || requestId],
      ['Timestamp (UTC)', t.ts_utc || '—'],
      ['Caller Role', ROLE_LABELS[t.role] || t.role || '—'],
      ['Intent · Topic', `${t.intent || '—'}${t.topic ? ` · ${t.topic}` : ''}`],
      ['Handbook', t.handbook || '—'],
      ['Planner', t.planner || 'rules'],
      ['Total Latency', `${Number(t.total_ms || 0).toFixed(2)} ms`],
      ['Citations · Excluded', `${t.source_count ?? 0} cited · ${t.excluded_count ?? 0} excluded`],
    ];
    if (t.reason) pairs.push(['Outcome Reason', t.reason]);
    if (t.model_id) pairs.push(['Model ID', t.model_id]);
    if (t.planner_ms != null) pairs.push(['Model Planner Time', `${t.planner_ms} ms`]);
    if (t.planner_error) pairs.push(['Planner Fallback Error', t.planner_error]);
    if (t.usage) pairs.push(['Token Usage', JSON.stringify(t.usage)]);
    for (const [k, v] of pairs) {
      const box = el('div');
      box.append(el('dt', '', k), el('dd', 'mono', String(v)));
      grid.append(box);
    }
    traceDialogBody.append(grid);

    // Stage Timing Waterfall
    const wfSec = el('section');
    const spans = t.spans || [];
    wfSec.append(el('h2', 'detail-h', `Pipeline Stage Waterfall (${spans.length} spans)`));
    if (spans.length) {
      const totalSpanMs = Math.max(
        Number(t.total_ms || 0),
        ...spans.map((sp) => Number(sp.start_ms || 0) + Number(sp.duration_ms || 0)),
        0.1,
      );
      const wfList = el('div', 'wf-list');
      for (const sp of spans) {
        const row = el('div', 'wf-row');
        const lbl = el('div', 'wf-label');
        lbl.append(el('span', 'wf-stage', sp.name || 'stage'));
        if (sp.detail) lbl.append(el('span', 'wf-detail', sp.detail));
        const track = el('div', 'wf-track');
        const bar = el('div', `wf-bar is-${sp.status || 'ok'}`);
        const leftPct = Math.max(0, Math.min(96, (Number(sp.start_ms || 0) / totalSpanMs) * 100));
        const widthPct = Math.max(2, Math.min(100 - leftPct, (Number(sp.duration_ms || 0) / totalSpanMs) * 100));
        bar.style.left = `${leftPct.toFixed(1)}%`;
        bar.style.width = `${widthPct.toFixed(1)}%`;
        bar.title = `${sp.name}: start +${sp.start_ms} ms, duration ${sp.duration_ms} ms (${sp.status})`;
        track.append(bar);
        row.append(lbl, track, el('span', 'wf-dur', `${Number(sp.duration_ms || 0).toFixed(2)} ms`));
        wfList.append(row);
      }
      wfSec.append(wfList);
    } else {
      wfSec.append(el('p', 'muted-sm', 'No stage spans captured on this trace.'));
    }
    traceDialogBody.append(wfSec);

    // Correlated Server Logs (Manager view)
    const logSec = el('section');
    logSec.append(el('h2', 'detail-h', `Correlated Server Logs (${logs.length})`));
    if (logs.length) {
      const ul = el('ul', 'feed-list');
      for (const entry of logs) {
        const li = el('li', 'feed-item');
        const m = el('div', 'feed-main');
        const top = el('div', 'feed-title');
        const lvLow = String(entry.level || 'info').toLowerCase();
        top.append(
          el('span', `log-level-pill log-level-${lvLow}`, entry.level || 'INFO'),
          el('span', 'mono', entry.logger || 'claimsdesk'),
          el('span', 'muted-sm mono', (entry.ts_utc || '').slice(11, 19)),
        );
        m.append(top, el('div', 'log-msg-line', entry.message || ''));
        li.append(m);
        ul.append(li);
      }
      logSec.append(ul);
    } else {
      logSec.append(el('p', 'muted-sm', activeUser?.role === 'claims_manager'
        ? 'No correlated server logs found for this request ID in the active buffer.'
        : 'Detailed server logs are restricted to Claims Managers.'));
    }
    traceDialogBody.append(logSec);
  } catch (err) {
    if (seq !== traceDialogSeq) return;
    traceDialogBody.replaceChildren(el('div', 'alert-banner', err.message));
  }
}

// --- Audited Native Claim Dossier <dialog> ----------------------------------------------------------------

async function openClaimDialog(claimNo) {
  dialogClaimNo = claimNo;
  dialogClaimMeta = null;
  dialogAskBtn.textContent = 'Ask ARIA about this claim';
  claimDialogTitle.textContent = `Claim ${claimNo}`;
  claimDialogBody.replaceChildren(el('p', 'muted-sm', 'Loading role-scoped claim dossier…'));
  claimDialog.showModal();

  try {
    const d = await apiJson(`/api/portal/claims/${encodeURIComponent(claimNo)}`);
    claimDialogBody.replaceChildren();
    const { claim, policy, items, surveys, payments, contact, garage, guidance } = d;
    dialogClaimMeta = {
      claim_no: claim.claim_no,
      status: (claim.status || '').toLowerCase(),
      source: claim.source || 'seeded',
      wording_version: policy?.wording_version || 'v5',
    };
    const askCfg = claimAskConfig(dialogClaimMeta, activeUser?.role === 'customer');
    dialogAskBtn.textContent = `${askCfg.label} with ARIA`;

    const badgeRow = el('div', 'dossier-badges');
    badgeRow.append(statusPill(claim.status));
    if (claim.source === 'portal_intake') badgeRow.append(el('span', 'portal-source-tag', 'Portal Intake'));
    if (claim.mode) badgeRow.append(el('span', 'meta-tag neutral', claim.mode));
    if (policy?.wording_version) badgeRow.append(el('span', 'meta-tag mono', `Wording ${policy.wording_version}`));
    if ('fraud_flag' in claim && claim.fraud_flag) badgeRow.append(el('span', 'status-pill status-fraud', 'Fraud Review Flagged'));
    claimDialogBody.append(badgeRow);

    claimDialogBody.append(buildLifecycleStepper(claim.status, {
      loss_date: claim.loss_date,
      intimation_date: claim.intimation_date,
      survey_date: surveys.at(-1)?.survey_date,
      paid_on: payments.at(-1)?.paid_on,
    }));

    const grid = el('dl', 'detail-grid');
    const pairs = [
      ['Loss Date', claim.loss_date],
      ['Intimated', claim.intimation_date],
      ['Cause · City', `${fmtCause(claim.cause)} · ${claim.loss_city}`],
      ['Estimate', fmtINR(claim.estimate_amount)],
      ['Stored Payable', fmtINR(claim.payable_amount)],
      ['Policy Period', policy ? `${policy.start_date} → ${policy.end_date}` : '—'],
      ['Vehicle', policy ? `${policy.make} ${policy.model} (${fmtNum(policy.engine_cc)} cc)` : '—'],
      ['IDV · Vol. Deductible', policy ? `${fmtINR(policy.idv)} · ${fmtINR(policy.voluntary_deductible)}` : '—'],
      ['Add-ons', policy?.addons ? policy.addons : 'None'],
      ['Workshop', garage ? `${garage.name} (${garage.garage_id}, ${garage.city})` : (claim.garage_id || '—')],
      ['Contact on File', contact ? `${contact.phone || '—'} · ${contact.email || '—'}` : '—'],
    ];
    if (claim.approver_id) pairs.push(['Approver ID', claim.approver_id]);
    if (claim.rejection_reason) pairs.push(['Rejection Reason', claim.rejection_reason]);
    if (claim.incident_summary) pairs.push(['Incident Notes', claim.incident_summary]);
    for (const [k, v] of pairs) {
      const box = el('div');
      box.append(el('dt', '', k), el('dd', '', String(v ?? '—')));
      grid.append(box);
    }
    claimDialogBody.append(grid);

    if (guidance) {
      const gSec = el('section');
      gSec.append(el('h2', 'detail-h', 'Applicable LaneSure Desk Rules'));
      const gGrid = el('dl', 'detail-grid');
      for (const [k, v] of [
        ['Intimation Window', guidance.intimation_rule],
        ['Survey Requirement', guidance.survey_rule],
        ['Approval Authority', guidance.approval_tier],
      ]) {
        const box = el('div');
        box.append(el('dt', '', k), el('dd', '', v));
        gGrid.append(box);
      }
      gSec.append(gGrid);
      claimDialogBody.append(gSec);
    }

    const itemsSec = el('section');
    itemsSec.append(el('h2', 'detail-h', `Assessed Parts & Labour (${items.length})`));
    if (items.length) {
      const tw = el('div', 'table-wrapper');
      tw.style.border = '1px solid var(--border)';
      tw.style.borderRadius = 'var(--r-md)';
      const tbl = el('table', 'data-table');
      const thead = document.createElement('thead');
      const hr = document.createElement('tr');
      for (const h of ['Part', 'Material', 'Action', 'Part Cost', 'Labour']) hr.append(el('th', '', h));
      thead.append(hr); tbl.append(thead);
      const tbody = document.createElement('tbody');
      let sumPart = 0;
      let sumLab = 0;
      for (const it of items) {
        sumPart += Number(it.part_cost || 0);
        sumLab += Number(it.labour_cost || 0);
        const tr = document.createElement('tr');
        const th = el('th', '', it.part_name); th.scope = 'row'; tr.append(th);
        const c1 = el('td', '', it.material || '—'); c1.dataset.label = 'Material';
        const c2 = el('td', '', it.action || '—'); c2.dataset.label = 'Action';
        const c3 = el('td', 'num', fmtINR(it.part_cost)); c3.dataset.label = 'Part Cost';
        const c4 = el('td', 'num', fmtINR(it.labour_cost)); c4.dataset.label = 'Labour';
        tr.append(c1, c2, c3, c4); tbody.append(tr);
      }
      const tfoot = document.createElement('tfoot');
      const fr = document.createElement('tr');
      const fTitle = el('th', '', `Gross Assessed (${fmtINR(sumPart + sumLab)})`);
      fTitle.colSpan = 3;
      fr.append(fTitle, el('td', 'num', fmtINR(sumPart)), el('td', 'num', fmtINR(sumLab)));
      tfoot.append(fr);
      tbl.append(tbody, tfoot); tw.append(tbl); itemsSec.append(tw);
    } else {
      itemsSec.append(el('p', 'muted-sm', 'No line items assessed yet.'));
    }
    claimDialogBody.append(itemsSec);

    const ev = el('dl', 'detail-grid');
    const sb = el('div');
    sb.append(el('dt', '', `Surveys (as of ${d.as_of})`), el('dd', '', surveys.length ? surveys.map((s) => `${s.survey_type} on ${s.survey_date}`).join('; ') : 'None recorded'));
    const pb = el('div');
    pb.append(el('dt', '', `Payments (as of ${d.as_of})`), el('dd', '', payments.length ? payments.map((p) => `${fmtINR(p.amount)} on ${p.paid_on} (${p.paid_to})`).join('; ') : 'None paid'));
    ev.append(sb, pb);
    claimDialogBody.append(ev);
  } catch (err) {
    claimDialogBody.replaceChildren(el('div', 'alert-banner', err.message));
  }
}

dialogAskBtn.addEventListener('click', () => {
  const meta = dialogClaimMeta || (dialogClaimNo ? { claim_no: dialogClaimNo, status: '' } : null);
  claimDialog.close();
  if (meta) {
    const askCfg = claimAskConfig(meta, activeUser?.role === 'customer');
    chatbot.askQuestion(askCfg.question, { autoSend: true });
  }
});

// --- Self-Service Add Vehicle & Raise Claim Modals --------------------------------------------------------

function openVehicleDialog() {
  vehicleServerError.hidden = true;
  vehicleForm.reset();
  vehicleDialog.showModal();
  document.getElementById('veh-make').focus();
}

function populateGarageSelect(city) {
  const garages = activeDashboard?.garages || [];
  clmGarage.replaceChildren();
  const none = el('option', '', 'Not decided yet (assign later)');
  none.value = '';
  clmGarage.append(none);
  const selectedCity = String(city || '').trim().toLowerCase();
  const sorted = garages
    .filter((g) => !selectedCity || g.city.toLowerCase() === selectedCity)
    .sort((a, b) => a.name.localeCompare(b.name));
  for (const g of sorted) {
    const opt = el('option', '', `${g.city} — ${g.name} (${g.garage_id})`);
    opt.value = g.garage_id;
    clmGarage.append(opt);
  }
}

function updateClaimRulePreview() {
  const est = Number(clmEstimate.value || 0);
  const cause = clmCause.value;
  const survey = cause === 'collision'
    ? (est <= 60000 ? 'Photo assessment eligible (≤ ₹60,000 collision, Circular LS/CL/2026/43)' : 'Physical survey required (> ₹60,000 collision, Circular LS/CL/2026/43)')
    : (est <= 50000 ? 'Photo assessment threshold ₹50,000 (SOP §4)' : 'Physical survey required (> ₹50,000 flood, SOP §4)');
  const auth = est > 500000
    ? 'Head of Claims (> ₹5,00,000)'
    : est > 150000
      ? 'Claims Manager (> ₹1,50,000)'
      : 'Claims Executive (≤ ₹1,50,000)';
  clmRulePreview.textContent = `Live Desk Rule Preview: ${survey} · Approval tier: ${auth} (SOP §5). Stored as Portal Intake.`;
}

function openRaiseClaimDialog(preselectPolicyNo = null) {
  const policies = activeDashboard?.policies || [];
  if (!policies.length) {
    openVehicleDialog();
    return;
  }
  raiseClaimError.hidden = true;
  raiseClaimForm.reset();
  clmLossDate.value = activeDashboard?.as_of || '2026-12-18';
  clmLossDate.max = activeDashboard?.as_of || '2026-12-18';
  if (activeUser?.city && [...clmCity.options].some((o) => o.value === activeUser.city)) {
    clmCity.value = activeUser.city;
  }
  clmPolicySel.replaceChildren();
  for (const p of policies) {
    const label = `${p.make} ${p.model}${p.registration_no ? ` (${p.registration_no})` : ''} — ${p.policy_no} · Wording ${p.wording_version}`;
    const opt = el('option', '', label);
    opt.value = p.policy_no;
    if (preselectPolicyNo && p.policy_no === preselectPolicyNo) opt.selected = true;
    clmPolicySel.append(opt);
  }
  populateGarageSelect(clmCity.value);
  updateClaimRulePreview();
  raiseClaimDialog.showModal();
  clmPolicySel.focus();
}

clmCity.addEventListener('change', () => populateGarageSelect(clmCity.value));
clmCause.addEventListener('change', updateClaimRulePreview);
clmEstimate.addEventListener('input', updateClaimRulePreview);

vehicleForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  vehicleServerError.hidden = true;
  if (!vehicleForm.checkValidity()) {
    vehicleForm.reportValidity();
    return;
  }
  const addons = [...vehicleForm.querySelectorAll('input[name="addons"]:checked')].map((i) => i.value);
  vehicleSubmit.disabled = true;
  vehicleSubmit.textContent = 'Saving…';
  try {
    await apiJson('/api/portal/vehicles', {
      method: 'POST',
      body: JSON.stringify({
        make: document.getElementById('veh-make').value.trim(),
        model: document.getElementById('veh-model').value.trim(),
        registration_no: document.getElementById('veh-reg-no').value.trim().toUpperCase(),
        registration_date: document.getElementById('veh-reg-date').value,
        engine_cc: Number(document.getElementById('veh-cc').value),
        idv: Number(document.getElementById('veh-idv').value),
        voluntary_deductible: Number(document.getElementById('veh-deductible').value),
        addons,
      }),
    });
    vehicleDialog.close();
    await refreshDashboard('policies');
  } catch (err) {
    vehicleServerError.textContent = err.message;
    vehicleServerError.hidden = false;
  } finally {
    vehicleSubmit.disabled = false;
    vehicleSubmit.textContent = 'Save Vehicle & Policy';
  }
});

raiseClaimForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  raiseClaimError.hidden = true;
  if (!raiseClaimForm.checkValidity()) {
    raiseClaimForm.reportValidity();
    return;
  }
  raiseClaimSubmit.disabled = true;
  raiseClaimSubmit.textContent = 'Submitting…';
  try {
    const res = await apiJson('/api/portal/claims', {
      method: 'POST',
      body: JSON.stringify({
        policy_no: clmPolicySel.value,
        loss_date: clmLossDate.value,
        cause: clmCause.value,
        loss_city: clmCity.value,
        mode: clmMode.value,
        garage_id: clmGarage.value,
        estimate_amount: Number(clmEstimate.value),
        incident_summary: clmSummary.value.trim(),
      }),
    });
    raiseClaimDialog.close();
    await refreshDashboard('claims');
    if (res.claim?.claim_no) openClaimDialog(res.claim.claim_no);
  } catch (err) {
    raiseClaimError.textContent = err.message;
    raiseClaimError.hidden = false;
  } finally {
    raiseClaimSubmit.disabled = false;
    raiseClaimSubmit.textContent = 'Submit Claim Intake';
  }
});

// --- Event Wiring & Boot ----------------------------------------------------------------------------------

document.querySelectorAll('[data-action="open-login"]').forEach((btn) => {
  btn.addEventListener('click', () => showView('login', { roleHint: btn.dataset.roleHint || null, authTab: 'signin' }));
});
document.querySelectorAll('[data-action="open-register"]').forEach((btn) => {
  btn.addEventListener('click', () => showView('login', { authTab: 'register' }));
});
document.querySelectorAll('[data-action="go-landing"]').forEach((btn) => {
  btn.addEventListener('click', () => showView('landing'));
});
document.querySelectorAll('[data-close-dialog]').forEach((btn) => {
  btn.addEventListener('click', () => {
    const dlg = document.getElementById(btn.dataset.closeDialog);
    if (dlg?.open) dlg.close();
  });
});
document.querySelectorAll('[data-pw-target]').forEach((btn) => {
  btn.addEventListener('click', () => {
    const inp = document.getElementById(btn.dataset.pwTarget);
    if (!inp) return;
    const showing = inp.type === 'text';
    inp.type = showing ? 'password' : 'text';
    btn.textContent = showing ? 'Show' : 'Hide';
    btn.setAttribute('aria-pressed', String(!showing));
    btn.setAttribute('aria-label', showing ? 'Show password' : 'Hide password');
  });
});
tabSignin.addEventListener('click', () => setAuthTab('signin'));
tabRegister.addEventListener('click', () => setAuthTab('register'));

document.querySelector('.hero-actions a[href="#claims"]')?.addEventListener('click', () => renderSpecimen('payout'));
document.querySelectorAll('[data-specimen]').forEach((btn) => {
  btn.addEventListener('click', () => renderSpecimen(btn.dataset.specimen));
});
document.querySelectorAll('[data-action="ask-aria"]').forEach((btn) => {
  btn.addEventListener('click', () => {
    openAriaAfterLogin = true;
    showView('login', { authTab: 'signin' });
  });
});

segCustomer.addEventListener('click', () => setLoginSegment('customer'));
segStaff.addEventListener('click', () => setLoginSegment('staff'));

document.getElementById('switch-account-btn').addEventListener('click', () => handleLogout({ goToLogin: true }));
document.getElementById('logout-btn').addEventListener('click', () => handleLogout({ goToLogin: false }));
document.getElementById('mobile-menu-btn').addEventListener('click', () => sidebar.classList.add('is-open'));
document.getElementById('sidebar-close-btn').addEventListener('click', () => sidebar.classList.remove('is-open'));

loginForm.addEventListener('submit', (e) => {
  e.preventDefault();
  if (!loginForm.checkValidity()) {
    loginInput.reportValidity();
    return;
  }
  performLogin(loginInput.value, { password: loginPassword.value });
});

registerForm.addEventListener('submit', (e) => {
  e.preventDefault();
  if (!registerForm.checkValidity()) {
    registerForm.reportValidity();
    return;
  }
  performRegister();
});

traceCopyBtn?.addEventListener('click', async () => {
  if (!activeTraceRequestId) return;
  try {
    await navigator.clipboard.writeText(activeTraceRequestId);
    traceCopyBtn.textContent = 'Copied!';
    window.setTimeout(() => { traceCopyBtn.textContent = 'Copy Request ID'; }, 1500);
  } catch { /* ignore clipboard denial */ }
});

async function boot() {
  initTheme();
  initFormValidation(loginForm, announcer);
  initFormValidation(registerForm, announcer);
  initDialogFallback(claimDialog);
  initDialogFallback(vehicleDialog);
  initDialogFallback(raiseClaimDialog);
  if (traceDialog) initDialogFallback(traceDialog);
  renderSpecimen('payout');
  loadOverview();
  loadDemoAccounts();

  try {
    const { user } = await apiJson('/api/portal/session');
    if (!user) return showSignedOutView();
    activeUser = user;
    await openAuthenticatedPortal();
  } catch {
    showSignedOutView();
  }

  function showSignedOutView() {
    if (window.location.hash === '#register') showView('login', { authTab: 'register' });
    else if (window.location.hash === '#login') showView('login', { authTab: 'signin' });
    else showView('landing');
  }
}

boot();
