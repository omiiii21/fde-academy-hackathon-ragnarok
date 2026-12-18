// Wires the page to the voice core. Rendering uses textContent only, so nothing in a reply becomes markup.
import { LIMITS, VoiceController, httpAsk } from './voice-core.mjs';
import { onDeviceSttProvider, onDeviceTtsProvider } from './providers.mjs';

const $ = (id) => document.getElementById(id);
const el = {
  preset: $('preset'), userId: $('user-id'), role: $('user-role'),
  toggle: $('voice-toggle'), badge: $('mode-badge'), detail: $('mode-detail'),
  talk: $('talk'), stop: $('stop'), caption: $('caption'), confirm: $('confirm'),
  form: $('typed'), question: $('question'), status: $('status'), card: $('answer-card'),
};

const REASONS = {
  voice_off: 'voice is off',
  no_provider: 'no speech engine is configured',
  provider_check_failed: "the speech engine couldn't be checked",
  no_speech_recognition: 'this browser has no speech recognition',
  insecure_context: 'the mic only works when this page is opened on 127.0.0.1 or localhost',
  on_device_not_supported: "this browser can't promise on-device recognition (needs the Web Speech processLocally option, Chrome 139+), so the mic stays off rather than send audio to a server",
  on_device_model_not_installed: "this browser's on-device speech model isn't installed; this page won't download one",
  on_device_unavailable: 'on-device recognition is not available for English here',
  no_speech_synthesis: 'this browser has no speech synthesis',
  no_on_device_voice: 'no on-device voice was found',
  'not-allowed': 'microphone permission was denied',
  'service-not-allowed': 'the browser blocked speech recognition',
  'audio-capture': 'no microphone was found',
  'language-not-supported': 'the on-device model does not support this language',
  'no-speech': 'no speech was heard; try again',
  aborted: 'listening stopped',
  network: 'the recognizer needed a network connection, which this page does not allow',
};
const why = (code) => REASONS[code] || String(code || 'unknown');

const CONFIRM_TEXT = {
  low_confidence: "I'm not sure I heard that right. Check the question below, fix it if needed, and press Send.",
  confidence_unknown: "The recognizer didn't say how sure it was. Check the question below and press Send.",
  too_long: 'That was too long to send as one question. Shorten it below and press Send.',
};
const SPEECH_TEXT = {
  text_only: 'Shown as text only (voice output is off).',
  contact_details: 'Not read aloud: it includes contact details. Shown on screen only.',
  looks_like_a_credential: 'Not read aloud: it looks like it contains a credential. Shown on screen only.',
  too_long_to_read: 'Not read aloud: too long. Shown on screen only.',
  no_answer: 'Nothing to read aloud.',
};

function newConversationId() {
  const rand = globalThis.crypto?.randomUUID?.() || String(Math.random()).slice(2);
  return `voice-${rand.slice(0, 12)}`;
}

const controller = new VoiceController({
  ask: httpAsk('/voice/ask'),
  stt: onDeviceSttProvider(globalThis),
  tts: onDeviceTtsProvider(globalThis),
  caller: { id: el.userId.value.trim(), role: el.role.value },
  conversationId: newConversationId(),
  onEvent,
});

function setStatus(text) {
  el.status.textContent = text;
}

function renderCapabilities(c) {
  const voiceIn = c.input === 'voice';
  const voiceOut = c.output === 'speech';
  el.talk.disabled = !voiceIn;
  el.toggle.setAttribute('aria-pressed', String(voiceIn || voiceOut));
  el.toggle.textContent = voiceIn || voiceOut ? 'Turn voice off' : 'Turn on voice (on-device only)';
  el.badge.className = `badge ${voiceIn && voiceOut ? 'voice' : voiceIn || voiceOut ? 'partial' : 'text'}`;
  el.badge.textContent = voiceIn && voiceOut ? 'On-device voice in and out' : voiceIn ? 'Voice in, text out' : voiceOut ? 'Text in, voice out' : 'Text only';
  if (c.inputReason === 'voice_off' && c.outputReason === 'voice_off') {
    el.detail.textContent = 'Voice is off. Type your question below.';
    return;
  }
  const parts = [];
  parts.push(voiceIn ? 'Mic: on-device recognition, push-to-talk.' : `Mic off, type instead: ${why(c.inputReason)}.`);
  parts.push(voiceOut ? 'Answers: read aloud by an on-device voice, sources stay on screen.' : `Answers shown as text only: ${why(c.outputReason)}.`);
  el.detail.textContent = parts.join(' ');
}

function line(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  n.textContent = text;
  return n;
}

function renderAnswer({ question, via, response, speech }) {
  el.card.replaceChildren();
  el.card.append(line('p', 'asked', `${via === 'voice' ? 'Heard and sent' : 'Sent'}: “${question}”`));
  if (response.refused) el.card.append(line('p', 'declined', 'Declined'));
  el.card.append(line('p', 'answer-text', response.answer));
  const value = response.value === null ? 'none' : String(response.value);
  el.card.append(line('p', 'value', `Short answer (value): ${value}`));
  const h = line('h3', '', 'Sources');
  el.card.append(h);
  if (response.sources.length) {
    const ul = document.createElement('ul');
    ul.className = 'sources';
    for (const s of response.sources) ul.append(line('li', '', s));
    el.card.append(ul);
  } else {
    el.card.append(line('p', 'muted', response.refused ? 'None: a declined answer cites nothing.' : 'None returned.'));
  }
  el.card.append(line('p', 'speech', speech.speak ? 'Read aloud verbatim by the on-device voice.' : SPEECH_TEXT[speech.reason] || 'Not read aloud.'));
}

function onEvent(type, d) {
  switch (type) {
    case 'capabilities':
      renderCapabilities(d);
      break;
    case 'listening':
      el.talk.classList.add('live');
      el.caption.textContent = '';
      el.confirm.hidden = true;
      setStatus('Listening… release to send.');
      break;
    case 'listening_stopped':
      el.talk.classList.remove('live');
      break;
    case 'caption':
      el.caption.textContent = d.text;
      break;
    case 'confirm':
      el.question.value = d.text;
      el.confirm.textContent = CONFIRM_TEXT[d.reason] || 'Check the question below and press Send.';
      el.confirm.hidden = false;
      el.question.focus();
      setStatus('Not sent yet.');
      break;
    case 'ignored':
      setStatus(d.reason === 'empty' ? 'Nothing to send.' : 'Not sent.');
      break;
    case 'pending':
      el.confirm.hidden = true;
      setStatus(`Asking: “${d.question}”`);
      break;
    case 'cancelled':
      setStatus('Cancelled the previous question.');
      break;
    case 'stale':
      break; // a reply for a question the user moved on from: dropped, never shown or spoken
    case 'playback_stopped':
      setStatus('Stopped reading the answer.');
      break;
    case 'answer':
      renderAnswer(d);
      setStatus(d.response.refused ? 'Declined.' : 'Answered.');
      break;
    case 'speaking':
      setStatus('Reading the answer aloud… (Stop or Esc to interrupt)');
      break;
    case 'spoken':
      setStatus('Done.');
      break;
    case 'error':
      el.talk.classList.remove('live');
      if (d.stage === 'ask') setStatus("The claims assistant didn't answer. Nothing was read aloud. Try again.");
      else if (d.stage === 'contract') setStatus("The reply wasn't in the expected /ask shape, so it isn't shown or read aloud.");
      else if (d.stage === 'tts') setStatus(`Couldn't read the answer aloud (${why(d.reason)}). It is on screen.`);
      else if (d.stage === 'input') setStatus(`Questions must be under ${LIMITS.maxQuestionChars} characters.`);
      else setStatus(`Mic: ${why(d.reason)}. You can type instead.`);
      break;
    default:
      break;
  }
}

// --- controls -------------------------------------------------------------------------------------------

el.preset.addEventListener('change', () => {
  const [id, role] = el.preset.value.split('|');
  el.userId.value = id;
  el.role.value = role;
  controller.setCaller({ id, role });
});
el.userId.addEventListener('change', () => controller.setCaller({ id: el.userId.value.trim(), role: el.role.value }));
el.role.addEventListener('change', () => controller.setCaller({ id: el.userId.value.trim(), role: el.role.value }));

el.toggle.addEventListener('click', async () => {
  const c = controller.capabilities();
  if (c.input === 'voice' || c.output === 'speech') {
    controller.disableVoice();
    setStatus('Voice off.');
    return;
  }
  el.toggle.disabled = true;
  setStatus('Checking this device for on-device speech…');
  try {
    await controller.enableVoice();
    setStatus('');
  } finally {
    el.toggle.disabled = false;
  }
});

let holding = false;
function press(event) {
  if (el.talk.disabled || holding) return;
  if (event.type === 'keydown' && (event.repeat || (event.key !== ' ' && event.key !== 'Enter'))) return;
  event.preventDefault();
  holding = true;
  controller.startListening();
}
function release(event) {
  if (!holding) return;
  if (event.type === 'keyup' && event.key !== ' ' && event.key !== 'Enter') return;
  holding = false;
  controller.stopListening();
}
el.talk.addEventListener('pointerdown', press);
el.talk.addEventListener('keydown', press);
el.talk.addEventListener('pointerup', release);
el.talk.addEventListener('pointercancel', release);
el.talk.addEventListener('pointerleave', release);
el.talk.addEventListener('keyup', release);

function stopAll() {
  holding = false;
  controller.abortListening();
  if (!controller.interrupt('stop_pressed')) setStatus('Nothing to stop.');
}
el.stop.addEventListener('click', stopAll);
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape') stopAll();
});

el.form.addEventListener('submit', (event) => {
  event.preventDefault();
  const text = el.question.value;
  el.question.value = '';
  el.confirm.hidden = true;
  controller.submitTyped(text);
});

renderCapabilities(controller.capabilities());
