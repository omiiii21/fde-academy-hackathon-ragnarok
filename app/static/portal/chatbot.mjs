// Enterprise LaneSure Claims Desk Assistant: floating bottom-right concierge with 1-click right-side docking.
// Routes exclusively through authenticated POST /api/portal/ask and reuses tested voice & grounding helpers
// from /portal/voice-lib/. Zero innerHTML with API data.

import { VoiceController } from '/portal/voice-lib/voice-core.mjs';
import { onDeviceSttProvider, onDeviceTtsProvider } from '/portal/voice-lib/providers.mjs';
import {
  OUTCOME_COPY,
  answerSegments,
  classifyReply,
  displayValue,
  groundingChecks,
  idSegments,
  parseSource,
} from '/portal/voice-lib/desk-view.mjs';

const ROLE_TITLES = {
  customer: 'Policyholder',
  claims_executive: 'Claims Executive',
  claims_manager: 'Claims Manager',
};

const VOICE_REASONS = {
  voice_off: 'Voice is off. Typing always works.',
  no_provider: 'No speech engine available in this browser.',
  provider_check_failed: "Couldn't inspect this device's speech engine.",
  no_speech_recognition: 'Web Speech recognition is not available here.',
  insecure_context: 'Mic requires localhost or HTTPS; typing works normally on WiFi HTTP.',
  on_device_not_supported: 'Browser lacks on-device processLocally recognition (Chrome 139+); mic stays off.',
  on_device_model_not_installed: 'Chrome on-device speech pack is not installed; typing stays active.',
  on_device_unavailable: 'On-device English recognition is unavailable here.',
  no_speech_synthesis: 'Browser speech synthesis unavailable.',
  no_on_device_voice: 'No local on-device voice found.',
  'not-allowed': 'Microphone permission was denied.',
  'audio-capture': 'No microphone detected.',
  'no-speech': 'No speech heard; try again.',
};

const elNode = (tag, cls = '', text = null) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== null) n.textContent = text;
  return n;
};

function newConversationId() {
  const rand = globalThis.crypto?.randomUUID?.() || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  return `portal-${rand.slice(0, 12)}`;
}

function appendFormattedAnswer(container, text) {
  for (const seg of answerSegments(text)) {
    if (seg.amount) {
      container.append(elNode('span', 'amt', seg.text));
    } else {
      for (const part of idSegments(seg.text)) {
        container.append(part.id ? elNode('span', 'rid', part.text) : document.createTextNode(part.text));
      }
    }
  }
}

export function createPortalChatbot() {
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
  const voiceBadge = document.getElementById('chat-voice-badge');
  const voiceDetail = document.getElementById('chat-voice-detail');
  const caption = document.getElementById('chat-caption');
  const captionText = document.getElementById('chat-caption-text');
  const confirmBox = document.getElementById('chat-confirm');
  const identitySub = document.getElementById('chat-identity-sub');
  const promptsEl = document.getElementById('chat-prompts');
  const messagesEl = document.getElementById('chat-messages');
  const form = document.getElementById('chat-form');
  const input = document.getElementById('chat-input');
  const sendBtn = document.getElementById('chat-send-btn');
  const statusEl = document.getElementById('chat-status');

  let currentUser = null;
  let currentPrompts = [];
  let pendingNode = null;
  let lastMeta = null;
  let isOpen = false;
  let isDocked = false;
  let holding = false;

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

  function syncLayout() {
    panel.hidden = !isOpen;
    launcher.hidden = isOpen;
    const dockedNow = isOpen && isDocked && window.innerWidth >= 1120;
    layout.classList.toggle('chat-docked', dockedNow);
    dockBtn.setAttribute('aria-pressed', String(dockedNow));
    dockBtn.title = dockedNow ? 'Switch to floating widget' : 'Dock to right side';
  }

  function setOpen(next) {
    isOpen = Boolean(next);
    syncLayout();
    if (isOpen) {
      input.focus({ preventScroll: true });
      scrollToBottom();
    }
  }

  function toggleDock() {
    isDocked = !isDocked;
    if (!isOpen) isOpen = true;
    syncLayout();
  }

  function scrollToBottom() {
    messagesEl.scrollTop = messagesEl.scrollHeight;
  }

  function renderIntro() {
    messagesEl.replaceChildren();
    const roleLabel = ROLE_TITLES[currentUser?.role] || 'User';
    const card = elNode('div', 'chat-intro');
    card.append(elNode('strong', '', `Hi ${currentUser?.full_name?.split(' ')[0] || 'there'} — Claims Desk Assistant ready`));
    const desc = currentUser?.role === 'customer'
      ? 'Ask about your active policies, claim milestones, payable calculations, or grievance timelines. Every answer is verified against your governing LaneSure wording.'
      : currentUser?.role === 'claims_manager'
        ? `Signed in as ${roleLabel}. Query claim payouts, fraud indicators, full contacts, or policy schedules. All database writes and approvals remain disabled.`
        : `Signed in as ${roleLabel}. Check claim statuses, survey dates, or policy rules. Policyholder contacts are automatically masked to the last four digits.`;
    card.append(elNode('span', '', desc));
    messagesEl.append(card);
  }

  function renderPrompts() {
    promptsEl.replaceChildren();
    for (const p of currentPrompts) {
      const btn = elNode('button', 'prompt-chip', p.label);
      btn.type = 'button';
      btn.title = p.question;
      btn.addEventListener('click', () => askQuestion(p.question, { autoSend: true }));
      promptsEl.append(btn);
    }
  }

  function removePending() {
    if (pendingNode) {
      pendingNode.remove();
      pendingNode = null;
    }
  }

  function appendUserBubble(text) {
    const intro = messagesEl.querySelector('.chat-intro');
    if (intro) intro.remove();
    messagesEl.append(elNode('div', 'msg-user', text));
    scrollToBottom();
  }

  function appendPendingBubble() {
    removePending();
    const card = elNode('article', 'msg-bot');
    card.dataset.outcome = 'clarify';
    const top = elNode('div', 'msg-top');
    top.append(elNode('span', 'msg-badge', 'Checking records…'));
    card.append(top, elNode('p', 'msg-text', 'Validating role permissions, clauses, and deterministic calculations…'));
    pendingNode = card;
    messagesEl.append(card);
    scrollToBottom();
  }

  function appendAssistantCard({ response, speech }) {
    removePending();
    const outcome = classifyReply(response);
    const copy = OUTCOME_COPY[outcome] || { label: 'Response', headline: null };
    const shownVal = displayValue(response);
    const checks = groundingChecks(response);
    const meta = lastMeta;

    const card = elNode('article', 'msg-bot');
    card.dataset.outcome = outcome;

    const top = elNode('div', 'msg-top');
    top.append(elNode('span', 'msg-badge', copy.label));
    if (meta?.total_ms != null) {
      top.append(elNode('span', 'msg-ms', `${Math.round(meta.total_ms)} ms`));
    }
    card.append(top);

    if (shownVal.kind !== 'none') {
      card.append(elNode('p', 'msg-figure', shownVal.text));
    } else if (copy.headline) {
      card.append(elNode('p', 'msg-figure', copy.headline));
    }

    const ans = elNode('p', 'msg-text');
    appendFormattedAnswer(ans, response.answer);
    card.append(ans);

    const details = document.createElement('details');
    details.className = 'msg-sources';
    if (response.sources.length > 0) details.open = true;

    const summary = document.createElement('summary');
    const srcCount = response.sources.length;
    summary.append(
      elNode('span', '', srcCount ? `Verified sources (${srcCount})` : 'Contract & safety checks'),
      elNode('span', '', '▾'),
    );
    details.append(summary);

    if (srcCount > 0) {
      const ul = elNode('ul', 'source-chips');
      for (const raw of response.sources) {
        const parsed = parseSource(raw);
        const text = parsed.kind === 'database'
          ? `database: ${parsed.tables.join(', ')}`
          : parsed.kind === 'document' && parsed.locator
            ? `${parsed.file} · ${parsed.locator}`
            : raw;
        ul.append(elNode('li', '', text));
      }
      details.append(ul);
    }

    const checkList = elNode('ul', 'check-mini');
    for (const c of checks) {
      const li = elNode('li', '', `${c.status === 'pass' ? '✓' : '!'} ${c.text}`);
      li.dataset.status = c.status;
      checkList.append(li);
    }
    if (speech?.speak) checkList.append(elNode('li', '', '✓ Read aloud on device'));
    details.append(checkList);

    card.append(details);
    messagesEl.append(card);
    scrollToBottom();
  }

  function appendErrorCard(message) {
    removePending();
    const card = elNode('article', 'msg-bot');
    card.dataset.outcome = 'error';
    const top = elNode('div', 'msg-top');
    top.append(elNode('span', 'msg-badge', 'Error'));
    card.append(top, elNode('p', 'msg-text', message));
    messagesEl.append(card);
    scrollToBottom();
  }

  function renderVoiceCaps(c) {
    const vIn = c.input === 'voice';
    const vOut = c.output === 'speech';
    talkBtn.disabled = !vIn;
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
        caption.hidden = false;
        captionText.textContent = '';
        confirmBox.hidden = true;
        statusEl.textContent = 'Listening… release to send.';
        break;
      case 'listening_stopped':
        talkBtn.textContent = 'Hold to talk';
        break;
      case 'caption':
        caption.hidden = false;
        captionText.textContent = d.text;
        break;
      case 'confirm':
        input.value = d.text;
        confirmBox.textContent = 'Low confidence — please review your question below and send.';
        confirmBox.hidden = false;
        input.focus();
        statusEl.textContent = 'Confirm transcript.';
        break;
      case 'pending':
        confirmBox.hidden = true;
        caption.hidden = true;
        sendBtn.disabled = true;
        statusEl.textContent = 'Checking records…';
        appendUserBubble(d.question);
        appendPendingBubble();
        break;
      case 'answer':
        sendBtn.disabled = false;
        statusEl.textContent = d.response.refused ? 'Declined per policy.' : 'Verified reply.';
        appendAssistantCard(d);
        break;
      case 'cancelled':
        removePending();
        sendBtn.disabled = false;
        statusEl.textContent = 'Cancelled.';
        break;
      case 'speaking':
        statusEl.textContent = 'Reading aloud… (Esc stops)';
        break;
      case 'spoken':
        statusEl.textContent = 'Done.';
        break;
      case 'playback_stopped':
        statusEl.textContent = 'Stopped reading.';
        break;
      case 'error':
        sendBtn.disabled = false;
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

  // --- Controls & Modern Web Guidance IME-safe Enter Submit ---

  function resizeInput() {
    input.style.height = 'auto';
    input.style.height = `${Math.min(input.scrollHeight, 108)}px`;
  }
  input.addEventListener('input', resizeInput);

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    const q = input.value.trim();
    if (!q) return;
    input.value = '';
    resizeInput();
    confirmBox.hidden = true;
    controller.submitTyped(q);
  });

  // Modern Web Guidance: ime-safe-enter-submit (isComposing + keyCode === 229 fallback)
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      if (event.isComposing || event.keyCode === 229) return;
      form.requestSubmit();
    }
  });

  launcher.addEventListener('click', () => setOpen(true));
  topbarBtn.addEventListener('click', () => setOpen(!isOpen));
  closeBtn.addEventListener('click', () => setOpen(false));
  dockBtn.addEventListener('click', toggleDock);

  newBtn.addEventListener('click', () => {
    controller.interrupt('new_chat');
    controller.conversationId = newConversationId();
    renderIntro();
    statusEl.textContent = 'New conversation started.';
    input.focus();
  });

  voiceToggle.addEventListener('click', async () => {
    if (!voiceBar.hidden) {
      controller.disableVoice();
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
        if (!stopped && isOpen && !isDocked) setOpen(false);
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

  function setSession(user, prompts = []) {
    controller.interrupt('session_changed');
    controller.disableVoice();
    voiceBar.hidden = true;
    currentUser = user;
    currentPrompts = prompts;
    controller.setCaller({ id: user.id, role: user.role });
    controller.conversationId = newConversationId();
    identitySub.textContent = `${user.id} · ${ROLE_TITLES[user.role] || user.role} · Verified`;
    statusEl.textContent = '';
    renderPrompts();
    renderIntro();
    // Start minimized to the bottom-right enterprise launcher so the full dashboard breathes cleanly
    isOpen = false;
    isDocked = false;
    syncLayout();
  }

  function askQuestion(question, { autoSend = false } = {}) {
    setOpen(true);
    if (autoSend) {
      input.value = '';
      resizeInput();
      controller.submitTyped(question);
    } else {
      input.value = question;
      resizeInput();
      input.focus();
    }
  }

  function clearSession() {
    controller.interrupt('logout');
    controller.disableVoice();
    isOpen = false;
    isDocked = false;
    syncLayout();
    currentUser = null;
    currentPrompts = [];
    messagesEl.replaceChildren();
    promptsEl.replaceChildren();
  }

  return { setSession, askQuestion, clearSession, setOpen };
}
