// Optional voice adapter for the LaneSure claims desk: the provider-agnostic core.
//
// Mic -> speech-to-text (interim captions are shown, never sent) -> one finalized utterance -> the same
// read-only POST /ask -> the reply is checked against the /ask contract -> answer, value and sources are
// shown on screen -> the answer text is read aloud verbatim, or not at all.
//
// This module never decides, rewrites or adds to an answer. Authorization, evidence, arithmetic and
// citations all stay in /ask. It has no DOM, network or audio code of its own: speech-to-text, text-to-speech
// and the /ask call are injected, so the same code runs in the browser and in offline Node tests.

export const CONTRACT_KEYS = Object.freeze(['answer', 'refused', 'sources', 'value']);

export const LIMITS = Object.freeze({
  maxQuestionChars: 2000, // same cap as /ask
  maxSourceChars: 300, // same cap as /ask's contract validator
  maxSpeechChars: 800, // longer answers stay on screen only
  minConfidence: 0.6, // below this, or unknown, the user checks the transcript before anything is sent
});

// ---------------------------------------------------------------------------------------------------------
// The /ask reply contract (hackathon/API.md), mirrored from the service's own validator. A reply that fails
// is shown as an error and never read aloud.

export function validateAskResponse(body) {
  const fail = (reason) => ({ ok: false, reason });
  if (!body || typeof body !== 'object' || Array.isArray(body)) return fail('not_an_object');
  if (Object.keys(body).sort().join(',') !== CONTRACT_KEYS.join(',')) return fail('unexpected_fields');
  const { answer, value, sources, refused } = body;
  if (typeof answer !== 'string' || !answer.trim()) return fail('answer');
  if (typeof refused !== 'boolean') return fail('refused');
  const valueOk = value === null || typeof value === 'string' || (typeof value === 'number' && Number.isFinite(value));
  if (!valueOk || (typeof value === 'string' && !value.trim())) return fail('value');
  if (!Array.isArray(sources)) return fail('sources');
  if (sources.some((s) => typeof s !== 'string' || !s.trim() || s.length > LIMITS.maxSourceChars)) return fail('sources');
  if (new Set(sources).size !== sources.length) return fail('duplicate_source');
  if (refused && (value !== null || sources.length > 0)) return fail('refusal_shape');
  return { ok: true };
}

// ---------------------------------------------------------------------------------------------------------
// Transcript clean-up. Only whitespace and the spacing inside spoken IDs change ("CL 26 999 9901" ->
// "CL-26-9999901"), so the planner sees the ID the caller said. The exact text sent is shown on screen.

export function normalizeTranscript(text) {
  if (typeof text !== 'string') return '';
  return text
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/\bCL[\s.-]*(\d{2})[\s.-]*((?:\d[\s.-]*){6}\d)(?!\d)/gi, (_, yy, n) => `CL-${yy}-${n.replace(/\D/g, '')}`)
    .replace(/\bCU[\s.-]*((?:\d[\s.-]*){4}\d)(?!\d)/gi, (_, n) => `CU-${n.replace(/\D/g, '')}`)
    .replace(/\bST[\s.-]*((?:\d[\s.-]*){2}\d)(?!\d)/gi, (_, n) => `ST-${n.replace(/\D/g, '')}`);
}

// What to do with one finalized speech-to-text result. Only a clear, confident utterance is sent on its own;
// anything uncertain goes into the text box for the user to check and send.
export function decideUtterance(result, { minConfidence = LIMITS.minConfidence } = {}) {
  const text = normalizeTranscript(result?.text);
  if (!text) return { action: 'ignore', reason: 'empty' };
  if (text.length > LIMITS.maxQuestionChars) return { action: 'confirm', text: text.slice(0, LIMITS.maxQuestionChars), reason: 'too_long' };
  const c = result?.confidence;
  if (typeof c !== 'number' || !Number.isFinite(c) || c <= 0) return { action: 'confirm', text, reason: 'confidence_unknown' };
  if (c < minConfidence) return { action: 'confirm', text, reason: 'low_confidence' };
  return { action: 'send', text };
}

// ---------------------------------------------------------------------------------------------------------
// Speech guard. The spoken text is the reply's `answer`, verbatim, or nothing. Answers that look like they
// hold a credential or unmasked contact details are shown on screen but not read aloud.

const SECRET_PATTERNS = [
  /\b(?:sk|pk|rk)[-_][A-Za-z0-9_-]{16,}/,
  /\bbearer\s+[A-Za-z0-9._~+/=-]{16,}/i,
  /\b(?:api[\s_-]?key|secret|password|passwd|token)\s*[:=]/i,
  /\b[A-Za-z0-9+/_-]{40,}\b/,
];
const EMAIL = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/;
const UNMASKED_PHONE = /(?:\+?\d[\s().-]*){10,}/;
// Record IDs (CL-26-9999901, LS-PC-26-990001, CU-99901) and ISO dates are not phone numbers.
const ID_OR_DATE = /\b[A-Z]{1,4}(?:-[A-Z]{1,4})*-\d[\d-]*\b|\b\d{4}-\d{2}-\d{2}\b/g;

export function speechDecision(response, { maxSpeechChars = LIMITS.maxSpeechChars } = {}) {
  const text = response?.answer;
  if (typeof text !== 'string' || !text.trim()) return { speak: false, reason: 'no_answer' };
  if (SECRET_PATTERNS.some((p) => p.test(text))) return { speak: false, reason: 'looks_like_a_credential' };
  if (EMAIL.test(text) || UNMASKED_PHONE.test(text.replace(ID_OR_DATE, ' '))) return { speak: false, reason: 'contact_details' };
  if (text.length > maxSpeechChars) return { speak: false, reason: 'too_long_to_read' };
  return { speak: true, text };
}

// ---------------------------------------------------------------------------------------------------------
// Providers
//
//   stt: { id, available(): Promise<{ok, reason?}>, start(handlers), stop(), abort() }
//        handlers: onInterim(text), onFinal({text, confidence}), onError(code), onEnd()
//   tts: { id, available(): Promise<{ok, reason?}>, speak(text, {onStart, onEnd, onError}), cancel() }
//   ask: (request, {signal}) => Promise<reply body>
//
// A provider that is missing, throws or reports !ok leaves that direction in text-only mode.

export function unavailableProvider(id, reason) {
  return {
    id,
    async available() {
      return { ok: false, reason };
    },
    start(handlers) {
      handlers?.onError?.(reason);
    },
    stop() {},
    abort() {},
    speak(_text, handlers) {
      handlers?.onError?.(reason);
    },
    cancel() {},
  };
}

async function probe(provider) {
  if (!provider) return { ok: false, reason: 'no_provider' };
  try {
    const r = await provider.available();
    return r && r.ok === true ? { ok: true, ...r } : { ok: false, reason: r?.reason || 'unavailable' };
  } catch {
    return { ok: false, reason: 'provider_check_failed' };
  }
}

// Speech-to-text errors after which the mic is switched off until voice is turned on again.
const FATAL_STT_ERRORS = new Set(['not-allowed', 'service-not-allowed', 'audio-capture', 'language-not-supported',
  'on_device_not_supported', 'on_device_unavailable']);

export function httpAsk(url, { fetchImpl = globalThis.fetch, timeoutMs = 65000 } = {}) {
  return async (request, { signal } = {}) => {
    const timeout = typeof AbortSignal.timeout === 'function' ? AbortSignal.timeout(timeoutMs) : null;
    const signals = [signal, timeout].filter(Boolean);
    const combined = signals.length > 1 && typeof AbortSignal.any === 'function' ? AbortSignal.any(signals) : signals[0];
    const res = await fetchImpl(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(request),
      signal: combined,
      cache: 'no-store',
      credentials: 'same-origin',
      redirect: 'error',
    });
    if (!res.ok) {
      const err = new Error(`ask failed with HTTP ${res.status}`);
      err.name = 'AskHttpError';
      err.status = res.status;
      throw err;
    }
    return res.json();
  };
}

// ---------------------------------------------------------------------------------------------------------
// The turn controller. Half-duplex by design: opening the mic, typing a question or pressing Stop first stops
// any playback and cancels the pending request. A reply for a cancelled or superseded turn is dropped: it is
// never shown as the current answer and never spoken.

export class VoiceController {
  constructor({ ask, stt = null, tts = null, caller, conversationId = null, onEvent = () => {}, minConfidence = LIMITS.minConfidence }) {
    if (typeof ask !== 'function') throw new TypeError('ask must be a function');
    this.ask = ask;
    this.stt = stt;
    this.tts = tts;
    this.caller = { id: String(caller?.id ?? ''), role: String(caller?.role ?? '') };
    this.conversationId = conversationId;
    this.onEvent = onEvent;
    this.minConfidence = minConfidence;
    this.input = 'typed'; // 'voice' only after enableVoice() finds an on-device recognizer
    this.output = 'text'; // 'speech' only after enableVoice() finds an on-device voice
    this.reasons = { input: 'voice_off', output: 'voice_off' };
    this.turn = 0; // id of the latest question
    this.cancelledUpTo = 0; // every turn id <= this was interrupted
    this.inflight = null; // { id, controller }
    this.speaking = null; // turn id being read aloud
    this.listenSeq = 0; // id of the latest mic session; results from older sessions are dropped
    this.listening = false;
  }

  emit(type, detail = {}) {
    try {
      this.onEvent(type, detail);
    } catch {
      // a UI error must never break the turn logic
    }
  }

  capabilities() {
    return { input: this.input, output: this.output, inputReason: this.reasons.input, outputReason: this.reasons.output };
  }

  setCaller(caller) {
    this.interrupt('caller_changed');
    this.caller = { id: String(caller?.id ?? ''), role: String(caller?.role ?? '') };
  }

  // Opt in. Call from a user gesture (a click), which the browser needs for the mic and for audio.
  async enableVoice() {
    const [s, t] = await Promise.all([probe(this.stt), probe(this.tts)]);
    this.input = s.ok ? 'voice' : 'typed';
    this.output = t.ok ? 'speech' : 'text';
    this.reasons = { input: s.ok ? null : s.reason, output: t.ok ? null : t.reason };
    this.emit('capabilities', this.capabilities());
    return this.capabilities();
  }

  disableVoice() {
    this.interrupt('voice_off');
    this.abortListening();
    this.input = 'typed';
    this.output = 'text';
    this.reasons = { input: 'voice_off', output: 'voice_off' };
    this.emit('capabilities', this.capabilities());
  }

  // Stop playback and cancel the pending request. Returns true if anything was stopped.
  interrupt(reason = 'interrupted') {
    let stopped = false;
    if (this.speaking !== null) {
      const turn = this.speaking;
      this.speaking = null;
      this.emit('playback_stopped', { turn, reason });
      stopped = true;
    }
    if (this.output === 'speech' || stopped) {
      try {
        this.tts?.cancel();
      } catch {
        // nothing more to stop
      }
    }
    if (this.inflight) {
      const { id, controller } = this.inflight;
      this.inflight = null;
      this.cancelledUpTo = Math.max(this.cancelledUpTo, id);
      controller.abort();
      this.emit('cancelled', { turn: id, reason });
      stopped = true;
    }
    return stopped;
  }

  // Push-to-talk: press.
  startListening() {
    this.interrupt('barge_in');
    if (this.input !== 'voice' || !this.stt) {
      this.emit('error', { stage: 'stt', reason: this.reasons.input || 'voice_input_unavailable' });
      return false;
    }
    if (this.listening) return true;
    const seq = ++this.listenSeq;
    this.listening = true;
    try {
      this.stt.start({
        onInterim: (text) => this._onInterim(seq, text),
        onFinal: (result) => this._onFinal(seq, result),
        onError: (code) => this._onSttError(seq, code),
        onEnd: () => this._onSttEnd(seq),
      });
    } catch (err) {
      this._onSttError(seq, err?.name || 'start_failed');
      return false;
    }
    this.emit('listening', {});
    return true;
  }

  // Push-to-talk: release. The recognizer then delivers its final result and ends.
  stopListening() {
    if (this.listening) {
      try {
        this.stt.stop();
      } catch {
        this.abortListening();
      }
    }
  }

  abortListening() {
    if (!this.listening) return;
    this.listenSeq += 1; // drop anything the old session still delivers
    this.listening = false;
    try {
      this.stt?.abort();
    } catch {
      // already stopped
    }
    this.emit('listening_stopped', { reason: 'aborted' });
  }

  _onInterim(seq, text) {
    if (seq !== this.listenSeq) return;
    if (this.speaking !== null || this.inflight) this.interrupt('barge_in');
    this.emit('caption', { text: String(text ?? ''), final: false });
  }

  _onFinal(seq, result) {
    if (seq !== this.listenSeq) return undefined;
    this.emit('caption', { text: String(result?.text ?? ''), final: true });
    const d = decideUtterance(result, { minConfidence: this.minConfidence });
    if (d.action === 'send') return this.submit(d.text, 'voice');
    if (d.action === 'confirm') this.emit('confirm', { text: d.text, reason: d.reason });
    else this.emit('ignored', { reason: d.reason });
    return undefined;
  }

  _onSttError(seq, code) {
    if (seq !== this.listenSeq) return;
    this.listening = false;
    const reason = String(code || 'stt_error');
    if (FATAL_STT_ERRORS.has(reason)) {
      this.input = 'typed';
      this.reasons.input = reason;
      this.emit('capabilities', this.capabilities());
    }
    this.emit('error', { stage: 'stt', reason });
  }

  _onSttEnd(seq) {
    if (seq !== this.listenSeq) return;
    this.listening = false;
    this.emit('listening_stopped', { reason: 'ended' });
  }

  // A typed question takes exactly the same path as a spoken one.
  submitTyped(text) {
    const question = normalizeTranscript(text);
    if (!question) {
      this.emit('ignored', { reason: 'empty' });
      return Promise.resolve({ status: 'ignored' });
    }
    if (question.length > LIMITS.maxQuestionChars) {
      this.emit('error', { stage: 'input', reason: 'too_long' });
      return Promise.resolve({ status: 'ignored' });
    }
    return this.submit(question, 'typed');
  }

  _isStale(id) {
    return id !== this.turn || id <= this.cancelledUpTo;
  }

  async submit(question, via) {
    this.interrupt('new_question');
    const id = ++this.turn;
    const controller = new AbortController();
    this.inflight = { id, controller };
    const request = { question, user: { ...this.caller }, conversation_id: this.conversationId };
    this.emit('pending', { turn: id, question, via });

    let body;
    try {
      body = await this.ask(request, { signal: controller.signal });
    } catch (err) {
      if (this._isStale(id)) {
        this.emit('stale', { turn: id });
        return { turn: id, status: 'stale' };
      }
      this.inflight = null;
      this.emit('error', { turn: id, stage: 'ask', reason: err?.name === 'TimeoutError' ? 'timeout' : 'unreachable' });
      return { turn: id, status: 'error' };
    }
    if (this._isStale(id)) {
      this.emit('stale', { turn: id });
      return { turn: id, status: 'stale' };
    }
    this.inflight = null;

    const check = validateAskResponse(body);
    if (!check.ok) {
      this.emit('error', { turn: id, stage: 'contract', reason: check.reason });
      return { turn: id, status: 'invalid' };
    }
    const response = Object.freeze({ answer: body.answer, value: body.value, sources: Object.freeze([...body.sources]), refused: body.refused });
    const speech = this.output === 'speech' ? speechDecision(response) : { speak: false, reason: 'text_only' };
    this.emit('answer', { turn: id, question, via, response, speech });
    if (speech.speak) this._speak(id, speech.text);
    return { turn: id, status: response.refused ? 'refused' : 'answered', response, speech };
  }

  _speak(id, text) {
    this.speaking = id;
    try {
      this.tts.speak(text, {
        onStart: () => {
          if (this.speaking === id) this.emit('speaking', { turn: id });
        },
        onEnd: () => {
          if (this.speaking !== id) return;
          this.speaking = null;
          this.emit('spoken', { turn: id });
        },
        onError: (code) => {
          if (this.speaking !== id) return; // cancelled on purpose
          this.speaking = null;
          this.emit('error', { turn: id, stage: 'tts', reason: String(code || 'tts_error') });
        },
      });
    } catch {
      this.speaking = null;
      this.emit('error', { turn: id, stage: 'tts', reason: 'speak_failed' });
    }
  }
}
