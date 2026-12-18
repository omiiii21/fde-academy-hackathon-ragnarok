// The claims desk page: wires the DOM to the voice core and renders /ask replies. Rendering uses createElement
// and textContent only, so nothing in a reply ever becomes markup. Every value, source and answer shown is the
// reply's own; the view model (desk-view.mjs) only classifies, formats and checks it.
import { LIMITS, VoiceController, httpAsk } from './voice-core.mjs';
import { onDeviceSttProvider, onDeviceTtsProvider } from './providers.mjs';
import {
  DEMO_PERSONAS, OUTCOME_COPY, OUTCOME_NOTE, ROLE_LABELS, answerSegments, claimsNamed, classifyReply, displayValue,
  groundingChecks, idSegments, parseSource, personaLabel,
} from './desk-view.mjs';

const $ = (id) => document.getElementById(id);
const el = {
  world: $('world-label'), persona: $('persona'), personaNote: $('persona-note'),
  custom: $('custom-caller'), customId: $('custom-id'), customRole: $('custom-role'), caseValue: $('case-value'),
  form: $('ask-form'), question: $('question'), askStatus: $('ask-status'), confirm: $('confirm'),
  talk: $('talk'), talkLabel: $('talk-label'), toggle: $('voice-toggle'), stop: $('stop'), voiceState: $('voice-state'),
  caption: $('caption'), captionText: $('caption-text'), prompts: $('prompts'),
  result: $('result'), resultBody: $('result-body'), evidenceBody: $('evidence-body'), announce: $('announce'),
};

const WORLD = document.querySelector('meta[name="ask-world"]')?.content === 'synthetic' ? 'synthetic' : 'unspecified';
const REDUCED_MOTION = globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;

const REASONS = {
  voice_off: 'voice is off',
  no_provider: 'no speech engine is configured',
  provider_check_failed: "the speech engine couldn't be checked",
  no_speech_recognition: 'this browser has no speech recognition',
  insecure_context: 'the mic only works when this page is opened on 127.0.0.1 or localhost',
  on_device_not_supported: "this browser can't promise on-device recognition (it needs the Web Speech processLocally option, Chrome 139 or later), so the mic stays off rather than send audio to a server",
  on_device_model_not_installed: "this browser's on-device speech model isn't installed, and this page won't download one",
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
  low_confidence: "Not sure I heard that right. Check the question above, fix it if needed, and press Enter.",
  confidence_unknown: "The recognizer didn't say how sure it was. Check the question above and press Enter.",
  too_long: 'That was too long to send as one question. Shorten it above and press Enter.',
};
const SPEECH_TEXT = {
  text_only: 'Not read aloud: voice output is off.',
  contact_details: 'Not read aloud: it includes contact details.',
  looks_like_a_credential: 'Not read aloud: it looks like it holds a credential.',
  too_long_to_read: 'Not read aloud: too long.',
  no_answer: 'Nothing to read aloud.',
};

// --- small DOM helpers ------------------------------------------------------------------------------------

function h(tag, attrs = {}, ...children) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') n.className = v;
    else n.setAttribute(k, v === true ? '' : String(v));
  }
  for (const c of children.flat()) if (c !== null && c !== undefined && c !== false && c !== '') n.append(c);
  return n;
}

// Text with each record ID in a no-wrap span; the characters are unchanged.
function withIds(text) {
  return idSegments(text).map((s) => (s.id ? h('span', { class: 'rid' }, s.text) : s.text));
}

function fill(node, ...children) {
  node.replaceChildren(...children.flat().filter((c) => c !== null && c !== undefined && c !== false && c !== ''));
}

function icon(name) {
  return $(`icon-${name}`).content.firstElementChild.cloneNode(true);
}

function announce(text) {
  el.announce.textContent = '';
  requestAnimationFrame(() => {
    el.announce.textContent = text;
  });
}

function setAskStatus(text, tone = '') {
  el.askStatus.textContent = text;
  el.askStatus.dataset.tone = tone;
}

// --- persona and case -------------------------------------------------------------------------------------

function populatePersonas() {
  const groups = new Map();
  for (const p of DEMO_PERSONAS) {
    if (!groups.has(p.group)) groups.set(p.group, h('optgroup', { label: p.group }));
    groups.get(p.group).append(h('option', { value: p.key }, personaLabel(p)));
  }
  const other = h('optgroup', { label: 'Other' }, h('option', { value: 'custom' }, 'Type a caller ID…'));
  el.persona.replaceChildren(...groups.values(), other);
  el.persona.value = DEMO_PERSONAS[0].key;
}

const currentPersona = () => DEMO_PERSONAS.find((p) => p.key === el.persona.value) || null;

function currentCaller() {
  const p = currentPersona();
  if (p) return { id: p.id, role: p.role };
  return { id: el.customId.value.trim().toUpperCase(), role: el.customRole.value };
}

function personaNote() {
  const p = currentPersona();
  const base = "Sent as the request's caller. Not a sign-in.";
  if (!p) return 'Typed for a local rehearsal and never stored. Not a sign-in.';
  const extra = [p.note, WORLD === 'synthetic' ? null : 'Demo personas exist only in the synthetic world.'].filter(Boolean);
  return [base, ...extra].join(' ');
}

function renderPrompts() {
  const p = currentPersona();
  el.prompts.replaceChildren(...(p ? p.prompts : []).map((item) => {
    const btn = h('button', { type: 'button', class: 'prompt' },
      h('span', { class: 'prompt-q' }, withIds(item.question)),
      h('span', { class: 'prompt-tests' }, item.tests));
    btn.addEventListener('click', () => {
      el.question.value = item.question;
      updateCase();
      el.question.focus();
      el.question.setSelectionRange(item.question.length, item.question.length);
      setAskStatus('Press Enter or Ask to send it.');
    });
    return h('li', {}, btn);
  }));
  el.prompts.closest('.try').hidden = !p;
}

let lastAskedCase = [];
function updateCase() {
  const typed = claimsNamed(el.question.value);
  const ids = typed.length ? typed : lastAskedCase;
  el.caseValue.textContent = ids.length ? ids.join(', ') : 'None named yet';
  el.caseValue.classList.toggle('is-empty', !ids.length);
}

function newConversationId() {
  const rand = globalThis.crypto?.randomUUID?.() || String(Math.random()).slice(2);
  return `desk-${rand.slice(0, 12)}`;
}

// --- the controller ---------------------------------------------------------------------------------------

const controller = new VoiceController({
  ask: httpAsk('/voice/ask'),
  stt: onDeviceSttProvider(globalThis),
  tts: onDeviceTtsProvider(globalThis),
  caller: { id: DEMO_PERSONAS[0].id, role: DEMO_PERSONAS[0].role },
  conversationId: newConversationId(),
  onEvent,
});

const turn = { question: '', via: 'typed', startedAt: 0, request: null, pending: false, speaking: false, timer: null };

function refreshStop() {
  el.stop.hidden = !(turn.pending || turn.speaking || controller.listening);
}

function stopTimer() {
  clearInterval(turn.timer);
  turn.timer = null;
}

// --- result rendering -------------------------------------------------------------------------------------

const EMPTY_RESULT = "The answer lands here: one outcome, the desk's decision in its own words, and the exact clauses and tables it rests on.";
const EMPTY_EVIDENCE = 'Ask a question to see each cited clause, the database tables read, and the checks this page runs on the reply.';

function setState(state) {
  el.result.dataset.state = state;
  if (state === 'waiting') el.result.setAttribute('aria-busy', 'true');
  else el.result.removeAttribute('aria-busy');
}

// On a narrow screen the result can start below the fold: bring it into view once, when a question goes.
function revealResult() {
  const top = el.result.getBoundingClientRect().top;
  if (top > window.innerHeight - 160) el.result.scrollIntoView({ block: 'start', behavior: REDUCED_MOTION ? 'auto' : 'smooth' });
}

function askedLine(question, via) {
  return h('p', { class: 'asked' },
    h('span', { class: 'asked-label' }, via === 'voice' ? 'Heard and sent' : 'You asked'),
    h('span', { class: 'asked-q' }, '“', withIds(question), '”'));
}

function renderEmpty() {
  stopTimer();
  setState('empty');
  fill(el.resultBody, h('p', { class: 'empty-note' }, EMPTY_RESULT));
  fill(el.evidenceBody, h('p', { class: 'empty-note' }, EMPTY_EVIDENCE));
}

function renderWaiting() {
  setState('waiting');
  const secs = h('span', { class: 'wait-secs', 'aria-hidden': 'true' }, '0 s');
  fill(el.resultBody, 
    askedLine(turn.question, turn.via),
    h('div', { class: 'outcome' },
      h('div', { class: 'figure-block' },
        h('p', { class: 'figure figure-words figure-wait' }, 'Checking…'),
        h('p', { class: 'figure-label' }, 'Waiting for /ask ', secs)),
      h('div', { class: 'trail trail-wait' }, h('span', { class: 'skeleton' }), h('span', { class: 'skeleton short' }))),
    h('p', { class: 'result-note' }, 'The desk answers within 60 seconds. Stop or Esc cancels; a reply that arrives after that is dropped, never shown or read aloud.'),
  );
  fill(el.evidenceBody, h('p', { class: 'empty-note' }, 'Waiting for the reply.'), requestBlock());
  stopTimer();
  turn.timer = setInterval(() => {
    secs.textContent = `${Math.round((performance.now() - turn.startedAt) / 1000)} s`;
  }, 1000);
}

function citeButton(p, n) {
  const btn = h('button', { type: 'button', class: 'cite', 'aria-controls': `src-${n}`, 'aria-label': `Source ${n}: ${p.raw}. Show it in the evidence.` },
    h('span', { class: 'cite-n', 'aria-hidden': 'true' }, String(n)));
  if (p.kind === 'document') {
    btn.append(h('span', { class: 'cite-doc' }, p.file));
    btn.append(h('span', { class: 'cite-loc' }, p.locator || 'no locator named'));
  } else if (p.kind === 'database') {
    btn.append(h('span', { class: 'cite-doc' }, p.tables.length ? p.tables.join(', ') : 'tables not named'));
    btn.append(h('span', { class: 'cite-loc' }, 'Database tables'));
  } else {
    btn.append(h('span', { class: 'cite-doc' }, p.raw));
  }
  btn.addEventListener('click', () => openSource(n));
  return btn;
}

function openSource(n) {
  const d = $(`src-${n}`);
  if (!d) return;
  d.open = true;
  d.scrollIntoView({ block: 'nearest', behavior: REDUCED_MOTION ? 'auto' : 'smooth' });
  d.querySelector('summary').focus({ preventScroll: true });
  d.classList.remove('flash');
  void d.offsetWidth; // restart the highlight
  d.classList.add('flash');
}

function figureClasses(shown, text) {
  if (shown.kind === 'none') return 'figure figure-words';
  return ['figure', `figure-${shown.kind}`, text.length > 12 ? 'figure-long' : ''].filter(Boolean).join(' ');
}

function speechNote(speech) {
  return speech.speak ? 'Read aloud, verbatim.' : SPEECH_TEXT[speech.reason] || 'Not read aloud.';
}

function renderAnswer({ question, via, response, speech }) {
  stopTimer();
  const kind = classifyReply(response);
  const copy = OUTCOME_COPY[kind];
  const shown = displayValue(response);
  const parsed = response.sources.map(parseSource);
  const elapsed = (performance.now() - turn.startedAt) / 1000; // seconds, measured on this page
  setState(kind);

  const figureText = shown.kind === 'none' ? copy.headline : shown.text;
  const figure = h('p', { class: figureClasses(shown, figureText) }, figureText);
  const block = h('div', { class: 'figure-block' }, figure, h('p', { class: `figure-label label-${kind}` }, copy.label));
  const trail = parsed.length
    ? h('div', { class: `trail trail-${kind}` }, h('ol', { class: 'cites', 'aria-label': 'Sources' }, parsed.map((p, i) => h('li', {}, citeButton(p, i + 1)))))
    : h('div', { class: `trail trail-${kind}` }, h('p', { class: 'trail-note' }, OUTCOME_NOTE[kind] || ''));

  const decision = h('p', { class: 'decision' },
    answerSegments(response.answer).flatMap((s) => (s.amount ? [h('span', { class: 'amt' }, s.text)] : withIds(s.text))));

  const p = currentPersona();
  const caller = turn.request?.user || currentCaller();
  const who = p ? personaLabel(p) : `${ROLE_LABELS[caller.role] || caller.role} · ${caller.id}`;
  const caseIds = kind === 'refused' ? [] : claimsNamed(question);
  const meta = h('p', { class: 'result-meta' },
    h('span', {}, `Asked as ${who}`),
    caseIds.length ? h('span', {}, `Case ${caseIds.join(', ')}`) : null,
    h('span', {}, elapsed < 1 ? `${Math.max(1, Math.round(elapsed * 1000))} ms` : `${elapsed.toFixed(1)} s`),
    h('span', {}, speechNote(speech)));

  fill(el.resultBody, askedLine(question, via), h('div', { class: 'outcome' }, block, trail), decision, meta);
  renderEvidence(response, parsed, kind);

  lastAskedCase = caseIds;
  updateCase();
  const spoken = shown.kind === 'none' ? copy.headline : shown.text;
  const sourceCount = parsed.length ? `${parsed.length} source${parsed.length === 1 ? '' : 's'}.` : 'No sources.';
  announce(`${copy.label}: ${spoken}. ${sourceCount}`);
  if (kind === 'clarify') el.question.placeholder = 'Answer the desk’s question, with the claim number';
}

function sourceDetails(p, n) {
  const summary = h('summary', {}, h('span', { class: 'src-n', 'aria-hidden': 'true' }, String(n)));
  const rows = [];
  if (p.kind === 'document') {
    summary.append(h('span', { class: 'src-doc' }, p.file), h('span', { class: 'src-loc' }, p.locator || 'no locator named'));
    rows.push(['File', p.file], ['Deciding clause, section or schedule', p.locator || 'Not named in the source']);
  } else if (p.kind === 'database') {
    summary.append(h('span', { class: 'src-doc' }, p.tables.join(', ') || 'tables not named'), h('span', { class: 'src-loc' }, 'Database tables'));
    rows.push(['Tables /ask read for this caller', p.tables.length ? p.tables.join(', ') : 'Not named']);
  } else {
    summary.append(h('span', { class: 'src-doc' }, p.raw));
  }
  rows.push(['Exactly as returned', h('code', {}, p.raw)]);
  const dl = h('dl', { class: 'src-dl' }, rows.flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, v)]));
  return h('details', { id: `src-${n}`, class: `src src-${p.kind}` }, summary, dl);
}

function requestBlock() {
  const r = turn.request;
  if (!r) return null;
  return h('div', { class: 'request' },
    h('h3', { class: 'evidence-h' }, 'Sent to /ask'),
    h('dl', { class: 'request-dl' },
      h('dt', {}, 'Question'), h('dd', {}, withIds(r.question)),
      h('dt', {}, 'Caller'), h('dd', {}, `${r.user.id} · ${r.user.role}`),
      h('dt', {}, 'Conversation'), h('dd', {}, r.conversation_id || 'none')));
}

function renderEvidence(response, parsed, kind) {
  const parts = [];
  if (parsed.length) {
    parts.push(h('h3', { class: 'evidence-h' }, `Sources · ${parsed.length}`));
    parts.push(h('ol', { class: 'sources' }, parsed.map((p, i) => h('li', {}, sourceDetails(p, i + 1)))));
  } else {
    const none = {
      refused: 'Nothing cited. A refusal returns no value and no sources.',
      not_found: "None. A not_found reply means LaneSure's trusted documents and records didn't settle the question, so there is nothing to cite.",
    };
    parts.push(h('h3', { class: 'evidence-h' }, 'Sources · 0'));
    parts.push(h('p', { class: 'evidence-empty' }, none[kind] || 'No source was returned.'));
  }
  parts.push(h('h3', { class: 'evidence-h' }, 'Checks on this page'));
  parts.push(h('ul', { class: 'checks' }, groundingChecks(response).map((c) =>
    h('li', { 'data-status': c.status }, icon(c.status), h('span', {}, c.text)))));
  parts.push(requestBlock());
  fill(el.evidenceBody, ...parts.filter(Boolean));
}

function renderProblem({ headline, label, note, retry }) {
  stopTimer();
  setState('error');
  const actions = retry && turn.question
    ? h('p', { class: 'result-actions' }, (() => {
      const b = h('button', { type: 'button', class: 'btn btn-quiet' }, icon('retry'), h('span', {}, 'Ask again'));
      b.addEventListener('click', () => controller.submitTyped(turn.question));
      return b;
    })())
    : null;
  fill(el.resultBody, 
    turn.question ? askedLine(turn.question, turn.via) : null,
    h('div', { class: 'outcome', role: 'alert' },
      h('div', { class: 'figure-block' }, h('p', { class: 'figure figure-words' }, headline), h('p', { class: 'figure-label label-error' }, label)),
      h('div', { class: 'trail trail-error' }, h('p', { class: 'trail-note' }, note))),
    actions,
  );
  fill(el.evidenceBody, h('p', { class: 'evidence-empty' }, 'No reply to ground. Nothing was shown or read aloud.'), requestBlock());
}

function renderStopped() {
  stopTimer();
  setState('stopped');
  fill(el.resultBody, 
    turn.question ? askedLine(turn.question, turn.via) : null,
    h('div', { class: 'outcome' },
      h('div', { class: 'figure-block' }, h('p', { class: 'figure figure-words' }, 'Stopped'), h('p', { class: 'figure-label' }, 'Cancelled before the reply')),
      h('div', { class: 'trail trail-stopped' }, h('p', { class: 'trail-note' }, 'If the reply arrives now it is dropped, never shown or read aloud.'))),
  );
  fill(el.evidenceBody, h('p', { class: 'evidence-empty' }, 'No reply to ground.'), requestBlock());
}

// --- voice capability -------------------------------------------------------------------------------------

function renderCapabilities(c) {
  const voiceIn = c.input === 'voice';
  const voiceOut = c.output === 'speech';
  const on = voiceIn || voiceOut;
  el.talk.hidden = !voiceIn;
  el.toggle.setAttribute('aria-pressed', String(on));
  el.toggle.textContent = on ? 'Turn voice off' : 'Turn on voice';
  if (c.inputReason === 'voice_off' && c.outputReason === 'voice_off') {
    el.voiceState.dataset.tone = '';
    el.voiceState.textContent = "Voice is off. Typing always works; voice uses only this device's own speech engine.";
    return;
  }
  el.voiceState.dataset.tone = voiceIn && voiceOut ? 'ok' : 'limited';
  if (!on) {
    el.voiceState.textContent = `No on-device speech engine here (mic: ${why(c.inputReason)}; voice: ${why(c.outputReason)}). Typing works, and answers stay on screen.`;
    return;
  }
  const parts = [];
  parts.push(voiceIn ? 'Mic: on-device recognition. Hold the button, or hold Space on it, and release to send.' : `Mic off: ${why(c.inputReason)}. Type instead.`);
  parts.push(voiceOut ? 'Answers are read aloud by an on-device voice; sources stay on screen.' : `Answers stay on screen: ${why(c.outputReason)}.`);
  el.voiceState.textContent = parts.join(' ');
}

// --- controller events ------------------------------------------------------------------------------------

function onEvent(type, d) {
  switch (type) {
    case 'capabilities':
      renderCapabilities(d);
      break;
    case 'listening':
      el.talk.classList.add('live');
      el.talkLabel.textContent = 'Listening… release to send';
      el.caption.hidden = false;
      el.captionText.textContent = '';
      el.confirm.hidden = true;
      refreshStop();
      break;
    case 'listening_stopped':
      el.talk.classList.remove('live');
      el.talkLabel.textContent = 'Hold to talk';
      if (!el.captionText.textContent) el.caption.hidden = true;
      refreshStop();
      break;
    case 'caption':
      el.caption.hidden = false;
      el.captionText.textContent = d.text;
      break;
    case 'confirm':
      el.question.value = d.text;
      el.confirm.textContent = CONFIRM_TEXT[d.reason] || 'Check the question above and press Enter.';
      el.confirm.hidden = false;
      el.caption.hidden = true;
      updateCase();
      el.question.focus();
      setAskStatus('Not sent yet.');
      break;
    case 'ignored':
      setAskStatus(d.reason === 'empty' ? 'Type a question first.' : 'Not sent.', 'warn');
      break;
    case 'pending':
      Object.assign(turn, { question: d.question, via: d.via, startedAt: performance.now(), pending: true,
        request: { question: d.question, user: { ...controller.caller }, conversation_id: controller.conversationId } });
      el.confirm.hidden = true;
      el.caption.hidden = true;
      setAskStatus('');
      lastAskedCase = claimsNamed(d.question);
      updateCase();
      renderWaiting();
      revealResult();
      announce('Asking the claims desk.');
      refreshStop();
      break;
    case 'cancelled':
      turn.pending = false;
      if (['stop_pressed', 'voice_off', 'barge_in'].includes(d.reason)) {
        renderStopped();
        announce('Stopped.');
      }
      refreshStop();
      break;
    case 'stale':
      break; // a reply for a question the user moved on from: dropped, never shown or spoken
    case 'playback_stopped':
      turn.speaking = false;
      setAskStatus('Stopped reading the answer.');
      refreshStop();
      break;
    case 'answer':
      turn.pending = false;
      renderAnswer(d);
      refreshStop();
      break;
    case 'speaking':
      turn.speaking = true;
      setAskStatus('Reading the answer aloud. Stop or Esc interrupts.');
      refreshStop();
      break;
    case 'spoken':
      turn.speaking = false;
      setAskStatus('');
      refreshStop();
      break;
    case 'error':
      el.talk.classList.remove('live');
      el.talkLabel.textContent = 'Hold to talk';
      if (d.stage === 'ask') {
        turn.pending = false;
        renderProblem(d.reason === 'timeout'
          ? { headline: 'No reply', label: 'Timed out', note: 'The claims desk did not answer within 65 seconds. Nothing was shown or read aloud.', retry: true }
          : { headline: 'No reply', label: 'Endpoint error', note: "The local adapter got no usable reply from /ask: it is not running on this machine, or its reply broke the contract. Nothing was shown or read aloud.", retry: true });
        announce('The claims desk did not answer.');
      } else if (d.stage === 'contract') {
        turn.pending = false;
        renderProblem({ headline: 'Not shown', label: 'Reply failed the contract', note: "The reply wasn't in the /ask shape, so it is neither shown nor read aloud.", retry: true });
        announce("The reply couldn't be shown safely.");
      } else if (d.stage === 'tts') {
        turn.speaking = false;
        setAskStatus(`Couldn't read the answer aloud (${why(d.reason)}). It is on screen.`, 'warn');
      } else if (d.stage === 'input') {
        setAskStatus(`Questions must be under ${LIMITS.maxQuestionChars.toLocaleString('en-IN')} characters.`, 'warn');
      } else {
        el.caption.hidden = true;
        setAskStatus(`Mic: ${why(d.reason)}. You can type instead.`, 'warn');
      }
      refreshStop();
      break;
    default:
      break;
  }
}

// --- controls ---------------------------------------------------------------------------------------------

function applyCaller() {
  const p = currentPersona();
  el.custom.hidden = Boolean(p);
  el.personaNote.textContent = personaNote();
  controller.setCaller(currentCaller()); // stops any playback and drops a pending reply for the old caller
  controller.conversationId = newConversationId();
  turn.pending = false;
  turn.question = '';
  turn.request = null;
  lastAskedCase = [];
  el.question.placeholder = 'Ask about a claim or a policy';
  renderPrompts();
  renderEmpty();
  updateCase();
  refreshStop();
}

el.persona.addEventListener('change', () => {
  applyCaller();
  if (!currentPersona()) el.customId.focus();
});
function applyCustomCaller() {
  controller.setCaller(currentCaller());
  controller.conversationId = newConversationId();
  turn.pending = false;
  turn.request = null;
  lastAskedCase = [];
  renderEmpty(); // never leave one caller's answer under another caller's name
  updateCase();
  refreshStop();
}
el.customId.addEventListener('change', applyCustomCaller);
el.customRole.addEventListener('change', applyCustomCaller);
el.question.addEventListener('input', () => {
  updateCase();
  if (el.askStatus.dataset.tone === 'warn') setAskStatus('');
});

el.toggle.addEventListener('click', async () => {
  const c = controller.capabilities();
  if (c.input === 'voice' || c.output === 'speech') {
    controller.disableVoice();
    setAskStatus('Voice off.');
    return;
  }
  el.toggle.disabled = true;
  el.voiceState.textContent = 'Checking this device for on-device speech…';
  try {
    await controller.enableVoice();
  } finally {
    el.toggle.disabled = false;
  }
});

let holding = false;
function press(event) {
  if (el.talk.hidden || holding) return;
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
  if (!controller.interrupt('stop_pressed')) setAskStatus('Nothing to stop.');
  refreshStop();
}
el.stop.addEventListener('click', stopAll);

const typingTarget = (t) => t instanceof HTMLElement && (t.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(t.tagName));
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape') stopAll();
  else if (event.key === '/' && !event.metaKey && !event.ctrlKey && !event.altKey && !typingTarget(event.target)) {
    event.preventDefault();
    el.question.focus();
  }
});

el.form.addEventListener('submit', (event) => {
  event.preventDefault();
  if (!currentPersona() && !currentCaller().id) {
    setAskStatus('Enter a caller ID first.', 'warn');
    el.customId.focus();
    return;
  }
  const text = el.question.value;
  el.confirm.hidden = true;
  // Clear the box as the question goes, so a follow-up typed while waiting is never wiped by the reply.
  if (text.trim() && text.length <= LIMITS.maxQuestionChars) el.question.value = '';
  controller.submitTyped(text);
});

// --- start ------------------------------------------------------------------------------------------------

el.world.textContent = WORLD === 'synthetic' ? 'Synthetic data' : 'Local /ask';
el.world.dataset.world = WORLD;
populatePersonas();
applyCaller();
renderCapabilities(controller.capabilities());
