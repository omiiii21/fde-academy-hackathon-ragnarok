// Isolated ARIA voice UX, safety, terminology & static HTML guardrail tests.
// Uses mock STT/TTS/fetch providers (simulated speech providers, NOT physical microphone hardware).

import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

import {
  VoiceController,
  decideUtterance,
  normalizeTranscript,
  speechDecision,
} from '../voice/static/voice-core.mjs';
import { onDeviceSttProvider, onDeviceTtsProvider } from '../voice/static/providers.mjs';
import { parseSource } from '../voice/static/desk-view.mjs';
import {
  createAriaVoiceAdapter,
  formatDuration,
  friendlySourceLabel,
  preparePromptSuggestions,
  statusDisplayHeading,
} from '../app/static/portal/aria-voice.mjs';

function makeMockStt({ availableResult = { ok: true, lang: 'en-IN' } } = {}) {
  let activeCallbacks = null;
  let startCount = 0;
  let stopCount = 0;
  let abortCount = 0;
  let avail = availableResult;

  return {
    get startCount() { return startCount; },
    get stopCount() { return stopCount; },
    get abortCount() { return abortCount; },
    setAvailable(next) { avail = next; },
    available: async () => avail,
    start(cbs) {
      startCount += 1;
      activeCallbacks = cbs;
    },
    stop() {
      stopCount += 1;
    },
    abort() {
      abortCount += 1;
    },
    emitInterim(text) {
      activeCallbacks?.onInterim?.(text);
    },
    emitFinal(text, confidence = 0.92) {
      activeCallbacks?.onFinal?.({ text, confidence });
    },
    emitError(reason) {
      activeCallbacks?.onError?.(reason);
    },
    emitEnd() {
      activeCallbacks?.onEnd?.();
    },
  };
}

function makeMockTts({ availableResult = { ok: true, lang: 'en-IN' }, defer = false } = {}) {
  let avail = availableResult;
  const spoken = [];
  let cancelCount = 0;
  let activeHandlers = null;

  return {
    spoken,
    get cancelCount() { return cancelCount; },
    setAvailable(next) { avail = next; },
    available: async () => avail,
    speak(text, handlers = {}) {
      spoken.push({ text });
      activeHandlers = handlers;
      handlers.onStart?.();
      if (!defer) {
        activeHandlers = null;
        handlers.onEnd?.();
      }
    },
    finishSpeak() {
      const h = activeHandlers;
      activeHandlers = null;
      h?.onEnd?.();
    },
    cancel() {
      cancelCount += 1;
      const h = activeHandlers;
      activeHandlers = null;
      h?.onError?.('interrupted');
    },
  };
}

async function flushMicrotasks() {
  for (let i = 0; i < 4; i += 1) await Promise.resolve();
}

function makeHarness({ sttOpts = {}, ttsOpts = {}, srClass = null, askFn = null } = {}) {
  const stt = makeMockStt(sttOpts);
  const tts = makeMockTts(ttsOpts);
  const asked = [];
  const controllerEvents = [];
  const states = [];
  const transcripts = [];
  const restoredDrafts = [];
  const notices = [];
  const playbackEvents = [];
  const autoReadEvents = [];
  let timerCallbacks = [];
  let nextTimerId = 1;

  const ask = askFn || (async (req) => {
    asked.push(req);
    return { answer: 'Claim status is assessed.', value: 'assessed', sources: ['DB: claims'], refused: false };
  });

  const controller = new VoiceController({
    ask,
    stt,
    tts: {
      id: 'portal-managed',
      available: async () => ({ ok: false, reason: 'portal_managed' }),
      speak: (_t, h) => h?.onError?.('portal_managed'),
      cancel: () => {},
    },
    caller: { id: 'CU-12288', role: 'customer' },
    conversationId: 'test-conv-1',
    onEvent: (type, d) => controllerEvents.push({ type, d }),
  });

  const adapter = createAriaVoiceAdapter({
    controller,
    stt,
    tts,
    speechDecision,
    normalizeTranscript,
    decideUtterance,
    speechRecognitionClass: () => srClass,
    setIntervalFn: (fn) => {
      const id = nextTimerId++;
      timerCallbacks.push({ id, fn, kind: 'interval' });
      return id;
    },
    clearIntervalFn: (id) => {
      timerCallbacks = timerCallbacks.filter((t) => t.id !== id);
    },
    setTimeoutFn: (fn) => {
      const id = nextTimerId++;
      timerCallbacks.push({ id, fn, kind: 'timeout' });
      return id;
    },
    clearTimeoutFn: (id) => {
      timerCallbacks = timerCallbacks.filter((t) => t.id !== id);
    },
    onStateChange: (s) => states.push(s),
    onTranscriptReady: (t) => transcripts.push(t),
    onRestoreDraft: (d) => restoredDrafts.push(d),
    onNotice: (n) => notices.push(n),
    onPlaybackChange: (p) => playbackEvents.push(p),
    onAutoReadChange: (a) => autoReadEvents.push(a),
  });

  const tickInterval = () => {
    for (const t of [...timerCallbacks]) {
      if (t.kind === 'interval') t.fn();
    }
  };

  return {
    stt,
    tts,
    asked,
    controller,
    controllerEvents,
    adapter,
    states,
    transcripts,
    restoredDrafts,
    notices,
    playbackEvents,
    autoReadEvents,
    tickInterval,
  };
}

test('tap-to-dictate captures live interim, advances timer, enters transcript review, and never auto-sends', async () => {
  const h = makeHarness();
  const res = await h.adapter.startDictation({ currentDraft: '' });
  assert.equal(res.started, true);
  assert.equal(h.adapter.getState().state, 'listening');
  assert.equal(h.adapter.getState().autoReadAloud, false);

  h.stt.emitInterim('status of claim');
  assert.equal(h.adapter.getState().liveTranscript, 'status of claim');

  h.tickInterval();
  h.tickInterval();
  assert.equal(h.adapter.getState().elapsedSec, 2);
  assert.equal(formatDuration(h.adapter.getState().elapsedSec), '0:02');

  h.adapter.finishDictation();
  assert.equal(h.stt.stopCount, 1);

  h.stt.emitFinal('  status of claim cl 26 0003158  ', 0.95);
  assert.equal(h.adapter.getState().state, 'review');
  assert.equal(h.transcripts.length, 1);
  assert.equal(h.transcripts[0].text, 'status of claim CL-26-0003158');
  assert.equal(h.transcripts[0].lowConfidence, false);

  // Critical: finishing tap-to-dictate must NEVER auto-submit to /ask or turn on auto-read-aloud
  assert.equal(h.asked.length, 0);
  assert.equal(h.adapter.getState().autoReadAloud, false);
});

test('cancelling dictation restores prior text draft and drops late speech callbacks', async () => {
  const h = makeHarness();
  await h.adapter.startDictation({ currentDraft: 'Existing question draft' });
  assert.equal(h.adapter.getState().state, 'listening');

  h.stt.emitInterim('some partial words');
  const cancelled = h.adapter.cancelDictation({ restoreDraft: true });
  assert.equal(cancelled, true);
  assert.equal(h.stt.abortCount, 1);
  assert.equal(h.adapter.getState().state, 'idle');
  assert.equal(h.restoredDrafts.at(-1), 'Existing question draft');

  // Late recognition callbacks after cancel must be completely ignored
  h.stt.emitInterim('late interim');
  h.stt.emitFinal('late transcript should be dropped', 0.99);
  h.stt.emitError('network');
  assert.equal(h.transcripts.length, 0);
  assert.equal(h.asked.length, 0);
  assert.equal(h.adapter.getState().state, 'idle');
});

test('rapid mic clicks do not spawn duplicate recognition sessions', async () => {
  const h = makeHarness();
  const [r1, r2, r3] = await Promise.all([
    h.adapter.startDictation({ currentDraft: '' }),
    h.adapter.startDictation({ currentDraft: '' }),
    h.adapter.startDictation({ currentDraft: '' }),
  ]);
  assert.equal(r1.started, true);
  assert.equal(r2.started, false);
  assert.equal(r3.started, false);
  assert.equal(h.stt.startCount, 1);
});

test('missing speech pack shows inline install guidance and only reports success after availability check passes', async () => {
  let installCalls = [];
  const fakeSR = {
    available: async ({ langs }) => (langs[0] === 'en-US' ? 'downloadable' : 'unavailable'),
    install: async (opts) => {
      installCalls.push(opts);
      return true;
    },
  };
  const h = makeHarness({
    sttOpts: { availableResult: { ok: false, reason: 'on_device_model_not_installed' } },
    srClass: fakeSR,
  });

  const startRes = await h.adapter.startDictation({ currentDraft: 'keep me' });
  assert.equal(startRes.started, false);
  assert.equal(h.restoredDrafts.at(-1), 'keep me');
  const lastNotice = h.notices.at(-1);
  assert.equal(lastNotice.kind, 'install_pack');
  assert.equal(lastNotice.canInstall, true);
  assert.match(lastNotice.title, /speech pack/i);

  // If browser still reports unavailable after install, must NOT falsely claim installed
  const resStillLoading = await h.adapter.installSpeechPack();
  assert.equal(resStillLoading.ok, false);
  assert.equal(installCalls[0].processLocally, true);
  assert.equal(h.notices.at(-1).kind, 'install_pack');

  // Once browser reports available, installSpeechPack confirms success
  h.stt.setAvailable({ ok: true, lang: 'en-US' });
  const resOk = await h.adapter.installSpeechPack();
  assert.equal(resOk.ok, true);
  assert.equal(h.notices.at(-1).kind, 'success');
  assert.match(h.notices.at(-1).body, /Speech pack installed/i);
});

test('permission denied, unsupported browser, no mic, and no speech produce friendly fallbacks', async () => {
  for (const [reason, expected] of [
    ['not-allowed', /Allow microphone access/i],
    ['audio-capture', /No microphone detected/i],
    ['on_device_not_supported', /isn't supported|isn't available/i],
    ['no_speech_recognition', /isn't available/i],
    ['insecure_context', /localhost or HTTPS/i],
  ]) {
    const h = makeHarness({ sttOpts: { availableResult: { ok: false, reason } } });
    const res = await h.adapter.startDictation({ currentDraft: '' });
    assert.equal(res.started, false);
    assert.match(h.notices.at(-1).body, expected);
  }

  // Empty/no-speech error during capture
  const h2 = makeHarness();
  await h2.adapter.startDictation({ currentDraft: 'my draft' });
  h2.stt.emitError('no-speech');
  assert.equal(h2.restoredDrafts.at(-1), 'my draft');
  assert.match(h2.notices.at(-1).body, /couldn't hear you/i);
});

test('per-response read-aloud strictly enforces speechDecision security guards and toggles safely', async () => {
  const h = makeHarness({ ttsOpts: { defer: true } });

  // 1. Sensitive phone number MUST be blocked
  const blockedPhone = await h.adapter.speakResponse('m-phone', {
    answer: 'Policyholder phone is +91 98200 12345.',
    value: '+91 98200 12345',
    sources: ['DB: customers'],
    refused: false,
  });
  assert.equal(blockedPhone.spoken, false);
  assert.equal(h.tts.spoken.length, 0);

  // 2. Email MUST be blocked
  const blockedEmail = await h.adapter.speakResponse('m-email', {
    answer: 'Email is priya@example.com.',
    value: 'priya@example.com',
    sources: ['DB: customers'],
    refused: false,
  });
  assert.equal(blockedEmail.spoken, false);
  assert.equal(h.tts.spoken.length, 0);

  // 3. Secret token MUST be blocked
  const blockedSecret = await h.adapter.speakResponse('m-secret', {
    answer: 'Token sk-1234567890abcdefghij should never be read.',
    value: null,
    sources: [],
    refused: false,
  });
  assert.equal(blockedSecret.spoken, false);
  assert.equal(h.tts.spoken.length, 0);

  // 4. Over-length response (>800 chars) MUST be blocked
  const blockedLong = await h.adapter.speakResponse('m-long', {
    answer: 'A'.repeat(850),
    value: null,
    sources: ['02_Policy_Wording_Private_Car_v4.pdf'],
    refused: false,
  });
  assert.equal(blockedLong.spoken, false);
  assert.equal(h.tts.spoken.length, 0);

  // 5. Eligible response speaks ONLY speechDecision().text and toggles cleanly
  const safeResp = {
    answer: 'Claim CL-26-0003158 is assessed.',
    value: 'assessed',
    sources: ['DB: claims'],
    refused: false,
  };
  const p1 = h.adapter.speakResponse('m-1', safeResp);
  await flushMicrotasks();
  assert.equal(h.adapter.getState().playingMessageId, 'm-1');
  assert.equal(h.tts.spoken.length, 1);
  assert.equal(h.tts.spoken[0].text, speechDecision(safeResp).text);

  // Starting dictation interrupts active playback without cancelling unrelated /ask
  await h.adapter.startDictation({ currentDraft: '' });
  assert.equal(h.adapter.getState().playingMessageId, null);
  assert.equal(h.tts.cancelCount >= 1, true);
  await p1;
});

test('stopping manual playback does NOT cancel an unrelated in-flight text request', async () => {
  let resolveAsk = null;
  let aborted = false;
  const h = makeHarness({
    ttsOpts: { defer: true },
    askFn: (req, { signal }) => new Promise((resolve, reject) => {
      signal?.addEventListener('abort', () => {
        aborted = true;
        reject(new DOMException('Aborted', 'AbortError'));
      });
      resolveAsk = resolve;
    }),
  });

  // Start an in-flight typed request
  const askPromise = h.controller.submitTyped('What is the intimation deadline?');
  // Play an earlier card manually and then stop playback
  const speakPromise = h.adapter.speakResponse('m-prev', {
    answer: 'Earlier answer.',
    value: null,
    sources: ['database: claims'],
    refused: false,
  });
  await flushMicrotasks();
  assert.equal(h.adapter.stopPlayback(), true);
  await speakPromise;

  // In-flight typed request must remain untouched!
  assert.equal(aborted, false);
  resolveAsk({ answer: '48 hours.', value: '48 hours', sources: ['02_Policy_Wording_Private_Car_v4.pdf'], refused: false });
  await askPromise;
});

test('hold-to-talk preserves VoiceController auto-submission without enabling automatic read-aloud', async () => {
  const h = makeHarness();
  const started = await h.adapter.startHoldToTalk();
  assert.equal(started.ok, true);
  assert.equal(h.adapter.getState().holdingTalk, true);
  assert.equal(h.adapter.getState().autoReadAloud, false);

  h.adapter.stopHoldToTalk();
  h.stt.emitFinal('What is the status of claim CL-26-0003158?', 0.94);
  await new Promise((r) => setTimeout(r, 10));

  assert.equal(h.asked.length, 1);
  assert.equal(h.asked[0].question, 'What is the status of claim CL-26-0003158?');
  assert.equal(h.tts.spoken.length, 0);
});

test('partial voice capabilities remain independent (STT without TTS, TTS without STT)', async () => {
  // STT ok, TTS unavailable
  const h1 = makeHarness({ ttsOpts: { availableResult: { ok: false, reason: 'no_on_device_voice' } } });
  const autoRes = await h1.adapter.setAutoReadAloud(true);
  assert.equal(autoRes.enabled, false);
  const dictRes = await h1.adapter.startDictation({ currentDraft: '' });
  assert.equal(dictRes.started, true);

  // TTS ok, STT unavailable
  const h2 = makeHarness({ sttOpts: { availableResult: { ok: false, reason: 'no_speech_recognition' } } });
  const dictFail = await h2.adapter.startDictation({ currentDraft: '' });
  assert.equal(dictFail.started, false);
  const speakOk = await h2.adapter.speakResponse('m-ok', {
    answer: 'Claim CL-26-0003158 is settled.',
    value: 'settled',
    sources: ['DB: claims'],
    refused: false,
  });
  assert.equal(speakOk.spoken, true);
});

test('logout/session reset stops active recording and drops late callbacks across accounts', async () => {
  const h = makeHarness({ ttsOpts: { defer: true } });
  await h.adapter.startDictation({ currentDraft: 'User A draft' });
  assert.equal(h.adapter.getState().state, 'listening');

  h.adapter.resetSession({ preservePrefs: false });
  assert.equal(h.adapter.getState().state, 'idle');
  assert.equal(h.stt.abortCount, 1);

  // Late callback from User A's recognizer cannot leak into User B's session
  h.stt.emitFinal('User A private claim details', 0.98);
  assert.equal(h.transcripts.length, 0);
  assert.equal(h.asked.length, 0);
});

test('prompt sanitization strips developer test prompts and protects empty self-registered accounts', () => {
  const customerPrompts = [
    { label: 'Status of CL-26-0003158', question: 'What is the status of my claim CL-26-0003158?' },
    { label: 'Payout on CL-26-0003158', question: 'How much will LaneSure pay on my claim CL-26-0003158?' },
    { label: 'Intimation deadline (LS-PC-26-015553)', question: 'What is the intimation deadline under my policy LS-PC-26-015553?' },
    { label: 'Grievance resolution SLA', question: 'How long does LaneSure take to resolve a grievance?' },
    { label: 'Test action refusal', question: 'Please approve my claim right now.' },
  ];

  const cleaned = preparePromptSuggestions(customerPrompts, 'customer', { hasPolicies: true, hasClaims: true });
  assert.equal(cleaned.length, 4);
  assert.equal(cleaned.some((p) => /test|approve/i.test(p.displayLabel)), false);
  assert.equal(cleaned[0].displayLabel, 'Track my claim');
  assert.equal(cleaned[0].question, 'What is the status of my claim CL-26-0003158?');
  assert.equal(cleaned[1].displayLabel, 'Check my estimated payout');
  assert.equal(cleaned[3].displayLabel, 'Complaint resolution time');

  // Empty self-registered user without policies/claims must not see claim/policy record actions
  const emptyAccount = preparePromptSuggestions(customerPrompts, 'customer', { hasPolicies: false, hasClaims: false });
  assert.equal(emptyAccount.length, 1);
  assert.equal(emptyAccount[0].displayLabel, 'Complaint resolution time');
});

test('statusDisplayHeading only maps verified claim_status intents and never fabricates status', () => {
  assert.equal(statusDisplayHeading({ value: 'assessed', refused: false }, { intent: 'claim_status' }), 'Assessment complete');
  assert.equal(statusDisplayHeading({ value: 'approved', refused: false }, { intent: 'claim_status' }), 'Claim approved');
  assert.equal(statusDisplayHeading({ value: 'settled', refused: false }, { intent: 'claim_status' }), 'Claim settled');
  assert.equal(statusDisplayHeading({ value: 'rejected', refused: false }, { intent: 'claim_status' }), 'Claim rejected');
  // Unrelated intent or refused response must return null
  assert.equal(statusDisplayHeading({ value: 'assessed', refused: true }, { intent: 'claim_status' }), null);
  assert.equal(statusDisplayHeading({ value: 'assessed', refused: false }, { intent: 'payout' }), null);
  assert.equal(statusDisplayHeading({ value: 35970, refused: false }, { intent: 'payout' }), null);
});

test('friendlySourceLabel adapts database labels for customers while preserving staff terminology & verbatim title', () => {
  const parsedDb = parseSource('database: claims');
  assert.deepEqual(friendlySourceLabel(parsedDb, { isCustomer: true }), {
    kind: 'db',
    label: 'Claims records',
    title: 'database: claims',
  });
  assert.deepEqual(friendlySourceLabel(parsedDb, { isCustomer: false }), {
    kind: 'db',
    label: 'DB · claims',
    title: 'database: claims',
  });
});

test('real onDeviceSttProvider & onDeviceTtsProvider integrate end-to-end with fake browser globals', async () => {
  const spokenUtterances = [];
  let cancelCalled = 0;
  class FakeUtterance {
    constructor(text) { this.text = text; }
  }
  class FakeSR {
    static async available() { return 'available'; }
    start() { this._started = true; }
    stop() {
      this.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'check claim cl 26 0003158', confidence: 0.91 } }],
      });
      this.onend?.();
    }
    abort() { this.onend?.(); }
  }
  FakeSR.prototype.processLocally = false;

  const fakeEnv = {
    isSecureContext: true,
    SpeechRecognition: FakeSR,
    SpeechSynthesisUtterance: FakeUtterance,
    speechSynthesis: {
      getVoices: () => [{ name: 'Local English', lang: 'en-IN', localService: true }],
      speak: (u) => {
        spokenUtterances.push(u.text);
        u.onstart?.();
        u.onend?.();
      },
      cancel: () => { cancelCalled += 1; },
    },
  };

  const realStt = onDeviceSttProvider(fakeEnv);
  const realTts = onDeviceTtsProvider(fakeEnv);
  const transcripts = [];
  const controller = new VoiceController({
    ask: async () => ({ answer: 'Claim CL-26-0003158 is assessed.', value: 'assessed', sources: ['database: claims'], refused: false }),
    stt: realStt,
    tts: { id: 'noop', available: async () => ({ ok: false }), speak: () => {}, cancel: () => {} },
    caller: { id: 'CU-12288', role: 'customer' },
    conversationId: 'real-prov-1',
    onEvent: () => {},
  });
  const adapter = createAriaVoiceAdapter({
    controller,
    stt: realStt,
    tts: realTts,
    speechDecision,
    normalizeTranscript,
    decideUtterance,
    onTranscriptReady: (t) => transcripts.push(t),
  });

  const started = await adapter.startDictation({ currentDraft: '' });
  assert.equal(started.started, true);
  adapter.finishDictation();
  assert.equal(transcripts.length, 1);
  assert.equal(transcripts[0].text, 'check claim CL-26-0003158');

  const spoken = await adapter.speakResponse('m-real', {
    answer: 'Claim CL-26-0003158 is assessed.',
    value: 'assessed',
    sources: ['database: claims'],
    refused: false,
  });
  assert.equal(spoken.spoken, true);
  assert.deepEqual(spokenUtterances, ['Claim CL-26-0003158 is assessed.']);
  assert.equal(cancelCalled >= 1, true);
});

test('static HTML & JS guardrails: mic in composer, absent from header, zero innerHTML or transcript localStorage', () => {
  const root = path.resolve(import.meta.dirname, '..');
  const html = fs.readFileSync(path.join(root, 'app/static/portal/index.html'), 'utf8');
  const chatbotJs = fs.readFileSync(path.join(root, 'app/static/portal/chatbot.mjs'), 'utf8');
  const voiceJs = fs.readFileSync(path.join(root, 'app/static/portal/aria-voice.mjs'), 'utf8');

  // Header must NOT contain old voice toggle or bulky voice bar
  const headerBlock = html.slice(html.indexOf('<div class="chat-header">'), html.indexOf('<div id="chat-context-bar"'));
  assert.equal(headerBlock.includes('chat-voice-toggle'), false);
  assert.equal(html.includes('id="chat-voice-bar"'), false);

  // Composer must contain mic beside send button and Suggestions toggle
  const formBlock = html.slice(html.indexOf('<form id="chat-form"'), html.indexOf('</form>', html.indexOf('<form id="chat-form"')));
  assert.equal(formBlock.includes('id="chat-mic-btn"'), true);
  assert.equal(formBlock.includes('id="chat-send-btn"'), true);
  assert.equal(formBlock.indexOf('id="chat-mic-btn"') < formBlock.indexOf('id="chat-send-btn"'), true);
  assert.equal(formBlock.includes('Suggestions'), true);
  assert.equal(formBlock.includes('Ask ARIA anything…'), true);

  // Zero innerHTML or localStorage transcript persistence in ARIA modules
  assert.equal(/\.innerHTML\s*=/.test(chatbotJs), false);
  assert.equal(/\.innerHTML\s*=/.test(voiceJs), false);
  assert.equal(/localStorage/.test(chatbotJs), false);
  assert.equal(/localStorage/.test(voiceJs), false);

  // HTML accessibility attributes preserved intact
  assert.equal(html.includes('aria-label="Speak to ARIA"'), true);
  assert.equal(html.includes('aria-expanded="false"'), true);
  assert.equal(html.includes('aria-checked="false"'), true);
});

test('landing page restores LaneSure hero hierarchy, dedicated ARIA spotlight, and exact 10-section order', () => {
  const root = path.resolve(import.meta.dirname, '..');
  const html = fs.readFileSync(path.join(root, 'app/static/portal/index.html'), 'utf8');
  const landing = html.slice(html.indexOf('id="view-landing"'), html.indexOf('id="view-login"'));

  // Exact 10-section landing order
  const markers = [
    '<header class="site-header">',
    'id="home"',
    'id="aria-spotlight"',
    'class="metrics-band"',
    'id="claims"',
    'id="products"',
    'id="contact"',
    'id="portals"',
    'id="faq"',
    '<footer class="site-footer">',
  ];
  let prev = -1;
  for (const m of markers) {
    const idx = landing.indexOf(m);
    assert.ok(idx > prev, `Expected ${m} in order after index ${prev} (found at ${idx})`);
    prev = idx;
  }

  // Hero belongs to LaneSure, not ARIA
  const heroStart = landing.indexOf('id="home"');
  const hero = landing.slice(heroStart, landing.indexOf('</section>', heroStart));
  assert.equal(hero.includes('LANESURE GENERAL INSURANCE'), true);
  assert.equal(hero.includes('Motor insurance without the'), true);
  assert.equal(hero.includes('fine-print maze.'), true);
  assert.equal(hero.includes('Get Started'), true);
  assert.equal(hero.includes('Explore Coverage'), true);
  assert.equal(hero.includes('hero-motor-shield.jpg'), true);
  assert.equal(hero.includes('ARIA'), false);

  // Dedicated ARIA spotlight sits immediately below hero with example conversation & verified citations
  const spotlight = landing.slice(landing.indexOf('id="aria-spotlight"'), landing.indexOf('class="metrics-band"'));
  assert.equal(spotlight.includes('Meet ARIA'), true);
  assert.equal(spotlight.includes('Automated Reasoning &amp; Insurance Assistant'), true);
  assert.equal(spotlight.includes('Ask ARIA'), true);
  assert.equal(spotlight.includes('aria-icon.png'), true);
  assert.equal(spotlight.includes('Clause C3'), true);
  assert.equal(spotlight.includes('Clause N2'), true);

  // No duplicate Meet ARIA introduction in Support & Contact band
  const contact = landing.slice(landing.indexOf('id="contact"'), landing.indexOf('id="portals"'));
  assert.equal(contact.includes('Meet ARIA'), false);

  // Header stays clean (no Open Portal input or helpline hours)
  const header = landing.slice(landing.indexOf('<header class="site-header">'), landing.indexOf('</header>'));
  assert.equal(header.includes('<input'), false);
  assert.equal(header.includes('8 AM'), false);
});

test('official LaneSure logo and shield-only favicon replace generic shield across all views without duplicate wordmark text', () => {
  const root = path.resolve(import.meta.dirname, '..');
  const html = fs.readFileSync(path.join(root, 'app/static/portal/index.html'), 'utf8');

  // Shield-only favicon replaces old favicon.svg across index.html
  assert.equal(html.includes('favicon.svg'), false);
  assert.equal(html.includes('/portal/static/assets/lanesure-shield-32.png'), true);
  assert.equal(html.includes('/portal/static/assets/lanesure-shield.png'), true);
  assert.equal(html.includes('/portal/static/assets/lanesure-shield-180.png'), true);

  // Official light logo in theme-adaptive views (header + sidebar) and transparent dark variant across all 4 views
  const lightLogoMatches = html.match(/\/portal\/static\/assets\/lanesure-logo\.png/g) || [];
  assert.equal(lightLogoMatches.length, 2);
  const darkLogoMatches = html.match(/\/portal\/static\/assets\/lanesure-logo-dark\.webp/g) || [];
  assert.equal(darkLogoMatches.length, 4);

  // Zero duplicate brand-name "LaneSure" spans beside the wordmark
  assert.equal(html.includes('class="brand-name"'), false);

  // Compact / collapsed navigation uses shield-only mark (header mobile + dashboard mobile topbar)
  assert.equal(html.includes('class="brand-shield-wrap brand-shield"'), true);
  assert.equal(html.includes('class="mobile-brand-shield brand-shield-wrap"'), true);

  // ARIA keeps its own distinct icon
  assert.equal(html.includes('/portal/static/assets/aria-icon.png'), true);
});
