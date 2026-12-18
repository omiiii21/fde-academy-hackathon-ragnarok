// Offline test doubles for the voice core: no audio, no browser, no network.

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function availability(spec) {
  return spec === true ? { ok: true } : { ok: false, reason: typeof spec === 'string' ? spec : 'unavailable' };
}

// A speech-to-text engine driven by the test: interim() shows a caption, queueFinal() sets what release
// delivers, stop() delivers it then ends (as a real recognizer does), fail() reports an error then ends.
export class ScriptedStt {
  constructor(spec = true) {
    this.id = 'scripted-stt';
    this.spec = spec;
    this.handlers = null;
    this.pendingFinal = null;
    this.starts = 0;
    this.stops = 0;
    this.aborts = 0;
  }

  async available() {
    return availability(this.spec);
  }

  start(handlers) {
    this.starts += 1;
    this.handlers = handlers;
  }

  interim(text) {
    this.handlers?.onInterim(text);
  }

  queueFinal(result) {
    this.pendingFinal = result;
  }

  stop() {
    this.stops += 1;
    const h = this.handlers;
    const final = this.pendingFinal;
    this.handlers = null;
    this.pendingFinal = null;
    if (!h) return;
    if (final) h.onFinal(final);
    h.onEnd();
  }

  fail(code) {
    const h = this.handlers;
    this.handlers = null;
    h?.onError(code);
    h?.onEnd();
  }

  abort() {
    this.aborts += 1;
    this.handlers = null;
  }
}

// A voice that records what it was asked to say. It keeps "speaking" until finish() or cancel(), and
// cancel() reports an 'interrupted' error the way speechSynthesis.cancel() does.
export class RecordingTts {
  constructor(spec = true) {
    this.id = 'recording-tts';
    this.spec = spec;
    this.spoken = [];
    this.cancels = 0;
    this.current = null;
  }

  async available() {
    return availability(this.spec);
  }

  speak(text, handlers = {}) {
    this.spoken.push(text);
    this.current = handlers;
    handlers.onStart?.();
  }

  finish() {
    const h = this.current;
    this.current = null;
    h?.onEnd?.();
  }

  cancel() {
    this.cancels += 1;
    const h = this.current;
    this.current = null;
    h?.onError?.('interrupted');
  }
}

// A canned /ask. By default it ignores the abort signal, so a cancelled question's reply still arrives
// late: the worst case for stale-reply handling. honourAbort: true behaves like fetch() instead.
export function cannedAsk(replies, { honourAbort = false } = {}) {
  const byQuestion = new Map(replies.map((r) => [r.question, r]));
  const calls = [];
  const ask = async (request, { signal } = {}) => {
    calls.push(JSON.parse(JSON.stringify(request)));
    const r = byQuestion.get(request.question);
    if (!r) throw new Error('no canned reply for this question');
    if (r.delay_ms) await sleep(r.delay_ms);
    if (honourAbort && signal?.aborted) {
      const err = new Error('aborted');
      err.name = 'AbortError';
      throw err;
    }
    if (r.http_error) {
      const err = new Error(`HTTP ${r.http_error}`);
      err.name = 'AskHttpError';
      err.status = r.http_error;
      throw err;
    }
    return JSON.parse(JSON.stringify(r.body));
  };
  ask.calls = calls;
  return ask;
}
