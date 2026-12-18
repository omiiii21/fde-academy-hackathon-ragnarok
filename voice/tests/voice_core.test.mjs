// Offline tests for the voice core: node --test "voice/tests/*.test.mjs"
import assert from 'node:assert/strict';
import { describe, test } from 'node:test';

import {
  LIMITS, VoiceController, decideUtterance, httpAsk, normalizeTranscript, speechDecision, unavailableProvider,
  validateAskResponse,
} from '../static/voice-core.mjs';
import { RecordingTts, ScriptedStt, cannedAsk } from '../testing/mocks.mjs';

const CALLER = { id: 'CU-99901', role: 'customer' };
const PAYOUT = {
  answer: "LaneSure's payable amount on claim CL-26-9999901 is ₹23,500 under wording version 3 (clause C8).",
  value: 23500,
  sources: ['SYN-W3_Policy_Wording_v3.pdf, clause C8', 'database: claims, claim_items, policies'],
  refused: false,
};
const REFUSAL = {
  answer: "I can't help with that. I can only discuss your own policies and claims, and I can't confirm whether any other record exists.",
  value: null, sources: [], refused: true,
};
const tick = () => new Promise((r) => setTimeout(r, 0));

function setup({ replies = [], stt = true, tts = true, honourAbort = false } = {}) {
  const events = [];
  const s = new ScriptedStt(stt);
  const t = new RecordingTts(tts);
  const ask = cannedAsk(replies, { honourAbort });
  const c = new VoiceController({ ask, stt: s, tts: t, caller: CALLER, conversationId: 'c-test', onEvent: (type, d) => events.push({ type, ...d }) });
  const of = (type) => events.filter((e) => e.type === type);
  return { c, s, t, ask, events, of };
}

async function say(ctx, text, confidence = 0.9, interim = []) {
  assert.equal(ctx.c.startListening(), true);
  for (const i of interim) ctx.s.interim(i);
  ctx.s.queueFinal({ text, confidence });
  ctx.c.stopListening();
  await tick();
  await tick();
}

describe('validateAskResponse mirrors the /ask contract', () => {
  test('accepts an answer and a refusal', () => {
    assert.deepEqual(validateAskResponse(PAYOUT), { ok: true });
    assert.deepEqual(validateAskResponse(REFUSAL), { ok: true });
    assert.deepEqual(validateAskResponse({ answer: 'Which claim?', value: null, sources: [], refused: false }), { ok: true });
    assert.deepEqual(validateAskResponse({ answer: 'Not held.', value: 'not_found', sources: [], refused: false }), { ok: true });
  });

  const bad = {
    extra_field: { ...PAYOUT, debug: 'x' },
    missing_field: { answer: 'x', value: null, sources: [] },
    boolean_value: { ...PAYOUT, value: true },
    nan_value: { ...PAYOUT, value: Number.NaN },
    blank_string_value: { ...PAYOUT, value: '  ' },
    empty_answer: { ...PAYOUT, answer: ' ' },
    refusal_with_value: { ...REFUSAL, value: 1 },
    refusal_with_sources: { ...REFUSAL, sources: ['database: claims'] },
    duplicate_source: { ...PAYOUT, sources: ['a', 'a'] },
    long_source: { ...PAYOUT, sources: ['x'.repeat(LIMITS.maxSourceChars + 1)] },
    sources_not_list: { ...PAYOUT, sources: 'database: claims' },
    refused_not_bool: { ...PAYOUT, refused: 'false' },
    array_body: [PAYOUT],
    null_body: null,
  };
  for (const [name, body] of Object.entries(bad)) {
    test(`rejects ${name}`, () => assert.equal(validateAskResponse(body).ok, false));
  }
});

describe('transcripts', () => {
  test('joins spoken IDs and collapses whitespace, nothing else', () => {
    assert.equal(normalizeTranscript('  how much on my claim CL 26 999 9901 '), 'how much on my claim CL-26-9999901');
    assert.equal(normalizeTranscript('phone for customer cu 99901'), 'phone for customer CU-99901');
    assert.equal(normalizeTranscript('staff st 9 0 1 please'), 'staff ST-901 please');
    assert.equal(normalizeTranscript('claim CL-26-9999901 2 items worth 23500'), 'claim CL-26-9999901 2 items worth 23500');
    assert.equal(normalizeTranscript('claim CL 26 99999 oh one'), 'claim CL 26 99999 oh one');
    assert.equal(normalizeTranscript(undefined), '');
  });

  test('only a confident, non-empty final is sent on its own', () => {
    assert.deepEqual(decideUtterance({ text: 'status of CL 26 9999901', confidence: 0.9 }), { action: 'send', text: 'status of CL-26-9999901' });
    assert.equal(decideUtterance({ text: 'x', confidence: LIMITS.minConfidence }).action, 'send');
    assert.deepEqual(decideUtterance({ text: 'status', confidence: 0.59 }), { action: 'confirm', text: 'status', reason: 'low_confidence' });
    for (const confidence of [0, undefined, null, Number.NaN, '0.9']) {
      assert.equal(decideUtterance({ text: 'status', confidence }).reason, 'confidence_unknown');
    }
    assert.deepEqual(decideUtterance({ text: '   ', confidence: 0.99 }), { action: 'ignore', reason: 'empty' });
    assert.equal(decideUtterance({ text: 'a'.repeat(LIMITS.maxQuestionChars + 5), confidence: 0.99 }).reason, 'too_long');
  });
});

describe('speech guard: verbatim answer or nothing', () => {
  test('speaks an ordinary answer verbatim', () => {
    assert.deepEqual(speechDecision(PAYOUT), { speak: true, text: PAYOUT.answer });
    assert.deepEqual(speechDecision(REFUSAL), { speak: true, text: REFUSAL.answer });
  });

  test('masked contact details may be spoken; full ones are not', () => {
    assert.equal(speechDecision({ answer: 'Contact on record (masked): phone ***********0001, email ****************test.' }).speak, true);
    assert.equal(speechDecision({ answer: 'Contact on record: phone +91 90000 00001.' }).reason, 'contact_details');
    assert.equal(speechDecision({ answer: 'Email cu99901@example.test for details.' }).reason, 'contact_details');
  });

  test('record IDs, dates and amounts are not mistaken for phone numbers', () => {
    const text = 'Claim CL-26-9999901 (2 items) on policy LS-PC-26-990001, raised 2026-11-02, pays ₹23,500.';
    assert.equal(speechDecision({ answer: text }).speak, true);
  });

  test('credential-looking text and over-long answers stay on screen', () => {
    assert.equal(speechDecision({ answer: 'Use key sk-FAKEFAKEFAKEFAKEFAKE1234 now' }).reason, 'looks_like_a_credential');
    assert.equal(speechDecision({ answer: 'password: hunter2' }).reason, 'looks_like_a_credential');
    assert.equal(speechDecision({ answer: 'word '.repeat(200) }).reason, 'too_long_to_read');
    assert.equal(speechDecision({ answer: '' }).speak, false);
  });
});

describe('VoiceController', () => {
  test('allowed: final utterance -> one /ask request -> answer and sources shown -> answer read verbatim', async () => {
    const ctx = setup({ replies: [{ question: 'how much on my claim CL-26-9999901', body: PAYOUT }] });
    await ctx.c.enableVoice();
    await say(ctx, 'how much on my claim CL 26 9999901', 0.93, ['how much', 'how much on my claim']);
    assert.deepEqual(ctx.ask.calls, [{ question: 'how much on my claim CL-26-9999901', user: CALLER, conversation_id: 'c-test' }]);
    const [answer] = ctx.of('answer');
    assert.deepEqual(answer.response.sources, PAYOUT.sources);
    assert.equal(answer.response.value, 23500);
    assert.deepEqual(ctx.t.spoken, [PAYOUT.answer]);
    assert.deepEqual(ctx.of('caption').map((e) => e.final), [false, false, true]);
    ctx.t.finish();
    assert.equal(ctx.of('spoken').length, 1);
  });

  test('refused: the refusal is shown with no sources and read as given', async () => {
    const ctx = setup({ replies: [{ question: 'status of claim CL-26-9999902', body: REFUSAL }] });
    await ctx.c.enableVoice();
    await say(ctx, 'status of claim CL 26 9999902');
    const [answer] = ctx.of('answer');
    assert.equal(answer.response.refused, true);
    assert.deepEqual(answer.response.sources, []);
    assert.deepEqual(ctx.t.spoken, [REFUSAL.answer]);
  });

  test('interim captions are never sent', async () => {
    const ctx = setup();
    await ctx.c.enableVoice();
    ctx.c.startListening();
    ctx.s.interim('what is the status');
    ctx.s.interim('what is the status of my claim');
    ctx.c.abortListening();
    await tick();
    assert.equal(ctx.ask.calls.length, 0);
    assert.equal(ctx.of('caption').length, 2);
  });

  test('uncertain STT: low or unknown confidence goes to the text box, nothing is sent or spoken', async () => {
    const ctx = setup();
    await ctx.c.enableVoice();
    await say(ctx, 'status of claim CL 26 99999 oh one', 0.4);
    await say(ctx, 'status of my grievance', 0);
    assert.deepEqual(ctx.of('confirm').map((e) => e.reason), ['low_confidence', 'confidence_unknown']);
    assert.equal(ctx.ask.calls.length, 0);
    assert.equal(ctx.t.spoken.length, 0);
  });

  test('an empty final is ignored', async () => {
    const ctx = setup();
    await ctx.c.enableVoice();
    await say(ctx, '   ', 0.9);
    assert.equal(ctx.of('ignored').length, 1);
    assert.equal(ctx.ask.calls.length, 0);
  });

  test('cancellation: pressing talk stops playback and cancels the pending reply, which is dropped when it arrives late', async () => {
    const ctx = setup({ replies: [
      { question: 'first question', body: PAYOUT },
      { question: 'slow question', body: { ...PAYOUT, answer: 'SLOW ANSWER' }, delay_ms: 30 },
    ] });
    await ctx.c.enableVoice();
    await ctx.c.submitTyped('first question');
    assert.equal(ctx.c.speaking, 1);
    const slow = ctx.c.submitTyped('slow question'); // also stops reading the first answer
    assert.equal(ctx.of('playback_stopped').length, 1);
    assert.equal(ctx.c.startListening(), true); // barge in while the slow reply is pending
    assert.equal(ctx.of('cancelled').length, 1);
    assert.deepEqual(await slow, { turn: 2, status: 'stale' });
    assert.equal(ctx.of('answer').length, 1);
    assert.deepEqual(ctx.t.spoken, [PAYOUT.answer]);
    assert.ok(ctx.t.cancels >= 1);
    assert.equal(ctx.of('error').length, 0, 'a deliberate cancel is not an error');
  });

  test('cancellation with a fetch-like client that honours abort', async () => {
    const ctx = setup({ honourAbort: true, replies: [{ question: 'slow question', body: PAYOUT, delay_ms: 20 }] });
    await ctx.c.enableVoice();
    const p = ctx.c.submitTyped('slow question');
    assert.equal(ctx.c.interrupt('stop_pressed'), true);
    assert.deepEqual(await p, { turn: 1, status: 'stale' });
    assert.equal(ctx.of('answer').length, 0);
    assert.equal(ctx.t.spoken.length, 0);
  });

  test('a caption heard while an answer is being read stops the playback (barge-in hook)', async () => {
    const ctx = setup({ replies: [{ question: 'q', body: PAYOUT }] });
    await ctx.c.enableVoice();
    await ctx.c.submitTyped('q');
    ctx.c.listening = true; // as if an open mic were running
    ctx.c.listenSeq = 7;
    ctx.c._onInterim(7, 'wait');
    assert.equal(ctx.of('playback_stopped').length, 1);
    assert.equal(ctx.c.speaking, null);
  });

  test('Stop with nothing running reports nothing stopped', async () => {
    const ctx = setup();
    assert.equal(ctx.c.interrupt('stop_pressed'), false);
  });

  test('unavailable providers: explicit text-only mode, the mic does not open, typed questions still work silently', async () => {
    const ctx = setup({ stt: 'on_device_not_supported', tts: 'no_on_device_voice',
      replies: [{ question: 'What is the status of my grievance', body: { answer: 'It is open.', value: 'open', sources: ['database: grievances'], refused: false } }] });
    const caps = await ctx.c.enableVoice();
    assert.deepEqual(caps, { input: 'typed', output: 'text', inputReason: 'on_device_not_supported', outputReason: 'no_on_device_voice' });
    assert.equal(ctx.c.startListening(), false);
    assert.equal(ctx.s.starts, 0);
    const r = await ctx.c.submitTyped('What is the status of my grievance');
    assert.equal(r.status, 'answered');
    assert.deepEqual(r.speech, { speak: false, reason: 'text_only' });
    assert.equal(ctx.t.spoken.length, 0);
  });

  test('a provider that throws while being checked counts as unavailable', async () => {
    const broken = { id: 'broken', available: async () => { throw new Error('boom'); } };
    const c = new VoiceController({ ask: async () => PAYOUT, stt: broken, tts: unavailableProvider('none', 'no_speech_synthesis'), caller: CALLER });
    assert.deepEqual(await c.enableVoice(), { input: 'typed', output: 'text', inputReason: 'provider_check_failed', outputReason: 'no_speech_synthesis' });
  });

  test('voice stays off until enableVoice() is called (opt-in)', async () => {
    const ctx = setup({ replies: [{ question: 'q', body: PAYOUT }] });
    assert.equal(ctx.c.startListening(), false);
    const r = await ctx.c.submitTyped('q');
    assert.equal(r.speech.reason, 'text_only');
    assert.equal(ctx.t.spoken.length, 0);
  });

  test('mic permission denied switches input to typed', async () => {
    const ctx = setup();
    await ctx.c.enableVoice();
    ctx.c.startListening();
    ctx.s.fail('not-allowed');
    assert.equal(ctx.c.capabilities().input, 'typed');
    assert.equal(ctx.c.capabilities().output, 'speech');
    assert.equal(ctx.c.startListening(), false);
  });

  test('a non-fatal STT error (no speech) keeps the mic available', async () => {
    const ctx = setup();
    await ctx.c.enableVoice();
    ctx.c.startListening();
    ctx.s.fail('no-speech');
    assert.equal(ctx.c.capabilities().input, 'voice');
  });

  test('results from an aborted mic session are dropped', async () => {
    const ctx = setup();
    await ctx.c.enableVoice();
    ctx.c.startListening();
    const old = ctx.s.handlers;
    ctx.c.abortListening();
    old.onFinal({ text: 'late words', confidence: 0.99 });
    await tick();
    assert.equal(ctx.ask.calls.length, 0);
  });

  test('a reply that breaks the contract is neither shown nor spoken', async () => {
    const ctx = setup({ replies: [{ question: 'q', body: { answer: 'Yes.', value: true, sources: [], refused: false } }] });
    await ctx.c.enableVoice();
    const r = await ctx.c.submitTyped('q');
    assert.equal(r.status, 'invalid');
    assert.equal(ctx.of('answer').length, 0);
    assert.equal(ctx.t.spoken.length, 0);
    assert.deepEqual(ctx.of('error').map((e) => `${e.stage}:${e.reason}`), ['contract:value']);
  });

  test('an /ask failure is reported on screen and nothing is spoken', async () => {
    const ctx = setup({ replies: [{ question: 'q', http_error: 502 }] });
    await ctx.c.enableVoice();
    assert.equal((await ctx.c.submitTyped('q')).status, 'error');
    assert.equal(ctx.t.spoken.length, 0);
  });

  test('the request carries exactly the /ask fields and the current caller', async () => {
    const ctx = setup({ replies: [{ question: 'q', body: PAYOUT }] });
    ctx.c.setCaller({ id: 'ST-901', role: 'claims_executive' });
    await ctx.c.submitTyped('  q  ');
    assert.deepEqual(ctx.ask.calls, [{ question: 'q', user: { id: 'ST-901', role: 'claims_executive' }, conversation_id: 'c-test' }]);
  });

  test('changing the caller cancels the pending question', async () => {
    const ctx = setup({ replies: [{ question: 'q', body: PAYOUT, delay_ms: 10 }] });
    const p = ctx.c.submitTyped('q');
    ctx.c.setCaller({ id: 'CU-99902', role: 'customer' });
    assert.equal((await p).status, 'stale');
  });

  test('turning voice off stops playback and returns to text-only', async () => {
    const ctx = setup({ replies: [{ question: 'q', body: PAYOUT }] });
    await ctx.c.enableVoice();
    await ctx.c.submitTyped('q');
    ctx.c.disableVoice();
    assert.equal(ctx.of('playback_stopped').length, 1);
    assert.deepEqual(ctx.c.capabilities(), { input: 'typed', output: 'text', inputReason: 'voice_off', outputReason: 'voice_off' });
  });

  test('the answer object handed to the UI cannot be altered', async () => {
    const ctx = setup({ replies: [{ question: 'q', body: PAYOUT }] });
    const r = await ctx.c.submitTyped('q');
    assert.throws(() => { r.response.answer = 'changed'; }, TypeError);
    assert.throws(() => { r.response.sources.push('x'); }, TypeError);
  });

  test('an over-long typed question is not sent', async () => {
    const ctx = setup();
    await ctx.c.submitTyped('a'.repeat(LIMITS.maxQuestionChars + 1));
    assert.equal(ctx.ask.calls.length, 0);
  });
});

describe('httpAsk', () => {
  test('POSTs the request as JSON to the given same-origin path, refusing redirects', async () => {
    const seen = [];
    const fetchImpl = async (url, init) => {
      seen.push({ url, init });
      return { ok: true, status: 200, json: async () => PAYOUT };
    };
    const body = await httpAsk('/voice/ask', { fetchImpl })({ question: 'q', user: CALLER, conversation_id: null });
    assert.deepEqual(body, PAYOUT);
    assert.equal(seen[0].url, '/voice/ask');
    assert.equal(seen[0].init.method, 'POST');
    assert.equal(seen[0].init.redirect, 'error');
    assert.equal(seen[0].init.credentials, 'same-origin');
    assert.deepEqual(JSON.parse(seen[0].init.body), { question: 'q', user: CALLER, conversation_id: null });
  });

  test('a non-200 reply is an error, and an abort reaches fetch', async () => {
    let signal;
    const fetchImpl = async (_url, init) => {
      signal = init.signal;
      return { ok: false, status: 502, json: async () => ({}) };
    };
    const controller = new AbortController();
    await assert.rejects(httpAsk('/voice/ask', { fetchImpl })({}, { signal: controller.signal }), { name: 'AskHttpError' });
    controller.abort();
    assert.equal(signal.aborted, true);
  });
});
