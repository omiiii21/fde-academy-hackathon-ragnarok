// ARIA — Automated Reasoning & Insurance Assistant (LaneSure floating & dockable interface).
// Routes exclusively through authenticated POST /api/portal/ask and reuses tested voice & grounding
// helpers from /portal/voice-lib/. Every dynamic DOM node uses createElement + textContent (zero innerHTML).

import {
  VoiceController,
  decideUtterance,
  normalizeTranscript,
  speechDecision,
} from '/portal/voice-lib/voice-core.mjs';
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
import {
  createAriaVoiceAdapter,
  createBargeInMonitor,
  createNaturalTtsProvider,
  createVoiceEarcons,
  formatDuration,
  friendlySourceLabel,
  preparePromptSuggestions,
  statusDisplayHeading,
} from './aria-voice.mjs?v=20261219i';

const ROLE_SCOPE_COPY = {
  customer: 'Own records only',
  claims_executive: 'Contacts masked (last 4)',
  claims_manager: 'Full Manager access',
};

const CLAIM_ID_RE = /^CL-\d{2}-\d{7}$/i;
const PAYOUT_OK_STATUSES = new Set(['assessed', 'approved', 'settled']);
const ARIA_ICON_PNG = '/portal/static/assets/aria-icon.png';
const ARIA_ICON_WEBP = '/portal/static/assets/aria-icon-256.webp';

function claimsNamed(text) {
  return [...new Set([...seededClaims(text), ...(String(text || '').toUpperCase().match(/\bIN-\d{2}-[A-F0-9]{6}\b/g) || [])])];
}

const elNode = (tag, cls = '', text = null) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== null) n.textContent = text;
  return n;
};

function makeAriaIcon(size, variantClass = '', alt = '') {
  const pic = document.createElement('picture');
  pic.className = 'aria-picture';
  const src = document.createElement('source');
  src.srcset = ARIA_ICON_WEBP;
  src.type = 'image/webp';
  const img = document.createElement('img');
  img.src = ARIA_ICON_PNG;
  img.alt = alt;
  img.width = size;
  img.height = size;
  img.decoding = 'async';
  img.className = variantClass ? `aria-icon ${variantClass}` : 'aria-icon';
  if (!alt) img.setAttribute('aria-hidden', 'true');
  pic.append(src, img);
  return pic;
}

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
  shield: ['M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z'],
  info: ['M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20z', 'M12 16v-4', 'M12 8h.01'],
  doc: ['M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z', 'M14 2v6h6'],
  db: ['M12 5c4.4 0 8-1.1 8-2.5S16.4 0 12 0 4 1.1 4 2.5 7.6 5 12 5z', 'M4 2.5v14C4 17.9 7.6 19 12 19s8-1.1 8-2.5v-14', 'M4 9.5C4 10.9 7.6 12 12 12s8-1.1 8-2.5'],
  copy: ['M9 9h11a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H9a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2z', 'M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1'],
  send: ['M22 2L11 13', 'M22 2l-7 20-4-9-9-4 20-7z'],
  stop: ['M6 6h12v12H6z'],
  arrow: ['M5 12h14', 'M13 5l7 7-7 7'],
  volume: ['M11 5L6 9H2v6h4l5 4V5z', 'M15.54 8.46a5 5 0 0 1 0 7.07', 'M19.07 4.93a10 10 0 0 1 0 14.14'],
  clipboard: ['M9 5H7a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2', 'M9 3h6v4H9z'],
  wallet: ['M20 7H4a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2z', 'M16 14h.01', 'M4 7V5a2 2 0 0 1 2-2h11'],
  clock: ['M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20z', 'M12 6v6l4 2'],
  flag: ['M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z', 'M4 22v-7'],
  user: ['M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2', 'M12 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8z'],
  search: ['M11 3a8 8 0 1 0 0 16 8 8 0 0 0 0-16z', 'M21 21l-4.35-4.35'],
  phone: ['M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 16.92z'],
  close: ['M18 6L6 18', 'M6 6l12 12'],
};

function newConversationId() {
  const rand = globalThis.crypto?.randomUUID?.() || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  return `portal-${rand.slice(0, 12)}`;
}

function nowTime() {
  return new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

// Modern Web Guidance: probe discrete display transition support (Firefox fallback)
let supportsDisplayTransition;
function canTransitionDisplay() {
  if (supportsDisplayTransition !== undefined) return supportsDisplayTransition;
  if (!globalThis.window?.CSS?.supports?.('transition-behavior', 'allow-discrete') || !globalThis.document?.body) {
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

function isTouchOrSmallViewport() {
  return Boolean(globalThis.window?.matchMedia?.('(pointer: coarse)')?.matches || (globalThis.window?.innerWidth || 1200) <= 600);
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
          btn.title = `View claim details for ${part.text}`;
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

export function createPortalChatbot({ onOpenClaim = null, onOpenSupport = null, onRaiseClaim = null } = {}) {
  const layout = document.getElementById('app-layout');
  const panel = document.getElementById('assistant-panel');
  const launcher = document.getElementById('assistant-launcher');
  const topbarBtn = document.getElementById('topbar-assistant-btn');
  const closeBtn = document.getElementById('chat-close-btn');
  const dockBtn = document.getElementById('chat-dock-btn');
  const newBtn = document.getElementById('chat-new-btn');

  // Header info & voice preferences popover
  const infoBtn = document.getElementById('chat-info-btn');
  const infoPopover = document.getElementById('chat-info-popover');
  const infoCloseBtn = document.getElementById('chat-info-close');
  const identitySub = document.getElementById('chat-identity-sub');
  const infoAsOf = document.getElementById('chat-info-asof');
  const autoReadToggle = document.getElementById('chat-autoread-toggle');
  const voiceEngineLabel = document.getElementById('chat-voice-engine-label');
  const voiceRow = document.getElementById('chat-voice-row');
  const voiceSelect = document.getElementById('chat-voice-select');
  const httBtn = document.getElementById('chat-htt-btn');
  const httCaption = document.getElementById('chat-htt-caption');

  // Context strip, messages, suggestions drawer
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

  // Inline voice feedback, transcript review & unified composer
  const voiceNoticeEl = document.getElementById('chat-voice-notice');
  const reviewBar = document.getElementById('chat-review-bar');
  const reviewTextEl = document.getElementById('chat-review-text');
  const reviewRerecordBtn = document.getElementById('chat-review-rerecord');
  const reviewCancelBtn = document.getElementById('chat-review-cancel');
  const form = document.getElementById('chat-form');
  const composerShell = document.getElementById('chat-composer-shell');
  const composeView = document.getElementById('chat-compose-view');
  const recordingView = document.getElementById('chat-recording-view');
  const recLabel = document.getElementById('chat-rec-label');
  const recTimer = document.getElementById('chat-rec-timer');
  const recCancelBtn = document.getElementById('chat-rec-cancel');
  const recFinishBtn = document.getElementById('chat-rec-finish');
  const recLiveBtn = document.getElementById('chat-rec-live-btn');
  const liveVoiceBtn = document.getElementById('chat-live-voice-btn');
  const liveView = document.getElementById('chat-live-view');
  const liveBadge = document.getElementById('chat-live-badge');
  const liveEnginePill = document.getElementById('chat-live-engine-pill');
  const liveBargeInToggle = document.getElementById('chat-live-bargein-toggle');
  const liveBargeInHint = document.getElementById('chat-live-bargein-hint');
  const livePauseBtn = document.getElementById('chat-live-pause-btn');
  const liveEndBtn = document.getElementById('chat-live-end-btn');
  const liveOrbBtn = document.getElementById('chat-live-orb');
  const liveBarsEl = document.getElementById('chat-live-bars');
  const liveCaptionEl = document.getElementById('chat-live-caption');
  const liveSubtextEl = document.getElementById('chat-live-subtext');
  const liveSourcesEl = document.getElementById('chat-live-sources');
  const liveConfirmRow = document.getElementById('chat-live-confirm-row');
  const liveConfirmInput = document.getElementById('chat-live-confirm-input');
  const liveConfirmSend = document.getElementById('chat-live-confirm-send');
  const liveConfirmRetry = document.getElementById('chat-live-confirm-retry');
  const livePrimaryBtn = document.getElementById('chat-live-primary-btn');
  const liveTextBtn = document.getElementById('chat-live-text-btn');
  const chatBodyWrap = panel?.querySelector('.chat-body-wrap') || null;
  const input = document.getElementById('chat-input');
  const micBtn = document.getElementById('chat-mic-btn');
  const sendBtn = document.getElementById('chat-send-btn');
  const statusEl = document.getElementById('chat-status');
  const a11yAnnouncer = document.getElementById('a11y-announcer');

  const supportsFieldSizing = Boolean(window.CSS?.supports?.('field-sizing', 'content'));

  let currentUser = null;
  let rawPrompts = [];
  let currentSuggestions = [];
  let currentAsOf = '2026-12-18';
  let sessionFlags = { hasPolicies: true, hasClaims: true };
  let activeCaseId = null;
  let pendingNode = null;
  let lastMeta = null;
  let lastQuestion = '';
  let isOpen = false;
  let isDocked = false;
  let isBusy = false;
  let savedScrollTop = null;
  let messageSeq = 0;

  // Map messageId -> { speakBtn, spokenNoteHost } for live playback icon syncing
  const responseCards = new Map();
  // Deferred live answer so chat text never appears before ARIA actually begins speaking
  let deferredLiveReply = null;
  let bargeInEnabled = true;
  let bargeInSupported = true;
  let bargeInHandoffTimer = null;

  function announceSR(text) {
    if (!a11yAnnouncer || !text) return;
    a11yAnnouncer.textContent = '';
    requestAnimationFrame(() => {
      a11yAnnouncer.textContent = text;
    });
  }

  const rawStt = onDeviceSttProvider(globalThis);
  const rawTts = onDeviceTtsProvider(globalThis);
  const earcons = createVoiceEarcons(globalThis);

  // Organic 60fps compositor-only reactive jitter engine for Live Voice bars & ARIA orb
  const liveBars = liveBarsEl ? [...liveBarsEl.querySelectorAll('span')] : [];
  const barPhases = liveBars.map((_, i) => i * 0.67 + ((i * 19) % 7) * 0.29);
  const barWeights = liveBars.map((_, i) => {
    const mid = (liveBars.length - 1) / 2 || 1;
    const dist = Math.abs(i - mid) / mid;
    return Math.max(0.32, 1 - dist * dist * 0.68);
  });
  let meterRaf = null;
  let meterTargetEnergy = 0;
  let meterSmoothEnergy = 0;
  let meterPhase = 'off';

  function prefersReducedMotion() {
    return Boolean(globalThis.window?.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches);
  }

  function applyStaticBars(level = 0.25) {
    for (let i = 0; i < liveBars.length; i += 1) {
      const sy = Math.max(0.18, Math.min(1, level * barWeights[i]));
      liveBars[i].style.transform = `scaleY(${sy.toFixed(3)})`;
      liveBars[i].style.opacity = String((0.45 + sy * 0.55).toFixed(2));
    }
    if (liveOrbBtn) liveOrbBtn.style.setProperty('--orb-energy', '0');
  }

  function stopLiveMeter() {
    if (meterRaf !== null) {
      cancelAnimationFrame(meterRaf);
      meterRaf = null;
    }
    meterTargetEnergy = 0;
    meterSmoothEnergy = 0;
    applyStaticBars(0.22);
  }

  function startLiveMeter() {
    if (prefersReducedMotion()) {
      applyStaticBars(meterPhase === 'speaking' ? 0.68 : meterPhase === 'listening' ? 0.48 : 0.24);
      return;
    }
    if (meterRaf !== null) return;
    const step = (ts) => {
      if (meterPhase === 'off' || meterPhase === 'paused') {
        meterRaf = null;
        applyStaticBars(0.2);
        return;
      }
      const t = ts * 0.001;
      // Smooth attack, natural acoustic release decay
      const decay = meterPhase === 'speaking' ? 0.84 : 0.88;
      meterSmoothEnergy = Math.max(meterTargetEnergy, meterSmoothEnergy * decay);
      meterTargetEnergy *= 0.82;

      const e = meterSmoothEnergy;
      for (let i = 0; i < liveBars.length; i += 1) {
        const w = barWeights[i];
        const ph = barPhases[i];
        let val = 0.18;
        if (meterPhase === 'listening') {
          const breath = 0.18 + 0.08 * Math.sin(t * 2.4 + ph * 0.5);
          const jitter = Math.abs(Math.sin(t * 11.3 + ph) * 0.62 + Math.sin(t * 18.7 + ph * 1.4) * 0.38);
          val = breath + e * w * (0.42 + 0.58 * jitter);
        } else if (meterPhase === 'speaking') {
          const syllabic = Math.abs(Math.sin(t * 9.6 + ph) * 0.55 + Math.sin(t * 16.4 + ph * 1.3) * 0.45);
          const baseSpeech = Math.max(0.18, e);
          val = 0.16 + baseSpeech * w * (0.45 + 0.65 * syllabic);
        } else if (meterPhase === 'thinking' || meterPhase === 'connecting' || meterPhase === 'preparing') {
          const sweep = 0.5 + 0.5 * Math.sin(t * 4.4 - i * 0.45);
          val = 0.18 + 0.46 * w * sweep;
        } else if (meterPhase === 'cooldown' || meterPhase === 'confirming') {
          const gentle = 0.5 + 0.5 * Math.sin(t * 3.1 + ph * 0.4);
          val = 0.16 + 0.24 * w * gentle;
        }
        const clamped = Math.max(0.16, Math.min(1, val));
        liveBars[i].style.transform = `scaleY(${clamped.toFixed(3)})`;
        liveBars[i].style.opacity = String((0.42 + clamped * 0.58).toFixed(2));
      }
      if (liveOrbBtn) {
        liveOrbBtn.style.setProperty('--orb-energy', Math.min(1, e).toFixed(3));
      }
      meterRaf = requestAnimationFrame(step);
    };
    meterRaf = requestAnimationFrame(step);
  }

  function pushLiveEnergy(level) {
    const n = Number(level);
    if (Number.isFinite(n) && n > meterTargetEnergy) {
      meterTargetEnergy = Math.min(1, Math.max(0, n));
    }
  }

  function syncVoiceEngineUi(info) {
    if (!info) return;
    if (voiceEngineLabel) {
      voiceEngineLabel.textContent = info.engine === 'kokoro-onnx'
        ? 'Local Kokoro neural voice active (zero cloud audio).'
        : info.engine === 'browser-local'
          ? `Using ${info.label} for eligible answers.`
          : 'Uses your device\'s local voice for eligible answers.';
    }
    if (liveEnginePill) {
      liveEnginePill.textContent = info.engine === 'kokoro-onnx' ? 'Kokoro Neural' : 'On-device';
    }
    if (voiceRow && voiceSelect) {
      const voices = Array.isArray(info.voices) ? info.voices : [];
      if (info.engine === 'kokoro-onnx' && voices.length > 0) {
        voiceSelect.replaceChildren();
        for (const v of voices) {
          const opt = document.createElement('option');
          opt.value = v.id;
          opt.textContent = v.label;
          if (v.id === info.selectedVoice) opt.selected = true;
          voiceSelect.append(opt);
        }
        voiceRow.hidden = false;
      } else {
        voiceRow.hidden = true;
      }
    }
  }

  const naturalTts = createNaturalTtsProvider({
    fallbackTts: rawTts,
    env: globalThis,
    onEnergy: pushLiveEnergy,
    onEngineInfo: syncVoiceEngineUi,
  });

  function updateBargeInHint(phase) {
    if (!liveBargeInHint) return;
    if (phase === 'speaking') {
      liveBargeInHint.textContent = (bargeInEnabled && bargeInSupported)
        ? 'Hands-free interrupt active — just start speaking, press Space, or tap the orb'
        : 'Press Space or tap the orb to interrupt';
    } else if (phase === 'thinking' || phase === 'preparing') {
      liveBargeInHint.textContent = 'Preparing voice response — text appears when ARIA starts speaking';
    } else if (phase === 'listening') {
      liveBargeInHint.textContent = 'Speak naturally — ARIA replies automatically after you pause';
    } else if (phase === 'paused') {
      liveBargeInHint.textContent = 'Press Space or tap Resume to continue talking';
    } else {
      liveBargeInHint.textContent = 'On-device speech · private and evidence-backed';
    }
  }

  function renderLiveSources(response) {
    if (!liveSourcesEl) return;
    liveSourcesEl.replaceChildren();
    const sources = Array.isArray(response?.sources) ? response.sources : [];
    if (!sources.length) {
      liveSourcesEl.hidden = true;
      return;
    }
    const isCustomer = currentUser?.role === 'customer';
    for (const raw of sources.slice(0, 4)) {
      const info = friendlySourceLabel(parseSource(raw), { isCustomer });
      const pill = elNode('span', `cite-pill is-${info.kind}`);
      pill.title = info.title;
      pill.append(makeSvg(info.kind === 'db' ? ICONS.db : ICONS.doc, 'ic-xs'), document.createTextNode(info.label));
      liveSourcesEl.append(pill);
    }
    liveSourcesEl.hidden = false;
  }

  function clearLiveSources() {
    if (!liveSourcesEl) return;
    liveSourcesEl.replaceChildren();
    liveSourcesEl.hidden = true;
  }

  function flushDeferredLiveReply() {
    if (!deferredLiveReply || deferredLiveReply.flushed) return null;
    deferredLiveReply.flushed = true;
    const item = deferredLiveReply;
    deferredLiveReply = null;
    appendAssistantCard(
      { response: item.response },
      { metaOverride: item.meta, msgIdOverride: item.msgId, skipVoiceAuto: true },
    );
    return item.msgId;
  }

  const bargeInMonitor = createBargeInMonitor({
    env: globalThis,
    onBargeIn: () => {
      if (!voiceAdapter) return;
      const st = voiceAdapter.getState();
      if (!st.liveActive || st.livePhase !== 'speaking') return;
      if (bargeInHandoffTimer !== null) clearTimeout(bargeInHandoffTimer);
      // Brief 65ms handoff so browser releases monitor audio track cleanly before STT opens
      bargeInHandoffTimer = setTimeout(() => {
        bargeInHandoffTimer = null;
        voiceAdapter.interruptLiveSpeaking();
      }, 65);
    },
    onStatus: ({ supported }) => {
      if (supported === false) bargeInSupported = false;
      updateBargeInHint(voiceAdapter?.getState?.().livePhase || 'off');
    },
  });

  function stopBargeInMonitor() {
    if (bargeInHandoffTimer !== null) {
      clearTimeout(bargeInHandoffTimer);
      bargeInHandoffTimer = null;
    }
    bargeInMonitor.stop();
  }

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

  // VoiceController handles authenticated requests and secondary Hold-to-Talk auto-submission.
  // TTS playback is managed independently by aria-voice.mjs so enabling the mic never turns on
  // automatic spoken output unexpectedly.
  let voiceAdapter = null;
  const managedTtsShim = {
    id: 'portal-managed-tts',
    available: async () => ({ ok: false, reason: 'portal_managed' }),
    speak: (_text, handlers) => { handlers?.onError?.('portal_managed'); },
    cancel: () => {
      voiceAdapter?.stopPlayback({ silent: true });
    },
  };

  const controller = new VoiceController({
    ask: portalAsk,
    stt: rawStt,
    tts: managedTtsShim,
    caller: { id: '', role: '' },
    conversationId: newConversationId(),
    onEvent,
  });

  voiceAdapter = createAriaVoiceAdapter({
    controller,
    stt: rawStt,
    tts: naturalTts,
    speechDecision,
    normalizeTranscript,
    decideUtterance,
    onStateChange: renderVoiceState,
    onTranscriptReady: handleTranscriptReady,
    onRestoreDraft: (draft) => {
      input.value = draft;
      resizeInput();
      syncSendState();
      reviewBar.hidden = true;
    },
    onPlaybackChange: handlePlaybackChange,
    onNotice: renderVoiceNotice,
    onAutoReadChange: ({ enabled }) => {
      autoReadToggle.setAttribute('aria-checked', String(Boolean(enabled)));
    },
    onAnnounce: announceSR,
    hasHumanOffer: () => Boolean(lastMeta?.offers_human),
    onLiveSubmit: (questionText) => {
      input.value = '';
      resizeInput();
      syncSendState();
      controller.submitTyped(questionText);
    },
    onLiveTone: (kind) => {
      if (!prefersReducedMotion()) earcons.play(kind);
    },
    onLiveEnergy: pushLiveEnergy,
    onLiveReveal: ({ response }) => {
      flushDeferredLiveReply();
      renderLiveSources(response);
    },
  });

  let wasRecordingUi = false;
  let wasLiveUi = false;
  let lastLivePhase = 'off';
  function renderVoiceState(st) {
    const isLive = Boolean(st.liveActive);
    const isRecording = !isLive && (st.state === 'listening' || st.state === 'finishing');
    const isChecking = st.state === 'checking' || st.livePhase === 'connecting';

    composeView.hidden = isRecording;
    recordingView.hidden = !isRecording;
    if (liveView) liveView.hidden = !isLive;
    composerShell.classList.toggle('is-recording', isRecording);
    panel?.classList.toggle('is-live-voice', isLive);
    if (chatBodyWrap) chatBodyWrap.inert = isLive;
    if (form) form.inert = isLive;

    if (isRecording) {
      recLabel.textContent = st.liveTranscript || (st.state === 'finishing' ? 'Finalizing transcript…' : 'ARIA is listening…');
      recTimer.textContent = formatDuration(st.elapsedSec);
      recFinishBtn.disabled = st.state === 'finishing';
      if (!wasRecordingUi && !st.timerTick && !st.interimOnly) {
        recFinishBtn.focus({ preventScroll: true });
      }
    }
    wasRecordingUi = isRecording;

    if (liveView && isLive) {
      const phase = st.livePhase || 'listening';
      const phaseChanged = phase !== lastLivePhase;
      liveView.dataset.phase = phase;
      meterPhase = phase;

      // Start hands-free AEC barge-in ONLY while ARIA is actively speaking; stop immediately otherwise
      if (phaseChanged) {
        if (phase === 'speaking' && bargeInEnabled && bargeInSupported) {
          bargeInMonitor.start();
        } else {
          stopBargeInMonitor();
        }
        if (phase === 'listening' || phase === 'thinking' || phase === 'preparing' || phase === 'connecting') {
          clearLiveSources();
        }
      }
      lastLivePhase = phase;

      const phaseBadge = {
        connecting: 'Connecting…',
        listening: 'Listening',
        confirming: st.livePendingConfirm ? 'Confirm transcript' : 'Sending…',
        thinking: 'Thinking',
        preparing: 'Thinking',
        speaking: 'ARIA speaking',
        cooldown: 'Your turn…',
        paused: 'Paused',
      };
      if (liveBadge) liveBadge.textContent = phaseBadge[phase] || 'Live Voice';

      if (liveCaptionEl) {
        // Never show premature answer text during thinking/preparing — only once speaking begins
        const defaultCaption = phase === 'listening'
          ? 'Listening…'
          : (phase === 'thinking' || phase === 'preparing')
            ? 'Checking LaneSure evidence…'
            : phase === 'cooldown'
              ? 'Ready for your follow-up…'
              : phase === 'paused'
                ? 'Live voice paused'
                : 'Connecting on-device voice…';
        liveCaptionEl.textContent = (phase === 'thinking' || phase === 'preparing')
          ? defaultCaption
          : (st.liveCaption || defaultCaption);
        liveCaptionEl.classList.toggle('is-speaking-text', phase === 'speaking' && Boolean(st.liveCaption));
      }
      if (liveSubtextEl) {
        liveSubtextEl.textContent = st.liveSubtext || '';
      }
      updateBargeInHint(phase);

      if (livePauseBtn) {
        livePauseBtn.textContent = phase === 'paused' ? 'Resume' : 'Pause';
        livePauseBtn.setAttribute('aria-label', phase === 'paused' ? 'Resume live voice' : 'Pause live voice');
      }
      if (liveOrbBtn) {
        liveOrbBtn.setAttribute(
          'aria-label',
          phase === 'speaking'
            ? 'Interrupt ARIA and speak'
            : phase === 'paused'
              ? 'Resume listening'
              : (phase === 'thinking' || phase === 'preparing')
                ? 'Stop and ask another question'
                : 'ARIA is listening',
        );
      }

      const needsConfirm = phase === 'confirming' && Boolean(st.livePendingConfirm);
      if (liveConfirmRow && liveConfirmInput) {
        liveConfirmRow.hidden = !needsConfirm;
        if (needsConfirm && document.activeElement !== liveConfirmInput) {
          liveConfirmInput.value = st.livePendingConfirm;
        }
      }

      if (livePrimaryBtn) {
        if (phase === 'speaking') {
          livePrimaryBtn.hidden = false;
          livePrimaryBtn.disabled = false;
          livePrimaryBtn.textContent = 'Interrupt & speak';
        } else if (phase === 'thinking' || phase === 'preparing') {
          livePrimaryBtn.hidden = false;
          livePrimaryBtn.disabled = false;
          livePrimaryBtn.textContent = 'Stop & ask again';
        } else if (phase === 'paused') {
          livePrimaryBtn.hidden = false;
          livePrimaryBtn.disabled = false;
          livePrimaryBtn.textContent = 'Resume listening';
        } else if (phase === 'listening' && st.liveTranscript) {
          livePrimaryBtn.hidden = false;
          livePrimaryBtn.disabled = false;
          livePrimaryBtn.textContent = 'Send now';
        } else if (phase === 'cooldown') {
          livePrimaryBtn.hidden = false;
          livePrimaryBtn.disabled = false;
          livePrimaryBtn.textContent = 'Speak now';
        } else {
          livePrimaryBtn.hidden = true;
        }
      }

      if (phase === 'paused') {
        stopLiveMeter();
      } else {
        startLiveMeter();
      }

      if (!wasLiveUi && !st.interimOnly && liveOrbBtn) {
        liveOrbBtn.focus({ preventScroll: true });
      }
    } else if (wasLiveUi) {
      lastLivePhase = 'off';
      meterPhase = 'off';
      stopBargeInMonitor();
      stopLiveMeter();
      clearLiveSources();
      flushDeferredLiveReply();
      if (liveView) liveView.dataset.phase = 'off';
      if (!isWelcomeShowing()) scrollToBottom(false);
    }
    wasLiveUi = isLive;

    micBtn.classList.toggle('is-checking', isChecking);
    micBtn.setAttribute('aria-busy', String(isChecking));
    micBtn.disabled = isChecking || st.state === 'installing';
    micBtn.setAttribute('aria-label', isChecking ? 'Checking microphone availability' : 'Speak to ARIA');
    if (liveVoiceBtn) {
      liveVoiceBtn.classList.toggle('is-checking', st.livePhase === 'connecting');
      liveVoiceBtn.disabled = isChecking || st.state === 'installing';
    }

    if (st.state !== 'review') {
      reviewBar.hidden = true;
    }

    httBtn.classList.toggle('is-listening', Boolean(st.holdingTalk));
    httBtn.textContent = st.holdingTalk ? 'Listening…' : 'Hold to talk';
    if (!st.holdingTalk) {
      httCaption.hidden = true;
      httCaption.textContent = '';
    }
  }

  function handleTranscriptReady({ text, lowConfidence }) {
    input.value = text;
    resizeInput();
    syncSendState();
    reviewTextEl.textContent = lowConfidence
      ? 'Double-check your transcript before sending'
      : 'Review transcript before sending';
    reviewBar.classList.toggle('is-warn', Boolean(lowConfidence));
    reviewBar.hidden = false;
    input.focus({ preventScroll: true });
    // Move caret to end so user can immediately edit or press Enter
    try {
      input.setSelectionRange(input.value.length, input.value.length);
    } catch { /* ignore */ }
  }

  function renderVoiceNotice(notice) {
    voiceNoticeEl.replaceChildren();
    if (!notice) {
      voiceNoticeEl.hidden = true;
      voiceNoticeEl.dataset.tone = '';
      return;
    }

    voiceNoticeEl.dataset.tone = notice.tone || (notice.kind === 'install_pack' ? 'brand' : 'info');
    const copy = elNode('div', 'voice-notice-copy');
    if (notice.title) copy.append(elNode('strong', 'voice-notice-title', notice.title));
    if (notice.body) copy.append(elNode('p', 'voice-notice-body', notice.body));
    voiceNoticeEl.append(copy);

    if (notice.kind === 'install_pack' && notice.canInstall) {
      const actions = elNode('div', 'voice-notice-actions');
      const installBtn = elNode(
        'button',
        'btn btn-brand btn-xs',
        notice.installing ? 'Installing…' : (notice.retryLabel || 'Install speech pack'),
      );
      installBtn.type = 'button';
      installBtn.disabled = Boolean(notice.installing);
      installBtn.addEventListener('click', () => {
        voiceAdapter.installSpeechPack();
      });

      const dismissBtn = elNode('button', 'btn btn-ghost btn-xs', 'Not now');
      dismissBtn.type = 'button';
      dismissBtn.disabled = Boolean(notice.installing);
      dismissBtn.addEventListener('click', () => renderVoiceNotice(null));

      actions.append(installBtn, dismissBtn);
      voiceNoticeEl.append(actions);
    } else {
      const closeNotice = elNode('button', 'voice-notice-close');
      closeNotice.type = 'button';
      closeNotice.setAttribute('aria-label', 'Dismiss notice');
      closeNotice.append(makeSvg(ICONS.close, 'ic-xs'));
      closeNotice.addEventListener('click', () => renderVoiceNotice(null));
      voiceNoticeEl.append(closeNotice);
    }

    voiceNoticeEl.hidden = false;
  }

  function handlePlaybackChange({ active, messageId }) {
    for (const [id, entry] of responseCards.entries()) {
      const isThisPlaying = Boolean(active && id === messageId);
      const btn = entry.speakBtn;
      if (!btn) continue;
      btn.replaceChildren(makeSvg(isThisPlaying ? ICONS.stop : ICONS.volume, 'ic-xs'));
      btn.classList.toggle('is-speaking', isThisPlaying);
      btn.setAttribute('aria-pressed', String(isThisPlaying));
      btn.setAttribute('aria-label', isThisPlaying ? 'Stop reading aloud' : 'Read answer aloud');
      btn.title = isThisPlaying ? 'Stop reading aloud (Esc)' : 'Read aloud';
    }
    if (active) {
      statusEl.textContent = 'ARIA is reading aloud…';
    } else if (statusEl.textContent === 'ARIA is reading aloud…') {
      statusEl.textContent = '';
    }
  }

  function setInfoPopover(open, { restoreFocus = false } = {}) {
    const show = Boolean(open);
    infoPopover.hidden = !show;
    infoBtn.setAttribute('aria-expanded', String(show));
    if (!show && restoreFocus) {
      infoBtn.focus();
    }
  }

  function setBusy(busy) {
    isBusy = Boolean(busy);
    sendBtn.replaceChildren(makeSvg(isBusy ? ICONS.stop : ICONS.send, 'ic-sm'));
    sendBtn.classList.toggle('is-stop', isBusy);
    sendBtn.type = isBusy ? 'button' : 'submit';
    sendBtn.setAttribute('aria-label', isBusy ? 'Stop generating response' : 'Send message');
    sendBtn.title = isBusy ? 'Stop request' : 'Send message';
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

  function setPromptsDrawer(open, { restoreFocus = false } = {}) {
    const show = Boolean(open) && currentSuggestions.length > 0;
    promptsDrawer.hidden = !show;
    promptsToggleBtn.setAttribute('aria-expanded', String(show));
    if (!show && restoreFocus) {
      promptsToggleBtn.focus();
    }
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
        new Promise((r) => setTimeout(r, 220)),
      ]);
    }
    if (panel.hasAttribute('data-closing')) {
      panel.removeAttribute('data-closing');
      panel.hidden = true;
    }
  }

  function syncLayout() {
    const dockedNow = isOpen && isDocked && window.innerWidth >= 1120;
    const mobileSheet = isOpen && !dockedNow && window.innerWidth <= 600;
    layout.classList.toggle('chat-docked', dockedNow);
    document.body.classList.toggle('aria-mobile-open', mobileSheet);
    dockBtn.setAttribute('aria-pressed', String(dockedNow));
    dockBtn.title = dockedNow ? 'Switch to floating panel' : 'Dock to right side';
    launcher.hidden = isOpen;
    if (isOpen) {
      panel.removeAttribute('data-closing');
      panel.hidden = false;
    } else {
      setInfoPopover(false);
      setPromptsDrawer(false);
      hidePanelAnimated();
    }
  }

  function isWelcomeShowing() {
    return Boolean(messagesEl.querySelector('.chat-welcome'));
  }

  function setOpen(next, { focusInput = true, restoreFocus = false } = {}) {
    const target = Boolean(next);
    if (!target && isOpen) {
      savedScrollTop = isWelcomeShowing() ? null : messagesEl.scrollTop;
      // Stop any active microphone capture or live voice loop if the user minimizes ARIA
      voiceAdapter.stopLiveConversation({ announce: false, silent: true });
      voiceAdapter.cancelDictation({ restoreDraft: true, announce: false });
      voiceAdapter.abortHoldToTalk();
    }

    isOpen = target;
    syncLayout();

    if (isOpen) {
      if (isWelcomeShowing()) {
        messagesEl.scrollTop = 0;
        setScrollCue(false);
      } else if (savedScrollTop !== null) {
        messagesEl.scrollTop = savedScrollTop;
        updateScrollCue();
      } else {
        scrollToBottom(false);
      }

      if (focusInput && !isTouchOrSmallViewport()) {
        input.focus({ preventScroll: true });
      }

      // Guard against browser scroll-into-view when focusing on fresh welcome screens
      if (isWelcomeShowing()) {
        requestAnimationFrame(() => {
          if (isWelcomeShowing()) {
            messagesEl.scrollTop = 0;
            setScrollCue(false);
          }
        });
      }
    } else if (restoreFocus && !launcher.hidden) {
      launcher.focus();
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
    if (isWelcomeShowing()) {
      setScrollCue(false);
      return;
    }
    setScrollCue(!(isNearBottom() || messagesEl.scrollHeight <= messagesEl.clientHeight + 48));
  }

  // Show or hide the "Latest" pill and reserve bottom room for it while it is visible.
  function setScrollCue(visible) {
    scrollBtn.hidden = !visible;
    scrollBtn.parentElement?.classList.toggle('has-scroll-cue', visible);
  }

  function scrollToBottom(smooth = true) {
    messagesEl.scrollTo({ top: messagesEl.scrollHeight, behavior: smooth ? 'smooth' : 'instant' });
    setScrollCue(false);
  }

  function revealNewCard(card, smooth = true) {
    const behavior = smooth ? 'smooth' : 'instant';
    if (card && card.offsetHeight > messagesEl.clientHeight - 56) {
      messagesEl.scrollTo({ top: Math.max(0, card.offsetTop - 12), behavior });
      updateScrollCue();
    } else {
      scrollToBottom(smooth);
    }
  }

  function clearFollowups() {
    messagesEl.querySelectorAll('.chat-followups').forEach((n) => n.remove());
  }

  function renderPromptsDrawer() {
    promptsEl.replaceChildren();
    promptsToggleBtn.hidden = currentSuggestions.length === 0;
    for (const p of currentSuggestions) {
      const btn = elNode('button', 'drawer-prompt-btn');
      btn.type = 'button';
      btn.title = p.question;
      const iconWrap = elNode('span', 'starter-ic');
      iconWrap.append(makeSvg(ICONS[p.icon] || ICONS.doc, 'ic-xs'));
      const meta = elNode('span', 'drawer-prompt-text');
      meta.append(elNode('strong', '', p.displayLabel), elNode('span', '', p.question));
      btn.append(iconWrap, meta, makeSvg(ICONS.arrow, 'ic-xs'));
      btn.addEventListener('click', () => {
        setPromptsDrawer(false);
        askQuestion(p.question, { autoSend: true });
      });
      promptsEl.append(btn);
    }
  }

  function renderWelcome() {
    responseCards.clear();
    messagesEl.replaceChildren();
    setActiveCase(null);
    setPromptsDrawer(false);
    savedScrollTop = null;

    const rawFirst = currentUser?.full_name?.trim()?.split(/\s+/)[0] || '';
    const greeting = rawFirst ? `Hi ${rawFirst}, I'm ARIA!` : "Hi there, I'm ARIA!";

    const wrap = elNode('div', 'chat-welcome');
    const hero = elNode('div', 'chat-welcome-head');

    const iconHalo = elNode('div', 'aria-welcome-halo');
    iconHalo.setAttribute('aria-hidden', 'true');
    iconHalo.append(makeAriaIcon(64, 'aria-icon--welcome'));
    hero.append(iconHalo);

    hero.append(
      elNode('h3', 'aria-welcome-title', greeting),
      elNode('p', 'aria-welcome-sub', 'How can I help you today?'),
      elNode('p', 'aria-welcome-expansion', 'Automated Reasoning & Insurance Assistant'),
    );
    wrap.append(hero);

    const starters = currentSuggestions.slice(0, 3);
    if (starters.length) {
      const list = elNode('div', 'starter-cards');
      list.setAttribute('aria-label', 'Suggested questions');
      for (const p of starters) {
        const btn = elNode('button', 'starter-card');
        btn.type = 'button';
        btn.title = p.question;
        btn.setAttribute('aria-label', `${p.displayLabel} — ${p.question}`);
        const left = elNode('span', 'starter-card-left');
        const ic = elNode('span', 'starter-ic');
        ic.append(makeSvg(ICONS[p.icon] || ICONS.doc, 'ic-xs'));
        left.append(ic, elNode('span', 'starter-card-label', p.displayLabel));
        btn.append(left, makeSvg(ICONS.arrow, 'ic-xs starter-arrow'));
        btn.addEventListener('click', () => askQuestion(p.question, { autoSend: true }));
        list.append(btn);
      }
      wrap.append(list);
    }

    const trustFoot = elNode('p', 'chat-welcome-foot', 'Private · Evidence-backed');
    wrap.append(trustFoot);

    messagesEl.append(wrap);
    messagesEl.scrollTop = 0;
    setScrollCue(false);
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
    card.dataset.outcome = 'conversational';
    const top = elNode('div', 'msg-top');
    const left = elNode('span', 'msg-badge-wrap');
    left.append(makeAriaIcon(22, 'aria-icon--message aria-icon--pending'));
    const dots = elNode('span', 'typing-dots');
    dots.setAttribute('aria-hidden', 'true');
    dots.append(elNode('i'), elNode('i'), elNode('i'));
    left.append(dots, elNode('span', 'msg-pending-label', 'ARIA is verifying the evidence…'));
    top.append(left);
    card.append(top);
    pendingNode = card;
    messagesEl.append(card);
    scrollToBottom(true);
  }

  function buildHumanHandoffCard(isCustomer) {
    const box = elNode('div', 'human-handoff-box');
    const head = elNode('div', 'human-handoff-head');
    head.append(makeSvg(ICONS.phone, 'ic-xs'), elNode('span', '', 'LaneSure Claims Desk · Demo contacts'));
    const rows = elNode('div', 'human-handoff-rows');

    const r1 = elNode('div', 'human-handoff-row');
    r1.append(
      elNode('span', 'human-handoff-k', 'Recorded Motor Claims Helpline'),
      elNode('span', 'human-handoff-v', '8 AM – 10 PM · All Days (incl. Public Holidays)'),
    );
    const r2 = elNode('div', 'human-handoff-row');
    r2.append(
      elNode('span', 'human-handoff-k', 'Claims Desk Email'),
      elNode('span', 'human-handoff-v mono', 'claims.desk@lanesure.example'),
    );
    rows.append(r1, r2);

    const actions = elNode('div', 'human-handoff-actions');
    const copyEmailBtn = elNode('button', 'followup-chip', 'Copy email');
    copyEmailBtn.type = 'button';
    copyEmailBtn.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText('claims.desk@lanesure.example');
        copyEmailBtn.textContent = 'Copied';
        setTimeout(() => { copyEmailBtn.textContent = 'Copy email'; }, 1500);
      } catch { /* ignore clipboard denial */ }
    });
    actions.append(copyEmailBtn);

    if (isCustomer && onOpenSupport) {
      const openBtn = elNode('button', 'followup-chip is-action', 'Open Helpline & Contact');
      openBtn.type = 'button';
      openBtn.addEventListener('click', () => {
        if (isTouchOrSmallViewport()) setOpen(false);
        onOpenSupport();
      });
      actions.append(openBtn);
    }

    box.append(head, rows, actions);
    return box;
  }

  function buildContextualFollowups(response, meta, outcome) {
    const chips = [];
    const mentioned = claimsNamed(`${response.answer || ''} ${lastQuestion || ''}`);
    const claimNo = mentioned[0] || activeCaseId;
    const isCustomer = currentUser?.role === 'customer';
    const intent = meta?.intent || '';
    const offersHuman = !response.refused && (meta?.offers_human ?? (outcome === 'not_found' || outcome === 'uncited'));

    if (offersHuman) {
      chips.push({ label: 'Talk to a human', question: 'Yes, I would like to talk to a human', primary: true });
      chips.push({ label: 'No thanks', question: 'No thanks' });
      if (isCustomer && onOpenSupport) {
        chips.push({ label: 'Helpline & Contact', action: 'open_support' });
      }
    } else if (meta?.topic === 'claim_procedure_guidance') {
      if (isCustomer && onRaiseClaim) {
        chips.push({ label: '+ Raise a Claim', action: 'raise_claim', primary: true });
      }
      chips.push({ label: 'Talk to a human', question: 'I want to talk to a human' });
    } else if (meta?.outcome === 'conversational' && (meta?.topic === 'greeting' || meta?.topic === 'capabilities' || meta?.topic === 'smalltalk')) {
      if (isCustomer) {
        chips.push(
          { label: 'My insured vehicles', question: 'What vehicles do I have?' },
          { label: 'My claims', question: 'What claims do I have?' },
          { label: 'Claim reporting deadline', question: 'How many hours do I have to intimate a claim?' },
        );
      } else {
        chips.push(
          { label: 'Claims awaiting manager', question: 'How many claims are waiting for a claims manager?' },
          { label: 'Tyre depreciation rule', question: 'What is the depreciation rate for tyres under wording v4?' },
          { label: 'Claim reporting deadline', question: 'What is the claim intimation deadline under wording v4?' },
        );
      }
    } else if (meta?.topic === 'customer_vehicles' && !response.refused) {
      const pols = [...new Set(((response.answer || '').match(/\b(?:LS-PC-\d{2}-\d{6}|LS-SELF-[A-F0-9]{6})\b/gi) || []))];
      if (pols[0]) {
        chips.push({ label: `Check IDV (${pols[0]})`, question: `What is the IDV for ${pols[0]}?` });
        chips.push({ label: `Expiry (${pols[0]})`, question: `When does ${pols[0]} expire?` });
      }
    } else if (claimNo && !response.refused && !meta?.topic?.startsWith('human_handoff')) {
      const valLower = String(response.value || '').toLowerCase();
      if (intent === 'claim_status' && PAYOUT_OK_STATUSES.has(valLower)) {
        chips.push({
          label: isCustomer ? 'Check estimated payout' : `Calculate payout (${claimNo})`,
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
        chips.push({ label: isCustomer ? 'View claim details' : `View ${claimNo} details`, dossier: claimNo });
      }
    }

    if (!chips.length) return null;
    const bar = elNode('div', 'chat-followups');
    for (const c of chips.slice(0, 3)) {
      const isAction = Boolean(c.dossier || c.primary || c.action);
      const b = elNode('button', `followup-chip${isAction ? ' is-action' : ''}`, c.label);
      b.type = 'button';
      if (c.dossier) {
        b.addEventListener('click', () => onOpenClaim(c.dossier));
      } else if (c.action === 'open_support' && onOpenSupport) {
        b.addEventListener('click', () => {
          if (isTouchOrSmallViewport()) setOpen(false);
          onOpenSupport();
        });
      } else if (c.action === 'raise_claim' && onRaiseClaim) {
        b.addEventListener('click', () => {
          if (isTouchOrSmallViewport()) setOpen(false);
          onRaiseClaim();
        });
      } else {
        b.addEventListener('click', () => askQuestion(c.question, { autoSend: true }));
      }
      bar.append(b);
    }
    return bar;
  }

  function badgeLabelForOutcome(outcome, hasSources) {
    if (outcome === 'answered' && hasSources) return 'Verified';
    if (outcome === 'refused') return 'Declined';
    if (outcome === 'not_found') return 'Not in records';
    if (outcome === 'clarify') return 'Clarification';
    if (outcome === 'no_figure') return 'Needs review';
    if (outcome === 'uncited') return 'Unverified';
    return OUTCOME_COPY[outcome]?.label || 'Response';
  }

  function appendAssistantCard({ response }, { metaOverride = undefined, msgIdOverride = null, skipVoiceAuto = false } = {}) {
    const shouldFollow = isNearBottom();
    removePending();

    const meta = metaOverride !== undefined ? metaOverride : lastMeta;
    const isCustomer = currentUser?.role === 'customer';
    const isConversational = !response.refused && meta?.outcome === 'conversational';
    const outcome = isConversational ? 'conversational'
      : meta?.offers_human && response.value === null ? 'no_figure' : classifyReply(response);
    const copy = isConversational
      ? { label: 'ARIA', headline: null }
      : (OUTCOME_COPY[outcome] || { label: 'Response', headline: null });
    const shownVal = displayValue(response);
    const friendlyHeading = statusDisplayHeading(response, meta);
    const checks = groundingChecks(response);
    const speakGate = speechDecision(response);
    const msgId = msgIdOverride || `aria-msg-${++messageSeq}`;

    // Track active case context when a claim ID is answered (not refused)
    if (!response.refused) {
      const ansClaims = claimsNamed(response.answer || '');
      const qClaims = claimsNamed(lastQuestion || '');
      if (ansClaims.length === 1) setActiveCase(ansClaims[0]);
      else if (qClaims.length === 1 && !/wording\s+v[345]/i.test(lastQuestion || '')) setActiveCase(qClaims[0]);
    }

    const card = elNode('article', 'msg-bot');
    card.dataset.outcome = outcome;

    // Header row: ARIA identity + accurate trust badge + safe Read Aloud + Copy + timestamp
    const top = elNode('div', 'msg-top');
    const speakerRow = elNode('div', 'msg-speaker');
    speakerRow.append(makeAriaIcon(22, 'aria-icon--message'), elNode('span', 'msg-speaker-name', 'ARIA'));
    if (!isConversational) {
      const badge = elNode('span', 'msg-badge');
      const badgeIcon = outcome === 'answered' ? ICONS.check : outcome === 'refused' ? ICONS.shieldX : ICONS.info;
      badge.append(makeSvg(badgeIcon, 'ic-xs'), document.createTextNode(badgeLabelForOutcome(outcome, response.sources.length > 0)));
      speakerRow.append(badge);
    }

    const tools = elNode('div', 'msg-tools');
    let speakBtn = null;
    if (speakGate.speak) {
      speakBtn = elNode('button', 'msg-tool-btn msg-speak-btn');
      speakBtn.type = 'button';
      speakBtn.title = 'Read aloud';
      speakBtn.setAttribute('aria-label', 'Read answer aloud');
      speakBtn.setAttribute('aria-pressed', 'false');
      speakBtn.append(makeSvg(ICONS.volume, 'ic-xs'));
      speakBtn.addEventListener('click', async () => {
        naturalTts.unlockAudio();
        const res = await voiceAdapter.speakResponse(msgId, response, { automatic: false });
        if (res.spoken) markCardSpoken(msgId);
      });
      tools.append(speakBtn);
    }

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
    top.append(speakerRow, tools);
    card.append(top);

    // Highlighted Key Figure or Safe Contextual Status Heading
    if (shownVal.kind === 'inr') {
      const callout = elNode('div', 'msg-callout');
      const kLabel = meta?.intent === 'payout'
        ? (isCustomer ? 'Estimated payable' : 'Calculated payable')
        : 'Amount';
      callout.append(
        elNode('span', 'msg-callout-k', kLabel),
        elNode('strong', 'msg-callout-v', shownVal.text),
      );
      card.append(callout);
    } else if (friendlyHeading) {
      card.append(elNode('p', 'msg-status-heading', friendlyHeading));
    } else if (shownVal.kind !== 'none' && meta?.topic !== 'human_handoff') {
      card.append(elNode('p', 'msg-figure', shownVal.text));
    } else if (copy.headline && outcome !== 'answered' && !meta?.offers_human) {
      card.append(elNode('p', 'msg-figure is-muted', copy.headline));
    }

    // Verbatim Grounded Answer Text (never rewritten)
    const ans = elNode('p', 'msg-text');
    appendFormattedAnswer(ans, response.answer, onOpenClaim);
    card.append(ans);

    if (!response.refused && (meta?.topic === 'human_handoff' || meta?.topic === 'helpline_info')) {
      card.append(buildHumanHandoffCard(isCustomer));
    }

    // Scannable Source Pills (friendly for customers, verbatim citation on hover & in evidence drawer)
    const parsedSources = response.sources.map((raw) => friendlySourceLabel(parseSource(raw), { isCustomer }));
    if (parsedSources.length > 0) {
      const citeBar = elNode('div', 'cite-pills');
      citeBar.setAttribute('aria-label', 'Verified sources');
      for (const info of parsedSources) {
        const pill = elNode('span', `cite-pill is-${info.kind}`);
        pill.title = info.title;
        pill.append(makeSvg(info.kind === 'db' ? ICONS.db : ICONS.doc, 'ic-xs'), document.createTextNode(info.label));
        citeBar.append(pill);
      }
      card.append(citeBar);
    }

    // Expandable Evidence & Verification Disclosure (hides raw ms latency from customer summary)
    let checkList = null;
    if (!isConversational) {
      const passCount = checks.filter((c) => c.status === 'pass').length;
      const allPass = passCount === checks.length;
      const details = document.createElement('details');
      details.className = 'msg-audit';
      const summary = document.createElement('summary');
      const sumLeft = elNode('span', 'audit-sum-left');

      const isVerifiedSummary = outcome === 'answered' && parsedSources.length > 0 && allPass;
      sumLeft.append(elNode('span', `audit-dot${isVerifiedSummary ? ' ok' : ' warn'}`));

      if (isCustomer && isVerifiedSummary) {
        const primarySrc = parsedSources[0].label.toLowerCase().includes('records')
          ? parsedSources[0].label.toLowerCase()
          : 'LaneSure policy documents';
        sumLeft.append(document.createTextNode(`Verified against ${primarySrc}`));
      } else {
        const label = meta?.offers_human ? 'What ARIA checked' : 'Response checks';
        sumLeft.append(document.createTextNode(isCustomer ? label : `${label} · ${passCount}/${checks.length} checks`));
      }

      const sumRight = elNode('span', 'audit-sum-right');
      if (!isCustomer && meta?.total_ms != null) {
        sumRight.append(elNode('span', 'mono audit-ms', `${Math.round(meta.total_ms)} ms`));
      }
      sumRight.append(elNode('span', 'audit-toggle-label', parsedSources.length ? 'View evidence' : 'View details'), elNode('span', 'audit-chev', '▾'));
      summary.append(sumLeft, sumRight);
      details.append(summary);

      const auditBody = elNode('div', 'audit-body');
      if (response.sources.length > 0) {
        const ul = elNode('ul', 'source-chips');
        for (const raw of response.sources) ul.append(elNode('li', '', raw));
        auditBody.append(ul);
      }
      checkList = elNode('ul', 'check-mini');
      for (const c of checks) {
        const li = elNode('li', '', `${c.status === 'pass' ? '✓' : '!'} ${c.text}`);
        li.dataset.status = c.status;
        checkList.append(li);
      }
      auditBody.append(checkList);

      if (meta) {
        const metaBits = [
          meta.handbook ? `handbook: ${meta.handbook}` : null,
          meta.planner ? `planner: ${meta.planner}` : null,
          meta.as_of ? `as_of: ${meta.as_of}` : null,
          meta.total_ms != null ? `latency: ${Math.round(meta.total_ms)} ms` : null,
          meta.request_id ? `req: ${meta.request_id}` : null,
        ].filter(Boolean);
        if (metaBits.length) auditBody.append(elNode('p', 'audit-meta mono', metaBits.join(' · ')));
      }

      details.append(auditBody);
      card.append(details);
    }

    responseCards.set(msgId, { speakBtn, checkList, spokenMarked: false });
    messagesEl.append(card);

    // Contextual Follow-Up Chips below latest reply
    const followups = buildContextualFollowups(response, meta, outcome);
    if (followups) messagesEl.append(followups);

    if (shouldFollow) {
      revealNewCard(card, true);
    } else {
      updateScrollCue();
    }

    // Optional standalone auto-read when NOT in Live Voice mode (Live Voice handles synchronized
    // speech + deferred reveal directly inside onEvent('answer')).
    if (!skipVoiceAuto) {
      const vState = voiceAdapter.getState();
      if (!vState.liveActive && vState.autoReadAloud && speakGate.speak) {
        voiceAdapter.speakResponse(msgId, response, { automatic: true }).then((res) => {
          if (res.spoken) markCardSpoken(msgId);
        });
      }
    }
  }

  function markCardSpoken(msgId) {
    const entry = responseCards.get(msgId);
    if (!entry || entry.spokenMarked || !entry.checkList) return;
    entry.spokenMarked = true;
    entry.checkList.append(elNode('li', '', '✓ Read aloud on device'));
  }

  function appendErrorCard(message) {
    const shouldFollow = isNearBottom();
    removePending();
    const card = elNode('article', 'msg-bot');
    card.dataset.outcome = 'error';
    const top = elNode('div', 'msg-top');
    const speakerRow = elNode('div', 'msg-speaker');
    const badge = elNode('span', 'msg-badge');
    badge.append(makeSvg(ICONS.shieldX, 'ic-xs'), document.createTextNode('Connection issue'));
    speakerRow.append(makeAriaIcon(22, 'aria-icon--message'), elNode('span', 'msg-speaker-name', 'ARIA'), badge);
    top.append(speakerRow, elNode('span', 'msg-time-inline', nowTime()));
    card.append(top, elNode('p', 'msg-text', message));
    messagesEl.append(card);
    if (shouldFollow) scrollToBottom(true);
    else updateScrollCue();
  }

  function onEvent(type, d) {
    switch (type) {
      case 'listening':
        // Secondary Hold-to-Talk active inside Voice Preferences
        httCaption.hidden = false;
        httCaption.textContent = 'ARIA is listening… release to send.';
        statusEl.textContent = 'ARIA is listening…';
        break;
      case 'listening_stopped':
        httCaption.hidden = true;
        httCaption.textContent = '';
        if (statusEl.textContent === 'ARIA is listening…') statusEl.textContent = '';
        break;
      case 'caption':
        httCaption.hidden = false;
        httCaption.textContent = d.text || 'Listening…';
        break;
      case 'confirm':
        // Hold-to-Talk low confidence routes to the same editable transcript review UX
        setInfoPopover(false);
        handleTranscriptReady({ text: d.text, lowConfidence: true });
        break;
      case 'pending':
        lastQuestion = d.question || '';
        reviewBar.hidden = true;
        setInfoPopover(false);
        setPromptsDrawer(false);
        setBusy(true);
        statusEl.textContent = '';
        appendUserBubble(d.question);
        appendPendingBubble();
        break;
      case 'answer':
        setBusy(false);
        statusEl.textContent = '';
        if (voiceAdapter.getState().liveActive) {
          // Hold back rendering the text card until audio actually begins playing (onLiveReveal),
          // so the text never spoils ARIA's voice before Kokoro/TTS starts speaking.
          const msgId = `aria-msg-${++messageSeq}`;
          deferredLiveReply = { msgId, response: d.response, meta: lastMeta, flushed: false };
          voiceAdapter.handleLiveAnswer(msgId, d.response).then((res) => {
            flushDeferredLiveReply();
            if (res?.spoken) markCardSpoken(msgId);
          });
        } else {
          appendAssistantCard(d);
        }
        break;
      case 'cancelled':
        removePending();
        setBusy(false);
        voiceAdapter.handleLiveError('Stopped — tap Resume to speak again.');
        statusEl.textContent = 'Stopped.';
        setTimeout(() => {
          if (statusEl.textContent === 'Stopped.') statusEl.textContent = '';
        }, 2000);
        break;
      case 'error':
        setBusy(false);
        if (d.stage === 'ask') {
          statusEl.textContent = '';
          appendErrorCard("ARIA couldn't connect. Please try again.");
          voiceAdapter.handleLiveError("ARIA couldn't connect — tap Resume to try again.");
        } else if (d.stage === 'contract') {
          statusEl.textContent = '';
          appendErrorCard('The reply did not match the /ask contract and was withheld.');
          voiceAdapter.handleLiveError('Reply withheld for safety — tap Resume to continue.');
        } else {
          renderVoiceNotice({
            kind: 'fallback',
            tone: 'warn',
            title: '',
            body: d.reason === 'not-allowed'
              ? 'Allow microphone access to speak to ARIA. You can still type.'
              : "ARIA couldn't hear you. Please try again.",
            reason: d.reason,
          });
        }
        break;
      default:
        break;
    }
  }

  // --- Composer sizing, submit & voice event listeners ---

  function resizeInput() {
    if (supportsFieldSizing) return;
    input.style.height = 'auto';
    input.style.height = `${Math.min(input.scrollHeight, 128)}px`;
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
    voiceAdapter.dismissReview({ keepText: true });
    voiceAdapter.stopPlayback({ silent: true });
    input.value = '';
    resizeInput();
    syncSendState();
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

  // Bottom microphone tap-to-dictate & Live Conversational Voice controls
  micBtn.addEventListener('click', () => {
    setInfoPopover(false);
    setPromptsDrawer(false);
    voiceAdapter.startDictation({ currentDraft: input.value });
  });

  liveVoiceBtn?.addEventListener('click', () => {
    naturalTts.unlockAudio();
    earcons.unlock();
    setInfoPopover(false);
    setPromptsDrawer(false);
    voiceAdapter.startLiveConversation();
  });

  recLiveBtn?.addEventListener('click', () => {
    naturalTts.unlockAudio();
    earcons.unlock();
    voiceAdapter.startLiveConversation();
  });

  livePauseBtn?.addEventListener('click', () => {
    if (voiceAdapter.getState().livePhase === 'paused') {
      naturalTts.unlockAudio();
      earcons.unlock();
      voiceAdapter.resumeLiveConversation();
    } else {
      voiceAdapter.pauseLiveConversation();
    }
  });

  liveEndBtn?.addEventListener('click', () => {
    voiceAdapter.stopLiveConversation({ announce: true });
    if (!isTouchOrSmallViewport()) input.focus({ preventScroll: true });
  });

  liveTextBtn?.addEventListener('click', () => {
    voiceAdapter.stopLiveConversation({ announce: false });
    if (!isTouchOrSmallViewport()) input.focus({ preventScroll: true });
  });

  liveBargeInToggle?.addEventListener('click', () => {
    bargeInEnabled = !bargeInEnabled;
    liveBargeInToggle.setAttribute('aria-pressed', String(bargeInEnabled));
    liveBargeInToggle.classList.toggle('is-bargein-on', bargeInEnabled);
    liveBargeInToggle.textContent = bargeInEnabled ? 'Auto-interrupt' : 'Manual interrupt';
    const phase = voiceAdapter.getState().livePhase;
    if (bargeInEnabled && phase === 'speaking' && bargeInSupported) {
      bargeInMonitor.start();
    } else {
      stopBargeInMonitor();
    }
    updateBargeInHint(phase);
  });

  const handleLiveStageTap = () => {
    const phase = voiceAdapter.getState().livePhase;
    if (phase === 'speaking' || phase === 'thinking' || phase === 'preparing' || phase === 'cooldown') {
      stopBargeInMonitor();
      naturalTts.unlockAudio();
      earcons.unlock();
      voiceAdapter.interruptLiveSpeaking();
    } else if (phase === 'paused' || phase === 'confirming') {
      naturalTts.unlockAudio();
      earcons.unlock();
      voiceAdapter.resumeLiveConversation();
    }
  };
  liveOrbBtn?.addEventListener('click', handleLiveStageTap);
  liveBarsEl?.addEventListener('click', handleLiveStageTap);

  livePrimaryBtn?.addEventListener('click', () => {
    naturalTts.unlockAudio();
    earcons.unlock();
    const phase = voiceAdapter.getState().livePhase;
    if (phase === 'speaking' || phase === 'thinking' || phase === 'preparing' || phase === 'cooldown') {
      stopBargeInMonitor();
      voiceAdapter.interruptLiveSpeaking();
    } else if (phase === 'paused') {
      voiceAdapter.resumeLiveConversation();
    } else if (phase === 'listening') {
      voiceAdapter.sendLiveNow();
    }
  });

  liveConfirmSend?.addEventListener('click', () => {
    naturalTts.unlockAudio();
    voiceAdapter.confirmLiveTranscript(liveConfirmInput?.value || '');
  });

  liveConfirmInput?.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      if (event.isComposing || event.keyCode === 229) return;
      naturalTts.unlockAudio();
      voiceAdapter.confirmLiveTranscript(liveConfirmInput.value);
    }
  });

  liveConfirmRetry?.addEventListener('click', () => {
    naturalTts.unlockAudio();
    earcons.unlock();
    voiceAdapter.resumeLiveConversation();
  });

  voiceSelect?.addEventListener('change', () => {
    naturalTts.setVoice(voiceSelect.value);
  });

  recCancelBtn.addEventListener('click', () => {
    voiceAdapter.cancelDictation({ restoreDraft: true });
    if (!isTouchOrSmallViewport()) input.focus({ preventScroll: true });
  });

  recFinishBtn.addEventListener('click', () => {
    voiceAdapter.finishDictation();
  });

  reviewRerecordBtn.addEventListener('click', () => {
    voiceAdapter.startDictation({ currentDraft: input.value });
  });

  reviewCancelBtn.addEventListener('click', () => {
    voiceAdapter.cancelDictation({ restoreDraft: true });
    if (!isTouchOrSmallViewport()) input.focus({ preventScroll: true });
  });

  // Header info & voice preferences controls
  infoBtn.addEventListener('click', (e) => {
    e.stopPropagation();
    setPromptsDrawer(false);
    const opening = infoPopover.hidden;
    setInfoPopover(opening);
    if (opening) {
      // Refresh local TTS status lazily when user opens Voice Preferences
      naturalTts.available().catch(() => {});
    }
  });
  infoCloseBtn.addEventListener('click', () => setInfoPopover(false, { restoreFocus: true }));

  autoReadToggle.addEventListener('click', () => {
    const next = autoReadToggle.getAttribute('aria-checked') !== 'true';
    voiceAdapter.setAutoReadAloud(next);
  });

  // Secondary Hold-to-Talk (preserves VoiceController auto-submission on confident speech)
  const pressHoldTalk = (event) => {
    if (event.type === 'keydown' && (event.repeat || (event.key !== ' ' && event.key !== 'Enter'))) return;
    event.preventDefault();
    voiceAdapter.startHoldToTalk();
  };
  const releaseHoldTalk = (event) => {
    if (event.type === 'keyup' && event.key !== ' ' && event.key !== 'Enter') return;
    voiceAdapter.stopHoldToTalk();
  };
  httBtn.addEventListener('pointerdown', pressHoldTalk);
  httBtn.addEventListener('keydown', pressHoldTalk);
  httBtn.addEventListener('pointerup', releaseHoldTalk);
  httBtn.addEventListener('pointercancel', releaseHoldTalk);
  httBtn.addEventListener('pointerleave', releaseHoldTalk);
  httBtn.addEventListener('keyup', releaseHoldTalk);

  // Close info popover on outside click
  document.addEventListener('pointerdown', (event) => {
    if (!infoPopover.hidden && !infoPopover.contains(event.target) && !infoBtn.contains(event.target)) {
      setInfoPopover(false);
    }
  });

  // Core panel & navigation controls
  launcher.addEventListener('click', () => setOpen(true));
  topbarBtn.addEventListener('click', () => setOpen(!isOpen, { restoreFocus: isOpen }));
  closeBtn.addEventListener('click', () => setOpen(false, { restoreFocus: true }));
  dockBtn.addEventListener('click', toggleDock);
  scrollBtn.addEventListener('click', () => scrollToBottom(true));
  messagesEl.addEventListener('scroll', updateScrollCue, { passive: true });

  promptsToggleBtn.addEventListener('click', () => {
    setInfoPopover(false);
    setPromptsDrawer(promptsDrawer.hidden);
  });
  promptsCloseBtn.addEventListener('click', () => setPromptsDrawer(false, { restoreFocus: true }));

  contextDossierBtn.addEventListener('click', () => {
    if (activeCaseId && onOpenClaim) onOpenClaim(activeCaseId);
  });
  contextClearBtn.addEventListener('click', () => {
    lastMeta = null;
    controller.conversationId = newConversationId();
    setActiveCase(null);
    if (!isWelcomeShowing()) {
      appendDivider('Claim context cleared · New topic');
    }
    if (!isTouchOrSmallViewport()) input.focus({ preventScroll: true });
  });

  newBtn.addEventListener('click', () => {
    voiceAdapter.resetSession({ preservePrefs: true });
    controller.interrupt('new_chat');
    setBusy(false);
    setInfoPopover(false);
    lastMeta = null;
    controller.conversationId = newConversationId();
    renderWelcome();
    statusEl.textContent = '';
    if (!isTouchOrSmallViewport()) input.focus({ preventScroll: true });
  });

  window.addEventListener('resize', syncLayout);

  document.addEventListener('keydown', (event) => {
    if (layout.closest('[hidden]')) return;
    if (event.key === 'Escape') {
      if (document.querySelector('dialog[open]')) return;

      // Priority 1: interrupt speaking or exit live voice / cancel active dictation or hold-to-talk
      const liveNow = voiceAdapter.getState();
      if (liveNow.liveActive) {
        stopBargeInMonitor();
        if (liveNow.livePhase === 'speaking' || liveNow.livePhase === 'preparing') {
          voiceAdapter.interruptLiveSpeaking();
        } else {
          voiceAdapter.stopLiveConversation({ announce: true });
        }
        return;
      }
      if (voiceAdapter.cancelDictation({ restoreDraft: true })) return;
      if (voiceAdapter.abortHoldToTalk()) return;

      // Priority 2: stop active TTS playback (without cancelling an unrelated text /ask!)
      if (voiceAdapter.stopPlayback()) return;

      // Priority 3: close popovers / drawers
      if (!infoPopover.hidden) {
        setInfoPopover(false, { restoreFocus: true });
        return;
      }
      if (!promptsDrawer.hidden) {
        setPromptsDrawer(false, { restoreFocus: true });
        return;
      }

      // Priority 4: cancel in-flight request or minimize floating panel
      const stopped = controller.interrupt('escape');
      if (!stopped && isOpen && !isDocked) {
        setOpen(false, { restoreFocus: true });
      }
    } else if (event.key === ' ' && !event.repeat && !event.metaKey && !event.ctrlKey && !event.altKey) {
      const liveNow = voiceAdapter.getState();
      if (isOpen && liveNow.liveActive) {
        const active = document.activeElement;
        const inField = active && (active.tagName === 'INPUT' || active.tagName === 'TEXTAREA' || active.tagName === 'SELECT');
        const onOtherBtn = active && active.tagName === 'BUTTON' && active !== liveOrbBtn;
        if (!inField && !onOtherBtn) {
          event.preventDefault();
          handleLiveStageTap();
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

  function updateContext({ prompts = null, asOf = null, hasPolicies = null, hasClaims = null } = {}) {
    if (prompts !== null) rawPrompts = prompts;
    if (asOf !== null) {
      currentAsOf = asOf;
      infoAsOf.textContent = asOf;
    }
    if (hasPolicies !== null) sessionFlags.hasPolicies = Boolean(hasPolicies);
    if (hasClaims !== null) sessionFlags.hasClaims = Boolean(hasClaims);
    currentSuggestions = preparePromptSuggestions(rawPrompts, currentUser?.role || 'customer', sessionFlags);
    renderPromptsDrawer();
    if (isWelcomeShowing()) {
      renderWelcome();
    }
  }

  function setSession(user, prompts = [], { asOf = '2026-12-18', hasPolicies = true, hasClaims = true } = {}) {
    deferredLiveReply = null;
    stopBargeInMonitor();
    voiceAdapter.resetSession({ preservePrefs: false });
    controller.interrupt('session_changed');
    controller.disableVoice();
    setBusy(false);

    currentUser = user;
    rawPrompts = prompts || [];
    currentAsOf = asOf;
    sessionFlags = { hasPolicies: Boolean(hasPolicies), hasClaims: Boolean(hasClaims) };
    currentSuggestions = preparePromptSuggestions(rawPrompts, user.role, sessionFlags);

    controller.setCaller({ id: user.id, role: user.role });
    lastMeta = null;
    controller.conversationId = newConversationId();

    identitySub.textContent = `${user.id} · ${ROLE_SCOPE_COPY[user.role] || user.role}`;
    infoAsOf.textContent = asOf;
    statusEl.textContent = '';

    renderPromptsDrawer();
    renderWelcome();

    isOpen = false;
    isDocked = false;
    savedScrollTop = null;
    syncLayout();
    syncSendState();
  }

  function askQuestion(question, { autoSend = false } = {}) {
    setOpen(true, { focusInput: !autoSend });
    setPromptsDrawer(false);
    setInfoPopover(false);
    voiceAdapter.stopLiveConversation({ announce: false, silent: true });
    voiceAdapter.cancelDictation({ restoreDraft: false, announce: false });
    voiceAdapter.abortHoldToTalk();
    if (autoSend) {
      voiceAdapter.stopPlayback({ silent: true });
      input.value = '';
      resizeInput();
      syncSendState();
      controller.submitTyped(question);
    } else {
      input.value = question;
      resizeInput();
      syncSendState();
      input.focus({ preventScroll: true });
    }
  }

  function clearSession() {
    deferredLiveReply = null;
    stopBargeInMonitor();
    voiceAdapter.resetSession({ preservePrefs: false });
    controller.interrupt('logout');
    controller.disableVoice();
    lastMeta = null;
    controller.conversationId = newConversationId();
    setBusy(false);
    isOpen = false;
    isDocked = false;
    savedScrollTop = null;
    syncLayout();

    currentUser = null;
    rawPrompts = [];
    currentSuggestions = [];
    lastQuestion = '';
    responseCards.clear();
    setActiveCase(null);
    setPromptsDrawer(false);
    setInfoPopover(false);
    input.value = '';
    resizeInput();
    syncSendState();
    statusEl.textContent = '';
    identitySub.textContent = 'Verified session';
    messagesEl.replaceChildren();
    promptsEl.replaceChildren();
  }

  return { setSession, updateContext, askQuestion, clearSession, setOpen };
}
