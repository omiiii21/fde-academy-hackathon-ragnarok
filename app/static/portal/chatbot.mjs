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
  formatDuration,
  friendlySourceLabel,
  preparePromptSuggestions,
  statusDisplayHeading,
} from './aria-voice.mjs?v=20261219b';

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

export function createPortalChatbot({ onOpenClaim = null } = {}) {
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

  function announceSR(text) {
    if (!a11yAnnouncer || !text) return;
    a11yAnnouncer.textContent = '';
    requestAnimationFrame(() => {
      a11yAnnouncer.textContent = text;
    });
  }

  const rawStt = onDeviceSttProvider(globalThis);
  const rawTts = onDeviceTtsProvider(globalThis);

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
    tts: rawTts,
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
  });

  let wasRecordingUi = false;
  function renderVoiceState(st) {
    const isRecording = st.state === 'listening' || st.state === 'finishing';
    const isChecking = st.state === 'checking';

    composeView.hidden = isRecording;
    recordingView.hidden = !isRecording;
    composerShell.classList.toggle('is-recording', isRecording);

    if (isRecording) {
      recLabel.textContent = st.liveTranscript || (st.state === 'finishing' ? 'Finalizing transcript…' : 'ARIA is listening…');
      recTimer.textContent = formatDuration(st.elapsedSec);
      recFinishBtn.disabled = st.state === 'finishing';
      if (!wasRecordingUi && !st.timerTick && !st.interimOnly) {
        recFinishBtn.focus({ preventScroll: true });
      }
    }
    wasRecordingUi = isRecording;

    micBtn.classList.toggle('is-checking', isChecking);
    micBtn.setAttribute('aria-busy', String(isChecking));
    micBtn.disabled = isChecking || st.state === 'installing';
    micBtn.setAttribute('aria-label', isChecking ? 'Checking microphone availability' : 'Speak to ARIA');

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
      // Stop any active microphone capture if the user minimizes ARIA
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
    } else if (claimNo && !response.refused) {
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

  function badgeLabelForOutcome(outcome, hasSources) {
    if (outcome === 'answered' && hasSources) return 'Verified';
    if (outcome === 'refused') return 'Declined';
    if (outcome === 'not_found') return 'Not in records';
    if (outcome === 'clarify') return 'Clarification';
    if (outcome === 'no_figure') return 'Pending assessment';
    if (outcome === 'uncited') return 'Unverified';
    return OUTCOME_COPY[outcome]?.label || 'Response';
  }

  function appendAssistantCard({ response }) {
    const shouldFollow = isNearBottom();
    removePending();

    const meta = lastMeta;
    const isCustomer = currentUser?.role === 'customer';
    const isConversational = !response.refused && meta?.outcome === 'conversational';
    const outcome = isConversational ? 'conversational' : classifyReply(response);
    const copy = isConversational
      ? { label: 'ARIA', headline: null }
      : (OUTCOME_COPY[outcome] || { label: 'Response', headline: null });
    const shownVal = displayValue(response);
    const friendlyHeading = statusDisplayHeading(response, meta);
    const checks = groundingChecks(response);
    const speakGate = speechDecision(response);
    const msgId = `aria-msg-${++messageSeq}`;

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
    } else if (shownVal.kind !== 'none') {
      card.append(elNode('p', 'msg-figure', shownVal.text));
    } else if (copy.headline && outcome !== 'answered') {
      card.append(elNode('p', 'msg-figure is-muted', copy.headline));
    }

    // Verbatim Grounded Answer Text (never rewritten)
    const ans = elNode('p', 'msg-text');
    appendFormattedAnswer(ans, response.answer, onOpenClaim);
    card.append(ans);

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
      sumLeft.append(elNode('span', `audit-dot${isVerifiedSummary ? ' ok' : allPass ? ' ok' : ' warn'}`));

      if (isCustomer && isVerifiedSummary) {
        const primarySrc = parsedSources[0].label.toLowerCase().includes('records')
          ? parsedSources[0].label.toLowerCase()
          : 'LaneSure policy documents';
        sumLeft.append(document.createTextNode(`Verified against ${primarySrc}`));
      } else if (isCustomer) {
        sumLeft.append(document.createTextNode('How ARIA verified this'));
      } else {
        sumLeft.append(document.createTextNode(`How ARIA verified this · ${passCount}/${checks.length} checks`));
      }

      const sumRight = elNode('span', 'audit-sum-right');
      if (!isCustomer && meta?.total_ms != null) {
        sumRight.append(elNode('span', 'mono audit-ms', `${Math.round(meta.total_ms)} ms`));
      }
      sumRight.append(elNode('span', 'audit-toggle-label', 'View evidence'), elNode('span', 'audit-chev', '▾'));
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
    const followups = buildContextualFollowups(response, meta);
    if (followups) messagesEl.append(followups);

    if (shouldFollow) {
      revealNewCard(card, true);
    } else {
      updateScrollCue();
    }

    // Optional automatic read-aloud (only when user explicitly enabled the preference)
    if (voiceAdapter.getState().autoReadAloud && speakGate.speak) {
      voiceAdapter.speakResponse(msgId, response, { automatic: true }).then((res) => {
        if (res.spoken) markCardSpoken(msgId);
      });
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
        appendAssistantCard(d);
        break;
      case 'cancelled':
        removePending();
        setBusy(false);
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
        } else if (d.stage === 'contract') {
          statusEl.textContent = '';
          appendErrorCard('The reply did not match the /ask contract and was withheld.');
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

  // Bottom microphone tap-to-dictate controls
  micBtn.addEventListener('click', () => {
    setInfoPopover(false);
    setPromptsDrawer(false);
    voiceAdapter.startDictation({ currentDraft: input.value });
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
    setInfoPopover(infoPopover.hidden);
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

      // Priority 1: cancel active dictation or hold-to-talk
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
    voiceAdapter.resetSession({ preservePrefs: false });
    controller.interrupt('logout');
    controller.disableVoice();
    controller.conversationId = newConversationId();
    setBusy(false);
    isOpen = false;
    isDocked = false;
    savedScrollTop = null;
    syncLayout();

    currentUser = null;
    rawPrompts = [];
    currentSuggestions = [];
    lastMeta = null;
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
