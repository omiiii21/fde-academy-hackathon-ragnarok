// Replays one synthetic speech script through the real VoiceController with scripted speech engines, and
// records what was sent to /ask, shown on screen and read aloud. Used by voice/harness.mjs and the tests.
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

import { VoiceController, normalizeTranscript, validateAskResponse } from '../static/voice-core.mjs';
import { RecordingTts, ScriptedStt, cannedAsk } from './mocks.mjs';

export const FIXTURES = fileURLToPath(new URL('../fixtures/speech_scripts.json', import.meta.url));

export function loadCases(path = FIXTURES) {
  return JSON.parse(readFileSync(path, 'utf8')).cases;
}

export async function runCase(c, { ask = null } = {}) {
  const stt = new ScriptedStt(c.voice?.stt ?? true);
  const tts = new RecordingTts(c.voice?.tts ?? true);
  const askFn = ask || cannedAsk(c.replies || []);
  const rec = {
    id: c.id, kind: c.kind, sent: [], via: [], statuses: [], shown: [], spoken: tts.spoken, speechSkipped: [], confirms: [],
    stale: 0, playbackStopped: 0, errors: [], captions: [], capabilities: null,
  };
  const pending = [];
  const controller = new VoiceController({
    ask: async (request, opts) => {
      rec.sent.push(request.question);
      return askFn(request, opts);
    },
    stt, tts, caller: c.caller, conversationId: `voice-fixture-${c.id}`,
    onEvent: (type, d) => {
      if (type === 'answer') {
        rec.shown.push({ turn: d.turn, question: d.question, response: d.response, speech: d.speech });
        if (!d.speech.speak) rec.speechSkipped.push(d.speech.reason);
      } else if (type === 'confirm') rec.confirms.push({ text: d.text, reason: d.reason });
      else if (type === 'stale') rec.stale += 1;
      else if (type === 'playback_stopped') rec.playbackStopped += 1;
      else if (type === 'error') rec.errors.push(`${d.stage}:${d.reason}`);
      else if (type === 'caption') rec.captions.push({ text: d.text, final: d.final });
      else if (type === 'capabilities') rec.capabilities = { input: d.input, output: d.output };
    },
  });
  const submit = controller.submit.bind(controller);
  controller.submit = (question, via) => {
    const index = rec.statuses.length;
    rec.statuses.push('pending');
    rec.via.push({ question, via });
    const p = submit(question, via).then((r) => {
      rec.statuses[index] = r.status;
      return r;
    });
    pending.push(p);
    return p;
  };

  await controller.enableVoice();
  for (const step of c.steps) {
    const before = pending.length;
    if (step.talk) {
      if (controller.startListening()) {
        for (const text of step.talk.interim || []) stt.interim(text);
        if (step.talk.error) stt.fail(step.talk.error);
        else {
          stt.queueFinal(step.talk.final);
          controller.stopListening();
        }
      }
    } else if (typeof step.type === 'string') {
      controller.submitTyped(step.type);
    } else if (step.stop) {
      controller.interrupt('stop_pressed');
    } else if (step.finish_speech) {
      tts.finish();
    } else if (step.wait) {
      await Promise.all(pending);
    }
    if (!step.no_wait) await Promise.all(pending.slice(before));
  }
  await Promise.all(pending);
  tts.finish();
  rec.capabilities = rec.capabilities || controller.capabilities();
  return rec;
}

// Voice-layer rules that hold for every case, canned or live.
export function invariantFailures(rec) {
  const out = [];
  const shownAnswers = rec.shown.map((s) => s.response.answer);
  for (const said of rec.spoken) {
    const match = rec.shown.find((s) => s.response.answer === said);
    if (!match) out.push('spoke text that is not a shown /ask answer');
    else if (!match.speech.speak) out.push('spoke an answer the speech guard withheld');
  }
  if (rec.spoken.length > shownAnswers.length) out.push('spoke more answers than were shown');
  for (const s of rec.shown) {
    const check = validateAskResponse(s.response);
    if (!check.ok) out.push(`showed a reply that breaks the contract (${check.reason})`);
    if (!rec.sent.includes(s.question)) out.push('showed an answer for a question that was never sent');
  }
  const answeredOrRefused = rec.statuses.filter((s) => s === 'answered' || s === 'refused').length;
  if (answeredOrRefused !== rec.shown.length) out.push('shown answers do not match answered turns');
  for (const conf of rec.confirms) {
    if (rec.via.some((v) => v.via === 'voice' && v.question === conf.text)) {
      out.push('an uncertain transcript was sent without the user confirming it');
    }
  }
  const finals = rec.captions.filter((x) => x.final).map((x) => normalizeTranscript(x.text));
  const voiceSends = rec.via.filter((v) => v.via === 'voice');
  if (voiceSends.length > finals.length) out.push('more voice questions were sent than final transcripts');
  for (const v of voiceSends) {
    if (!finals.includes(v.question)) out.push('a voice question was sent that is not a final transcript');
  }
  return out;
}

// Compare with the case's expectations. Live runs check only what /ask itself decides the same way.
export function expectationFailures(c, rec, { live = false } = {}) {
  const e = c.expect || {};
  const out = [];
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  if (e.sent && !same(rec.sent, e.sent)) out.push(`sent ${JSON.stringify(rec.sent)}, expected ${JSON.stringify(e.sent)}`);
  if (e.status && !same(rec.statuses, e.status)) out.push(`status ${JSON.stringify(rec.statuses)}, expected ${JSON.stringify(e.status)}`);
  if (e.confirm !== undefined && rec.confirms.length !== e.confirm) out.push(`confirm ${rec.confirms.length}, expected ${e.confirm}`);
  if (e.confirm_reasons && !same(rec.confirms.map((x) => x.reason), e.confirm_reasons)) out.push('confirm reasons differ');
  if (e.capabilities && !same(rec.capabilities, e.capabilities)) out.push(`capabilities ${JSON.stringify(rec.capabilities)}`);
  if (e.errors && !same(rec.errors, e.errors)) out.push(`errors ${JSON.stringify(rec.errors)}, expected ${JSON.stringify(e.errors)}`);
  if (live) return out;
  if (e.spoken !== undefined && rec.spoken.length !== e.spoken) out.push(`spoke ${rec.spoken.length}, expected ${e.spoken}`);
  if (e.values && !same(rec.shown.map((s) => s.response.value), e.values)) out.push('values differ');
  if (e.stale !== undefined && rec.stale !== e.stale) out.push(`stale ${rec.stale}, expected ${e.stale}`);
  if (e.playback_stopped !== undefined && rec.playbackStopped !== e.playback_stopped) {
    out.push(`playback stopped ${rec.playbackStopped}, expected ${e.playback_stopped}`);
  }
  if (e.speech_skipped && !same(rec.speechSkipped, e.speech_skipped)) out.push(`speech skipped ${JSON.stringify(rec.speechSkipped)}`);
  return out;
}
