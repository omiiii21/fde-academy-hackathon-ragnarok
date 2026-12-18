// On-device provider checks against fake browser globals: node --test "voice/tests/*.test.mjs"
import assert from 'node:assert/strict';
import { describe, test } from 'node:test';

import { onDeviceSttProvider, onDeviceTtsProvider, pickLocalVoice } from '../static/providers.mjs';

// A recognizer class shaped like the Web Speech API. `local` controls whether it has the real
// processLocally attribute; `status` maps a language to what available() reports.
function fakeRecognition({ local = true, status = {}, sticky = true } = {}) {
  const instances = [];
  const calls = { available: [], install: 0 };
  class FakeRecognition {
    constructor() {
      this._local = false;
      this.started = false;
      instances.push(this);
    }
    start() { this.started = true; }
    stop() { this.stopped = true; }
    abort() { this.aborted = true; }
  }
  if (local) {
    Object.defineProperty(FakeRecognition.prototype, 'processLocally', {
      get() { return this._local; },
      set(v) { this._local = sticky ? v === true : false; },
    });
    FakeRecognition.available = async (opts) => {
      calls.available.push(opts);
      return status[opts.langs[0]] || 'unavailable';
    };
    FakeRecognition.install = async () => {
      calls.install += 1;
      return true;
    };
  }
  return { FakeRecognition, instances, calls };
}

function resultEvent(resultIndex, items) {
  const results = items.map(([transcript, isFinal, confidence]) => Object.assign([{ transcript, confidence }], { isFinal }));
  return { resultIndex, results };
}

describe('on-device speech-to-text', () => {
  test('no Web Speech recognition at all -> unavailable', async () => {
    assert.deepEqual(await onDeviceSttProvider({}).available(), { ok: false, reason: 'no_speech_recognition' });
  });

  test('a recognizer without processLocally (server-based) is refused, not used', async () => {
    const { FakeRecognition } = fakeRecognition({ local: false });
    const p = onDeviceSttProvider({ webkitSpeechRecognition: FakeRecognition, isSecureContext: true });
    assert.deepEqual(await p.available(), { ok: false, reason: 'on_device_not_supported' });
    const errors = [];
    p.start({ onError: (e) => errors.push(e) });
    assert.deepEqual(errors, ['on_device_unavailable']);
  });

  test('an insecure page is refused', async () => {
    const { FakeRecognition } = fakeRecognition({ status: { 'en-IN': 'available' } });
    assert.equal((await onDeviceSttProvider({ SpeechRecognition: FakeRecognition, isSecureContext: false }).available()).reason, 'insecure_context');
  });

  test('a language pack that is only downloadable is reported, and never installed', async () => {
    const { FakeRecognition, calls } = fakeRecognition({ status: { 'en-IN': 'downloadable', 'en-US': 'downloading' } });
    const p = onDeviceSttProvider({ SpeechRecognition: FakeRecognition, isSecureContext: true });
    assert.deepEqual(await p.available(), { ok: false, reason: 'on_device_model_not_installed' });
    assert.equal(calls.install, 0);
    assert.ok(calls.available.every((o) => o.processLocally === true));
  });

  test('picks the first installed language and runs a local, single-utterance session', async () => {
    const { FakeRecognition, instances } = fakeRecognition({ status: { 'en-IN': 'unavailable', 'en-US': 'available' } });
    const p = onDeviceSttProvider({ SpeechRecognition: FakeRecognition, isSecureContext: true });
    assert.deepEqual(await p.available(), { ok: true, lang: 'en-US' });

    const got = { interim: [], final: [], errors: [], ends: 0 };
    p.start({
      onInterim: (t) => got.interim.push(t), onFinal: (r) => got.final.push(r),
      onError: (e) => got.errors.push(e), onEnd: () => { got.ends += 1; },
    });
    const r = instances[0];
    assert.equal(r.processLocally, true);
    assert.equal(r.lang, 'en-US');
    assert.equal(r.interimResults, true);
    assert.equal(r.continuous, false);
    assert.equal(r.started, true);

    r.onresult(resultEvent(0, [['what is the', false, 0]]));
    r.onresult(resultEvent(0, [['what is the status', true, 0.91]]));
    r.onerror({ error: 'no-speech' });
    r.onend();
    assert.deepEqual(got.interim, ['what is the']);
    assert.deepEqual(got.final, [{ text: 'what is the status', confidence: 0.91 }]);
    assert.deepEqual(got.errors, ['no-speech']);
    assert.equal(got.ends, 1);

    p.stop();
    assert.equal(r.stopped, undefined, 'session already ended');
  });

  test('if processLocally does not stick on the instance, recognition never starts', async () => {
    const { FakeRecognition, instances } = fakeRecognition({ status: { 'en-IN': 'available' }, sticky: false });
    const p = onDeviceSttProvider({ SpeechRecognition: FakeRecognition, isSecureContext: true });
    assert.equal((await p.available()).ok, true);
    const errors = [];
    p.start({ onError: (e) => errors.push(e) });
    assert.deepEqual(errors, ['on_device_not_supported']);
    assert.equal(instances[0].started, false);
  });

  test('abort stops the running session', async () => {
    const { FakeRecognition, instances } = fakeRecognition({ status: { 'en-IN': 'available' } });
    const p = onDeviceSttProvider({ SpeechRecognition: FakeRecognition, isSecureContext: true });
    await p.available();
    p.start({ onInterim() {}, onFinal() {}, onError() {}, onEnd() {} });
    p.abort();
    assert.equal(instances[0].aborted, true);
  });
});

function fakeSynth(voices, { late = false } = {}) {
  const log = [];
  const listeners = {};
  let list = late ? [] : voices;
  const synth = {
    getVoices: () => list,
    addEventListener: (name, fn) => { listeners[name] = fn; },
    removeEventListener: () => {},
    speak: (u) => log.push(['speak', u]),
    cancel: () => log.push(['cancel']),
    deliver() {
      list = voices;
      listeners.voiceschanged?.();
    },
  };
  class Utterance {
    constructor(text) { this.text = text; }
  }
  return { synth, Utterance, log };
}

const NETWORK_VOICE = { name: 'Network English', lang: 'en-US', localService: false };
const LOCAL_US = { name: 'Local US', lang: 'en-US', localService: true };
const LOCAL_IN = { name: 'Local India', lang: 'en-IN', localService: true };
const LOCAL_FR = { name: 'Local French', lang: 'fr-FR', localService: true };

describe('on-device text-to-speech', () => {
  test('only network voices -> unavailable', async () => {
    const { synth, Utterance } = fakeSynth([NETWORK_VOICE]);
    const p = onDeviceTtsProvider({ speechSynthesis: synth, SpeechSynthesisUtterance: Utterance }, { voiceWaitMs: 0 });
    assert.deepEqual(await p.available(), { ok: false, reason: 'no_on_device_voice' });
  });

  test('no speechSynthesis -> unavailable', async () => {
    assert.equal((await onDeviceTtsProvider({}).available()).reason, 'no_speech_synthesis');
  });

  test('prefers a local en-IN voice, then en-US, then any local English voice; never a network voice', () => {
    assert.equal(pickLocalVoice([NETWORK_VOICE, LOCAL_US, LOCAL_IN]), LOCAL_IN);
    assert.equal(pickLocalVoice([NETWORK_VOICE, LOCAL_US]), LOCAL_US);
    assert.equal(pickLocalVoice([NETWORK_VOICE, { name: 'Local AU', lang: 'en-AU', localService: true }]).name, 'Local AU');
    assert.equal(pickLocalVoice([NETWORK_VOICE, LOCAL_FR]), null);
  });

  test('waits for voices that load late', async () => {
    const { synth, Utterance } = fakeSynth([LOCAL_US], { late: true });
    const p = onDeviceTtsProvider({ speechSynthesis: synth, SpeechSynthesisUtterance: Utterance }, { voiceWaitMs: 1000 });
    const pending = p.available();
    synth.deliver();
    assert.deepEqual(await pending, { ok: true, voice: 'Local US', lang: 'en-US' });
  });

  test('speaks the given text with the local voice, clearing anything queued first; cancel stops it', async () => {
    const { synth, Utterance, log } = fakeSynth([LOCAL_IN]);
    const p = onDeviceTtsProvider({ speechSynthesis: synth, SpeechSynthesisUtterance: Utterance }, { voiceWaitMs: 0 });
    await p.available();
    const events = [];
    p.speak('Grievance GR-99901 is open.', { onStart: () => events.push('start'), onEnd: () => events.push('end'), onError: (e) => events.push(e) });
    assert.deepEqual(log.map((x) => x[0]), ['cancel', 'speak']);
    const u = log[1][1];
    assert.equal(u.text, 'Grievance GR-99901 is open.');
    assert.equal(u.voice, LOCAL_IN);
    u.onstart();
    u.onerror({ error: 'interrupted' });
    assert.deepEqual(events, ['start', 'interrupted']);
    p.cancel();
    assert.equal(log.at(-1)[0], 'cancel');
  });

  test('speak without a checked voice reports an error instead of using a default (possibly network) voice', () => {
    const { synth, Utterance, log } = fakeSynth([LOCAL_IN]);
    const p = onDeviceTtsProvider({ speechSynthesis: synth, SpeechSynthesisUtterance: Utterance });
    const errors = [];
    p.speak('hello', { onError: (e) => errors.push(e) });
    assert.deepEqual(errors, ['no_on_device_voice']);
    assert.equal(log.length, 0);
  });
});
