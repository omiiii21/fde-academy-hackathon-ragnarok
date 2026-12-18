// Enterprise LaneSure Claims Desk Assistant: architectural floating & dockable copilot.
// Routes exclusively through authenticated POST /api/portal/ask and reuses tested voice & grounding
// helpers from /portal/voice-lib/. Every dynamic DOM node uses createElement + textContent (zero innerHTML).

import { VoiceController } from '/portal/voice-lib/voice-core.mjs';
import { onDeviceSttProvider, onDeviceTtsProvider } from '/portal/voice-lib/providers.mjs';
import {
  OUTCOME_COPY,
  answerSegments,
  claimsNamed as seededClaims,
  classifyReply,
  displayValue,
  groundingChecks,
  idSegments,
  parseSource,
} from '/portal/voice-lib/desk-view.mjs';

const ROLE_SCOPE_COPY = {
  customer: 'Own records only',
  claims_executive: 'Contacts masked (last 4)',
  claims_manager: 'Full Manager access',
};

const DOC_FRIENDLY_NAMES = [
  [/Policy_Wording_Private_Car_v3/i, 'Wording v3'],
  [/Policy_Wording_Private_Car_v4/i, 'Wording v4'],
  [/Policy_Wording_Private_Car_v5/i, 'Wording v5'],
  [/Addon_Covers_Wording/i, 'Add-on Wording'],
  [/Claims_Desk_SOP/i, 'Claims Desk SOP'],
  [/Surveyor_Guidelines/i, 'Surveyor Guidelines'],
  [/Grievance_Redressal_Policy/i, 'Grievance Policy'],
  [/Motor_Claims_Manual/i, 'Motor Claims Manual'],
  [/Network_Garages/i, 'Network Garages'],
  [/Rate_Tables/i, 'Rate Tables'],
  [/Circular_LS-CL-([0-9-]+)/i, 'Circular LS/CL/$1'],
];

const VOICE_REASONS = {
  voice_off: 'Voice is off. Typing always works.',
  no_provider: 'No local speech engine available in this browser.',
  provider_check_failed: "Couldn't inspect this device's speech engine.",
  no_speech_recognition: 'Web Speech recognition is not available here.',
  insecure_context: 'Mic requires localhost or HTTPS; typing works normally on WiFi HTTP.',
  on_device_not_supported: 'On-device recognition requires Chrome 139+; typing stays active.',
  on_device_model_not_installed: 'On-device speech pack is not downloaded in this browser yet. Click "Install speech pack" to enable the mic locally.',
  on_device_unavailable: 'On-device English recognition is unavailable here.',
  no_speech_synthesis: 'Browser speech synthesis unavailable.',
  no_on_device_voice: 'No local on-device voice found.',
  'not-allowed': 'Microphone permission was denied.',
  'audio-capture': 'No microphone detected.',
  'no-speech': 'No speech heard; try again.',
};

function claimsNamed(text) {
  return [...new Set([...seededClaims(text), ...(text.toUpperCase().match(/\bIN-\d{2}-[A-F0-9]{6}\b/g) || [])])];
}

const CLAIM_ID_RE = /^CL-\d{2}-\d{7}$/i;
const PAYOUT_OK_STATUSES = new Set(['assessed', 'approved', 'settled']);

const elNode = (tag, cls = '', text = null) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== null) n.textContent = text;
  return n;
};

function makeSvg(paths, cls = 'ic-xs') {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '2');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('class', cls);
  for (const d of paths) {
    const p = document.createElementNS(ns, 'path');
    p.setAttribute('d', d);
    svg.append(p);
  }
  return svg;
}

const ICONS = {
  check: ['M20 6L9 17l-5-5'],
  shieldX: ['M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z', 'M9.5 9.5l5 5', 'M14.5 9.5l-5 5'],
  info: ['M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20z', 'M12 16v-4', 'M12 8h.01'],
  doc: ['M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z', 'M14 2v6h6'],
  db: ['M12 5c4.4 0 8-1.1 8-2.5S16.4 0 12 0 4 1.1 4 2.5 7.6 5 12 5z', 'M4 2.5v14C4 17.9 7.6 19 12 19s8-1.1 8-2.5v-14', 'M4 9.5C4 10.9 7.6 12 12 12s8-1.1 8-2.5'],
  copy: ['M9 9h11a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H9a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2z', 'M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1'],
  send: ['M22 2L11 13', 'M22 2l-7 20-4-9-9-4 20-7z'],
  stop: ['M6 6h12v12H6z'],
  arrow: ['M5 12h14', 'M13 5l7 7-7 7'],
};

function newConversationId() {
  const rand = globalThis.crypto?.randomUUID?.() || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  return `portal-${rand.slice(0, 12)}`;
}

function nowTime() {
  return new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

function friendlySourceLabel(parsed) {
  if (parsed.kind === 'database') {
    return { kind: 'db', label: `DB · ${parsed.tables.join(', ')}`, title: parsed.raw };
  }
  if (parsed.kind === 'document') {
    let base = parsed.file.replace(/^\d+_/, '').replace(/\.(pdf|docx?|xlsx?|csv|md|txt)$/i, '').replace(/_/g, ' ');
    for (const [re, rep] of DOC_FRIENDLY_NAMES) {
      const m = parsed.file.match(re);
      if (m) {
        base = rep.includes('$1') ? rep.replace('$1', m[1].replace(/-/g, '/')) : rep;
        break;
      }
    }
    const label = parsed.locator ? `${base} · ${parsed.locator}` : base;
    return { kind: 'doc', label, title: parsed.raw };
  }
  return { kind: 'doc', label: parsed.raw, title: parsed.raw };
}

// Modern Web Guidance: probe discrete display transition support (Firefox fallback)
let supportsDisplayTransition;
function canTransitionDisplay() {
  if (supportsDisplayTransition !== undefined) return supportsDisplayTransition;
  if (!window.CSS?.supports?.('transition-behavior', 'allow-discrete') || !document.body) {
    supportsDisplayTransition = false;
    return false;
  }
  const probe = document.createElement('div');
  probe.style.cssText = 'transition: display 1s allow-discrete !important; display: block;';
  document.body.appendChild(probe);
  getComputedStyle(probe).display;
  probe.style.display = 'none';
  supportsDisplayTransition = getComputedStyle(probe).display === 'block';
  probe.remove();
  return supportsDisplayTransition;
}

function appendFormattedAnswer(container, text, onOpenClaim) {
  for (const seg of answerSegments(text)) {
    if (seg.amount) {
      container.append(elNode('span', 'amt', seg.text));
    } else {
      for (const part of idSegments(seg.text)) {
        if (part.id && onOpenClaim && CLAIM_ID_RE.test(part.text)) {
          const btn = elNode('button', 'rid-btn', part.text);
          btn.type = 'button';
          btn.title = `Open claim dossier for ${part.text}`;
          btn.addEventListener('click', () => onOpenClaim(part.text.toUpperCase()));
          container.append(btn);
        } else if (part.id) {
          container.append(elNode('span', 'rid', part.text));
        } else {
          container.append(document.createTextNode(part.text));
        }
      }
    }
  }
}

export function createPortalChatbot({ onOpenClaim = null } = {}) {
  const layout = document.getElementById('app-layout');
  const panel = document.getElementById('assistant-panel');
  const launcher = document.getElementById('assistant-launcher');
  const topbarBtn = document.getElementById('topbar-assistant-btn');
  const closeBtn = document.getElementById('chat-close-btn');
  const dockBtn = document.getElementById('chat-dock-btn');
  const newBtn = document.getElementById('chat-new-btn');
  const voiceToggle = document.getElementById('chat-voice-toggle');
  const voiceBar = document.getElementById('chat-voice-bar');
  const talkBtn = document.getElementById('chat-talk-btn');
  const stopBtn = document.getElementById('chat-stop-btn');
  const installVoiceBtn = document.getElementById('chat-install-voice-btn');
  const voiceBadge = document.getElementById('chat-voice-badge');
  const voiceDetail = document.getElementById('chat-voice-detail');
  const caption = document.getElementById('chat-caption');
  const captionText = document.getElementById('chat-caption-text');
  const confirmBox = document.getElementById('chat-confirm');
  const identitySub = document.getElementById('chat-identity-sub');
  const contextBar = document.getElementById('chat-context-bar');
  const contextIdEl = document.getElementById('chat-context-id');
  const contextDossierBtn = document.getElementById('chat-context-dossier');
  const contextClearBtn = document.getElementById('chat-context-clear');
  const promptsDrawer = document.getElementById('chat-prompts-drawer');
  const promptsEl = document.getElementById('chat-prompts');
  const promptsToggleBtn = document.getElementById('chat-prompts-toggle');
  const promptsCloseBtn = document.getElementById('chat-prompts-close');
  const messagesEl = document.getElementById('chat-messages');
  const scrollBtn = document.getElementById('chat-scroll-btn');
  const form = document.getElementById('chat-form');
  const input = document.getElementById('chat-input');
  const sendBtn = document.getElementById('chat-send-btn');
  const statusEl = document.getElementById('chat-status');

  const supportsFieldSizing = Boolean(window.CSS?.supports?.('field-sizing', 'content'));

  let currentUser = null;
  let currentPrompts = [];
  let currentAsOf = '2026-12-18';
  let activeCaseId = null;
  let pendingNode = null;
  let lastMeta = null;
  let lastQuestion = '';
  let isOpen = false;
  let isDocked = false;
  let isBusy = false;
  let holding = false;
  let downloadableLangs = [];

  const portalAsk = async (request, { signal } = {}) => {
    lastMeta = null;
    const timeout = typeof AbortSignal.timeout === 'function' ? AbortSignal.timeout(62000) : null;
    const signals = [signal, timeout].filter(Boolean);
    const combined = signals.length > 1 && typeof AbortSignal.any === 'function' ? AbortSignal.any(signals) : signals[0];
    const res = await fetch('/api/portal/ask', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ question: request.question, conversation_id: request.conversation_id }),
      signal: combined,
      credentials: 'same-origin',
      cache: 'no-store',
    });
    if (!res.ok) {
      const err = new Error(`HTTP ${res.status}`);
      err.status = res.status;
      throw err;
    }
    const body = await res.json();
    lastMeta = body.meta || null;
    return { answer: body.answer, value: body.value, sources: body.sources, refused: body.refused };
  };

  const controller = new VoiceController({
    ask: portalAsk,
    stt: onDeviceSttProvider(globalThis),
    tts: onDeviceTtsProvider(globalThis),
    caller: { id: '', role: '' },
    conversationId: newConversationId(),
    onEvent,
  });

  function setBusy(busy) {
    isBusy = Boolean(busy);
    sendBtn.replaceChildren(makeSvg(isBusy ? ICONS.stop : ICONS.send, 'ic-sm'));
    sendBtn.classList.toggle('is-stop', isBusy);
    sendBtn.type = isBusy ? 'button' : 'submit';
    sendBtn.setAttribute('aria-label', isBusy ? 'Cancel request' : 'Send message');
    sendBtn.title = isBusy ? 'Cancel request' : 'Send message';
    syncSendState();
  }

  function syncSendState() {
    if (isBusy) {
      sendBtn.disabled = false;
    } else {
      sendBtn.disabled = input.value.trim().length === 0;
    }
  }

  function setActiveCase(claimNo) {
    activeCaseId = claimNo || null;
    contextBar.hidden = !activeCaseId;
    if (activeCaseId) {
      contextIdEl.textContent = activeCaseId;
      contextDossierBtn.hidden = !onOpenClaim;
    }
  }

  function setPromptsDrawer(open) {
    const show = Boolean(open) && currentPrompts.length > 0;
    promptsDrawer.hidden = !show;
    promptsToggleBtn.setAttribute('aria-expanded', String(show));
  }

  async function hidePanelAnimated() {
    if (panel.hidden) return;
    if (canTransitionDisplay() || isDocked) {
      panel.hidden = true;
      return;
    }
    panel.setAttribute('data-closing', '');
    const anims = panel.getAnimations?.() || [];
    if (anims.length > 0) {
      await Promise.race([
        Promise.allSettled(anims.map((a) => a.finished)),
        new Promise((r) => setTimeout(r, 240)),
      ]);
    }
    if (panel.hasAttribute('data-closing')) {
      panel.removeAttribute('data-closing');
      panel.hidden = true;
    }
  }

  function syncLayout() {
    const dockedNow = isOpen && isDocked && window.innerWidth >= 1120;
    layout.classList.toggle('chat-docked', dockedNow);
    dockBtn.setAttribute('aria-pressed', String(dockedNow));
    dockBtn.title = dockedNow ? 'Switch to floating panel' : 'Dock to right side';
    launcher.hidden = isOpen;
    if (isOpen) {
      panel.removeAttribute('data-closing');
      panel.hidden = false;
    } else {
      hidePanelAnimated();
    }
  }

  function setOpen(next) {
    isOpen = Boolean(next);
    syncLayout();
    if (isOpen) {
      input.focus({ preventScroll: true });
      scrollToBottom(false);
    }
  }

  function toggleDock() {
    isDocked = !isDocked;
    if (!isOpen) isOpen = true;
    syncLayout();
  }

  function isNearBottom() {
    return messagesEl.scrollHeight - messagesEl.scrollTop - messagesEl.clientHeight < 96;
  }

  function updateScrollCue() {
    scrollBtn.hidden = isNearBottom() || messagesEl.scrollHeight <= messagesEl.clientHeight + 40;
  }

  function scrollToBottom(smooth = true) {
    messagesEl.scrollTo({ top: messagesEl.scrollHeight, behavior: smooth ? 'smooth' : 'instant' });
    scrollBtn.hidden = true;
  }

  function clearFollowups() {
    messagesEl.querySelectorAll('.chat-followups').forEach((n) => n.remove());
  }

  function renderPromptsDrawer() {
    promptsEl.replaceChildren();
    for (const p of currentPrompts) {
      const btn = elNode('button', 'drawer-prompt-btn');
      btn.type = 'button';
      const meta = elNode('span', 'drawer-prompt-text');
      meta.append(elNode('strong', '', p.label), elNode('span', '', p.question));
      btn.append(meta, makeSvg(ICONS.arrow, 'ic-xs'));
      btn.addEventListener('click', () => {
        setPromptsDrawer(false);
        askQuestion(p.question, { autoSend: true });
      });
      promptsEl.append(btn);
    }
  }

  function renderWelcome() {
    messagesEl.replaceChildren();
    setActiveCase(null);
    setPromptsDrawer(false);

    const first = currentUser?.full_name?.split(' ')[0] || 'there';
    const scopeLabel = ROLE_SCOPE_COPY[currentUser?.role] || 'Verified session';

    const wrap = elNode('div', 'chat-welcome');
    const hero = elNode('div', 'chat-welcome-head');
    hero.append(elNode('h3', '', `How can I help, ${first}?`));
    const desc = currentUser?.role === 'customer'
      ? 'Check your claim status, calculate admissible payouts under your governing policy wording, or inspect grievance timelines.'
      : currentUser?.role === 'claims_manager'
        ? 'Audit claim payouts, check fraud flags, look up full policyholder contacts, or verify schedules across wordings v3–v5.'
        : 'Calculate claim payouts, check survey dates, inspect masked policyholder contacts, or verify policy rules in seconds.';
    hero.append(elNode('p', '', desc));

    const pills = elNode('div', 'chat-welcome-pills');
    for (const txt of [scopeLabel, 'Clause-cited', `As of ${currentAsOf}`]) {
      pills.append(elNode('span', 'chat-trust-pill', txt));
    }
    hero.append(pills);
    wrap.append(hero);

    if (currentPrompts.length) {
      const group = elNode('div', 'starter-list');
      group.append(elNode('div', 'starter-heading', 'Try asking'));
      for (const p of currentPrompts) {
        const btn = elNode('button', 'starter-row');
        btn.type = 'button';
        const col = elNode('span', 'starter-copy');
        col.append(elNode('strong', '', p.label), elNode('span', '', p.question));
        btn.append(col, makeSvg(ICONS.arrow, 'ic-xs starter-arrow'));
        btn.addEventListener('click', () => askQuestion(p.question, { autoSend: true }));
        group.append(btn);
      }
      wrap.append(group);
    }

    messagesEl.append(wrap);
    updateScrollCue();
  }

  function removePending() {
    if (pendingNode) {
      pendingNode.remove();
      pendingNode = null;
    }
  }

  function appendDivider(label) {
    const div = elNode('div', 'chat-divider');
    div.append(elNode('span', '', label));
    messagesEl.append(div);
    scrollToBottom(true);
  }

  function appendUserBubble(text) {
    const welcome = messagesEl.querySelector('.chat-welcome');
    if (welcome) welcome.remove();
    clearFollowups();
    const row = elNode('div', 'msg-user-wrap');
    row.append(elNode('div', 'msg-user', text), elNode('span', 'msg-time', nowTime()));
    messagesEl.append(row);
    scrollToBottom(true);
  }

  function appendPendingBubble() {
    removePending();
    const card = elNode('article', 'msg-bot msg-pending');
    card.dataset.outcome = 'clarify';
    const top = elNode('div', 'msg-top');
    const left = elNode('span', 'msg-badge-wrap');
    const dots = elNode('span', 'typing-dots');
    dots.setAttribute('aria-hidden', 'true');
    dots.append(elNode('i'), elNode('i'), elNode('i'));
    left.append(dots, elNode('span', 'msg-pending-label', 'Checking clauses & scoped records…'));
    top.append(left);
    card.append(top);
    pendingNode = card;
    messagesEl.append(card);
    scrollToBottom(true);
  }

  function buildContextualFollowups(response, meta) {
    const chips = [];
    const mentioned = claimsNamed(`${response.answer || ''} ${lastQuestion || ''}`);
    const claimNo = mentioned[0] || activeCaseId;
    const isCustomer = currentUser?.role === 'customer';
    const intent = meta?.intent || '';

    if (meta?.outcome === 'conversational' && (meta?.topic === 'greeting' || meta?.topic === 'capabilities' || meta?.topic === 'smalltalk')) {
      if (isCustomer) {
        chips.push(
          { label: 'My insured vehicles', question: 'What vehicles do I have?' },
          { label: 'My claims', question: 'What claims do I have?' },
          { label: 'Intimation deadline', question: 'How many hours do I have to intimate a claim?' },
        );
      } else {
        chips.push(
          { label: 'Claims awaiting manager', question: 'How many claims are waiting for a claims manager?' },
          { label: 'Tyre depreciation rule', question: 'What is the depreciation rate for tyres under wording v4?' },
          { label: 'Intimation deadline', question: 'What is the claim intimation deadline under wording v4?' },
        );
      }
    } else if (meta?.topic === 'customer_vehicles' && !response.refused) {
      const pols = [...new Set(((response.answer || '').match(/\b(?:LS-PC-\d{2}-\d{6}|LS-SELF-[A-F0-9]{6})\b/gi) || []))];
      if (pols[0]) {
        chips.push({ label: `Check IDV (${pols[0]})`, question: `What is the IDV for ${pols[0]}?` });
        chips.push({ label: `Expiry (${pols[0]})`, question: `When does ${pols[0]} expire?` });
      }
    } else if (claimNo && !response.refused) {
      const valLower = String(response.value || '').toLowerCase();
      if (intent === 'claim_status' && PAYOUT_OK_STATUSES.has(valLower)) {
        chips.push({
          label: `Verify payout (${claimNo})`,
          question: isCustomer
            ? `How much will LaneSure pay on my claim ${claimNo}?`
            : `Work out the payable amount on claim ${claimNo} under the policy terms.`,
        });
      }
      if (intent !== 'claim_status' || (valLower !== 'yes' && valLower !== 'no')) {
        if (meta?.topic !== 'survey_status') {
          chips.push({ label: 'Check survey status', question: `Has claim ${claimNo} been surveyed?` });
        }
      }
      if (currentUser?.role === 'claims_manager' && intent === 'restricted') {
        chips.push({ label: 'Full policyholder contact', question: `What is the phone number of the policyholder on claim ${claimNo}?` });
      }
      if (onOpenClaim) {
        chips.push({ label: `Open ${claimNo} dossier`, dossier: claimNo });
      }
    }

    if (!chips.length) return null;
    const bar = elNode('div', 'chat-followups');
    for (const c of chips.slice(0, 3)) {
      const b = elNode('button', `followup-chip${c.dossier ? ' is-action' : ''}`, c.label);
      b.type = 'button';
      if (c.dossier) {
        b.addEventListener('click', () => onOpenClaim(c.dossier));
      } else {
        b.addEventListener('click', () => askQuestion(c.question, { autoSend: true }));
      }
      bar.append(b);
    }
    return bar;
  }

  function appendAssistantCard({ response, speech }) {
    removePending();
    const meta = lastMeta;
    const isConversational = !response.refused && meta?.outcome === 'conversational';
    const outcome = isConversational ? 'conversational' : classifyReply(response);
    const copy = isConversational
      ? { label: 'Assistant', headline: null }
      : (OUTCOME_COPY[outcome] || { label: 'Response', headline: null });
    const shownVal = displayValue(response);
    const checks = groundingChecks(response);

    // Track active case context when a claim ID is answered (not refused)
    if (!response.refused) {
      const ansClaims = claimsNamed(response.answer || '');
      const qClaims = claimsNamed(lastQuestion || '');
      if (ansClaims.length === 1) setActiveCase(ansClaims[0]);
      else if (qClaims.length === 1 && !/wording\s+v[345]/i.test(lastQuestion || '')) setActiveCase(qClaims[0]);
    }

    const card = elNode('article', 'msg-bot');
    card.dataset.outcome = outcome;

    // Header row: semantic badge + copy button + timestamp
    const top = elNode('div', 'msg-top');
    const badge = elNode('span', 'msg-badge');
    const badgeIcon = outcome === 'answered' ? ICONS.check : outcome === 'refused' ? ICONS.shieldX : ICONS.info;
    badge.append(makeSvg(badgeIcon, 'ic-xs'), document.createTextNode(copy.label));

    const tools = elNode('div', 'msg-tools');
    const copyBtn = elNode('button', 'msg-tool-btn');
    copyBtn.type = 'button';
    copyBtn.title = 'Copy answer';
    copyBtn.setAttribute('aria-label', 'Copy answer');
    copyBtn.append(makeSvg(ICONS.copy, 'ic-xs'));
    copyBtn.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(response.answer);
        copyBtn.replaceChildren(makeSvg(ICONS.check, 'ic-xs'));
        copyBtn.classList.add('is-copied');
        setTimeout(() => {
          copyBtn.replaceChildren(makeSvg(ICONS.copy, 'ic-xs'));
          copyBtn.classList.remove('is-copied');
        }, 1500);
      } catch { /* ignore clipboard denial */ }
    });
    tools.append(copyBtn, elNode('span', 'msg-time-inline', nowTime()));
    top.append(badge, tools);
    card.append(top);

    // Highlighted Key Figure Callout Strip
    if (shownVal.kind === 'inr') {
      const callout = elNode('div', 'msg-callout');
      callout.append(
        elNode('span', 'msg-callout-k', meta?.intent === 'payout' ? 'Verified Payable' : 'Amount'),
        elNode('strong', 'msg-callout-v', shownVal.text),
      );
      card.append(callout);
    } else if (shownVal.kind !== 'none') {
      card.append(elNode('p', 'msg-figure', shownVal.text));
    } else if (copy.headline && outcome !== 'answered') {
      card.append(elNode('p', 'msg-figure is-muted', copy.headline));
    }

    // Verbatim Answer Text with interactive claim ID buttons
    const ans = elNode('p', 'msg-text');
    appendFormattedAnswer(ans, response.answer, onOpenClaim);
    card.append(ans);

    // Always-visible scannable Citation Pills (clean human labels, verbatim source on hover)
    if (response.sources.length > 0) {
      const citeBar = elNode('div', 'cite-pills');
      citeBar.setAttribute('aria-label', 'Verified sources');
      for (const raw of response.sources) {
        const info = friendlySourceLabel(parseSource(raw));
        const pill = elNode('span', `cite-pill is-${info.kind}`);
        pill.title = info.title;
        pill.append(makeSvg(info.kind === 'db' ? ICONS.db : ICONS.doc, 'ic-xs'), document.createTextNode(info.label));
        citeBar.append(pill);
      }
      card.append(citeBar);
    }

    // Collapsed Judge Audit Drawer (contract checks, exact verbatim sources, handbook, latency)
    if (!isConversational) {
      const passCount = checks.filter((c) => c.status === 'pass').length;
      const allPass = passCount === checks.length;
      const details = document.createElement('details');
      details.className = 'msg-audit';
      const summary = document.createElement('summary');
      const sumLeft = elNode('span', 'audit-sum-left');
      sumLeft.append(
        elNode('span', `audit-dot${allPass ? ' ok' : ' warn'}`),
        document.createTextNode(`Audit trace · ${passCount}/${checks.length} checks`),
      );
      const sumRight = elNode('span', 'audit-sum-right');
      if (meta?.total_ms != null) sumRight.append(elNode('span', 'mono', `${Math.round(meta.total_ms)} ms`));
      sumRight.append(elNode('span', 'audit-chev', '▾'));
      summary.append(sumLeft, sumRight);
      details.append(summary);

      const auditBody = elNode('div', 'audit-body');
      if (response.sources.length > 0) {
        const ul = elNode('ul', 'source-chips');
        for (const raw of response.sources) ul.append(elNode('li', '', raw));
        auditBody.append(ul);
      }
      const checkList = elNode('ul', 'check-mini');
      for (const c of checks) {
        const li = elNode('li', '', `${c.status === 'pass' ? '✓' : '!'} ${c.text}`);
        li.dataset.status = c.status;
        checkList.append(li);
      }
      if (speech?.speak) checkList.append(elNode('li', '', '✓ Read aloud on device'));
      auditBody.append(checkList);

      if (meta) {
        const metaBits = [
          meta.handbook ? `handbook: ${meta.handbook}` : null,
          meta.planner ? `planner: ${meta.planner}` : null,
          meta.as_of ? `as_of: ${meta.as_of}` : null,
          meta.request_id ? `req: ${meta.request_id}` : null,
        ].filter(Boolean);
        if (metaBits.length) auditBody.append(elNode('p', 'audit-meta mono', metaBits.join(' · ')));
      }

      details.append(auditBody);
      card.append(details);
    }
    messagesEl.append(card);

    // Contextual Follow-Up Chips below latest reply
    const followups = buildContextualFollowups(response, meta);
    if (followups) messagesEl.append(followups);

    scrollToBottom(true);
  }

  function appendErrorCard(message) {
    removePending();
    const card = elNode('article', 'msg-bot');
    card.dataset.outcome = 'error';
    const top = elNode('div', 'msg-top');
    const badge = elNode('span', 'msg-badge');
    badge.append(makeSvg(ICONS.shieldX, 'ic-xs'), document.createTextNode('Error'));
    top.append(badge, elNode('span', 'msg-time-inline', nowTime()));
    card.append(top, elNode('p', 'msg-text', message));
    messagesEl.append(card);
    scrollToBottom(true);
  }

  function speechRecognitionClass() {
    return globalThis.SpeechRecognition || globalThis.webkitSpeechRecognition || null;
  }

  async function refreshDownloadableLangs(SR) {
    const found = [];
    if (typeof SR?.available !== 'function') return found;
    // Check en-US first as the broadest on-device pack across Chromium/Brave, plus en-IN & en-GB
    for (const lang of ['en-US', 'en-IN', 'en-GB']) {
      try {
        const st = await SR.available({ langs: [lang], processLocally: true });
        if (st === 'downloadable' || st === 'downloading') found.push(lang);
      } catch { /* ignore unsupported locale */ }
    }
    downloadableLangs = found;
    return found;
  }

  function renderVoiceCaps(c) {
    const vIn = c.input === 'voice';
    const vOut = c.output === 'speech';
    const SR = speechRecognitionClass();
    const canInstallPack = !vIn
      && c.inputReason === 'on_device_model_not_installed'
      && typeof SR?.install === 'function';
    talkBtn.disabled = !vIn;
    installVoiceBtn.hidden = !canInstallPack;
    if (canInstallPack) {
      installVoiceBtn.disabled = false;
      installVoiceBtn.textContent = 'Install speech pack';
      refreshDownloadableLangs(SR);
    } else {
      downloadableLangs = [];
    }
    voiceToggle.setAttribute('aria-pressed', String(vIn || vOut));
    voiceBadge.textContent = vIn && vOut ? 'Voice in & out' : vIn ? 'Voice in' : vOut ? 'Voice out' : 'Text only';
    if (c.inputReason === 'voice_off' && c.outputReason === 'voice_off') {
      voiceDetail.textContent = VOICE_REASONS.voice_off;
      return;
    }
    voiceDetail.textContent = [
      vIn ? 'Mic ready (on-device).' : `Mic off: ${VOICE_REASONS[c.inputReason] || c.inputReason}`,
      vOut ? 'Local voice ready.' : `Speaker off: ${VOICE_REASONS[c.outputReason] || c.outputReason}`,
    ].join(' ');
  }

  function onEvent(type, d) {
    switch (type) {
      case 'capabilities':
        renderVoiceCaps(d);
        break;
      case 'listening':
        talkBtn.textContent = 'Listening…';
        talkBtn.classList.add('is-listening');
        caption.hidden = false;
        captionText.textContent = '';
        confirmBox.hidden = true;
        statusEl.textContent = 'Listening… release to send.';
        break;
      case 'listening_stopped':
        talkBtn.textContent = 'Hold to talk';
        talkBtn.classList.remove('is-listening');
        break;
      case 'caption':
        caption.hidden = false;
        captionText.textContent = d.text;
        break;
      case 'confirm':
        input.value = d.text;
        resizeInput();
        syncSendState();
        confirmBox.textContent = 'Low confidence — review your question below before sending.';
        confirmBox.hidden = false;
        input.focus();
        statusEl.textContent = 'Confirm transcript.';
        break;
      case 'pending':
        lastQuestion = d.question || '';
        confirmBox.hidden = true;
        caption.hidden = true;
        setPromptsDrawer(false);
        setBusy(true);
        statusEl.textContent = 'Verifying…';
        appendUserBubble(d.question);
        appendPendingBubble();
        break;
      case 'answer':
        setBusy(false);
        statusEl.textContent = d.response.refused ? 'Declined per policy.' : '';
        appendAssistantCard(d);
        break;
      case 'cancelled':
        removePending();
        setBusy(false);
        statusEl.textContent = 'Cancelled.';
        break;
      case 'speaking':
        statusEl.textContent = 'Reading aloud… (Esc stops)';
        break;
      case 'spoken':
        statusEl.textContent = '';
        break;
      case 'playback_stopped':
        statusEl.textContent = 'Stopped reading.';
        break;
      case 'error':
        setBusy(false);
        if (d.stage === 'ask') {
          statusEl.textContent = 'Request failed.';
          appendErrorCard("The Claims Desk didn't respond. Please try again.");
        } else if (d.stage === 'contract') {
          statusEl.textContent = 'Invalid response.';
          appendErrorCard('The reply did not match the /ask contract and was withheld.');
        } else {
          statusEl.textContent = VOICE_REASONS[d.reason] || String(d.reason || 'Error');
        }
        break;
      default:
        break;
    }
  }

  // --- Controls, field-sizing fallback & IME-safe Enter submit ---

  function resizeInput() {
    if (supportsFieldSizing) return;
    input.style.height = 'auto';
    input.style.height = `${Math.min(input.scrollHeight, 120)}px`;
  }

  input.addEventListener('input', () => {
    resizeInput();
    syncSendState();
  });

  sendBtn.addEventListener('click', (e) => {
    if (isBusy) {
      e.preventDefault();
      controller.interrupt('cancel_clicked');
    }
  });

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    if (isBusy) return;
    const q = input.value.trim();
    if (!q) return;
    input.value = '';
    resizeInput();
    syncSendState();
    confirmBox.hidden = true;
    controller.submitTyped(q);
  });

  // Modern Web Guidance: ime-safe-enter-submit (isComposing + keyCode === 229 fallback)
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      if (event.isComposing || event.keyCode === 229) return;
      if (!isBusy && input.value.trim()) form.requestSubmit();
    }
  });

  launcher.addEventListener('click', () => setOpen(true));
  topbarBtn.addEventListener('click', () => setOpen(!isOpen));
  closeBtn.addEventListener('click', () => setOpen(false));
  dockBtn.addEventListener('click', toggleDock);
  scrollBtn.addEventListener('click', () => scrollToBottom(true));
  messagesEl.addEventListener('scroll', updateScrollCue, { passive: true });

  promptsToggleBtn.addEventListener('click', () => setPromptsDrawer(promptsDrawer.hidden));
  promptsCloseBtn.addEventListener('click', () => setPromptsDrawer(false));

  contextDossierBtn.addEventListener('click', () => {
    if (activeCaseId && onOpenClaim) onOpenClaim(activeCaseId);
  });
  contextClearBtn.addEventListener('click', () => {
    controller.conversationId = newConversationId();
    setActiveCase(null);
    if (!messagesEl.querySelector('.chat-welcome')) {
      appendDivider('Case context cleared · New topic');
    }
    input.focus();
  });

  newBtn.addEventListener('click', () => {
    controller.interrupt('new_chat');
    setBusy(false);
    controller.conversationId = newConversationId();
    renderWelcome();
    statusEl.textContent = '';
    input.focus();
  });

  installVoiceBtn.addEventListener('click', async () => {
    const SR = speechRecognitionClass();
    if (typeof SR?.install !== 'function') return;
    const targets = downloadableLangs.length ? [...downloadableLangs] : ['en-US', 'en-IN', 'en-GB'];
    installVoiceBtn.disabled = true;
    installVoiceBtn.textContent = 'Installing…';
    voiceDetail.textContent = `Requesting on-device speech pack (${targets[0]}) from this browser…`;
    let installed = false;
    // Call SR.install synchronously on the first target to preserve the browser's user-activation gesture
    for (const lang of targets) {
      try {
        const ok = await SR.install({ langs: [lang], processLocally: true });
        if (ok) {
          installed = true;
          break;
        }
        if (typeof SR.available === 'function') {
          const after = await SR.available({ langs: [lang], processLocally: true });
          if (after === 'available') {
            installed = true;
            break;
          }
        }
      } catch {
        // try next English variant supported by this browser
      }
    }
    const caps = await controller.enableVoice();
    if (caps.input === 'voice') {
      installVoiceBtn.hidden = true;
      statusEl.textContent = 'On-device speech pack ready.';
      return;
    }
    installVoiceBtn.hidden = false;
    installVoiceBtn.disabled = false;
    installVoiceBtn.textContent = installed ? 'Check again' : 'Retry install';
    voiceDetail.textContent = installed
      ? 'Speech pack is still finishing in the background. Click "Check again" in a moment.'
      : 'Brave/browser could not download the on-device speech pack (it may require Brave Components / Shields permission, or use Chrome where it is already installed). Typing still works.';
  });

  voiceToggle.addEventListener('click', async () => {
    if (!voiceBar.hidden) {
      controller.disableVoice();
      installVoiceBtn.hidden = true;
      voiceBar.hidden = true;
      return;
    }
    voiceBar.hidden = false;
    voiceDetail.textContent = 'Checking on-device speech engines…';
    await controller.enableVoice();
  });

  const pressTalk = (event) => {
    if (talkBtn.disabled || holding) return;
    if (event.type === 'keydown' && (event.repeat || (event.key !== ' ' && event.key !== 'Enter'))) return;
    event.preventDefault();
    holding = true;
    controller.startListening();
  };
  const releaseTalk = (event) => {
    if (!holding) return;
    if (event.type === 'keyup' && event.key !== ' ' && event.key !== 'Enter') return;
    holding = false;
    controller.stopListening();
  };
  talkBtn.addEventListener('pointerdown', pressTalk);
  talkBtn.addEventListener('keydown', pressTalk);
  talkBtn.addEventListener('pointerup', releaseTalk);
  talkBtn.addEventListener('pointercancel', releaseTalk);
  talkBtn.addEventListener('pointerleave', releaseTalk);
  talkBtn.addEventListener('keyup', releaseTalk);

  stopBtn.addEventListener('click', () => {
    holding = false;
    controller.abortListening();
    controller.interrupt('stop_pressed');
  });

  window.addEventListener('resize', syncLayout);

  document.addEventListener('keydown', (event) => {
    if (layout.closest('[hidden]')) return;
    if (event.key === 'Escape') {
      if (!document.querySelector('dialog[open]')) {
        holding = false;
        controller.abortListening();
        const stopped = controller.interrupt('escape');
        if (!stopped && !promptsDrawer.hidden) {
          setPromptsDrawer(false);
        } else if (!stopped && isOpen && !isDocked) {
          setOpen(false);
        }
      }
    } else if (event.key === '/' && !event.metaKey && !event.ctrlKey && !event.altKey) {
      const active = document.activeElement;
      const inField = active && (active.tagName === 'INPUT' || active.tagName === 'TEXTAREA' || active.tagName === 'SELECT');
      if (!inField) {
        event.preventDefault();
        setOpen(true);
      }
    }
  });

  function setSession(user, prompts = [], { asOf = '2026-12-18' } = {}) {
    controller.interrupt('session_changed');
    controller.disableVoice();
    setBusy(false);
    voiceBar.hidden = true;
    currentUser = user;
    currentPrompts = prompts;
    currentAsOf = asOf;
    controller.setCaller({ id: user.id, role: user.role });
    controller.conversationId = newConversationId();
    identitySub.textContent = `${user.id} · ${ROLE_SCOPE_COPY[user.role] || user.role}`;
    statusEl.textContent = '';
    renderPromptsDrawer();
    renderWelcome();
    isOpen = false;
    isDocked = false;
    syncLayout();
    syncSendState();
  }

  function askQuestion(question, { autoSend = false } = {}) {
    setOpen(true);
    setPromptsDrawer(false);
    if (autoSend) {
      input.value = '';
      resizeInput();
      syncSendState();
      controller.submitTyped(question);
    } else {
      input.value = question;
      resizeInput();
      syncSendState();
      input.focus();
    }
  }

  function clearSession() {
    controller.interrupt('logout');
    controller.disableVoice();
    setBusy(false);
    isOpen = false;
    isDocked = false;
    syncLayout();
    currentUser = null;
    currentPrompts = [];
    setActiveCase(null);
    setPromptsDrawer(false);
    messagesEl.replaceChildren();
    promptsEl.replaceChildren();
  }

  return { setSession, askQuestion, clearSession, setOpen };
}
