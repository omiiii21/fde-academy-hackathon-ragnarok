#!/usr/bin/env node
// Voice adapter harness: replays the synthetic speech scripts in voice/fixtures through the real voice core
// with scripted speech engines (no audio, no browser) and prints what was sent, shown and read aloud.
//
//   node voice/harness.mjs                     offline: canned /ask replies (exit 1 on any failure)
//   node voice/harness.mjs --ask-url http://127.0.0.1:8010/voice/ask
//                                              live: only cases marked "live", through the local voice
//                                              adapter to a running /ask on this machine
//   node voice/harness.mjs --out /tmp/voice.jsonl
//
// The live mode refuses any URL that is not on this machine. Use it only with synthetic callers and claims.
import { writeFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';

import { httpAsk } from './static/voice-core.mjs';
import { expectationFailures, invariantFailures, loadCases, runCase } from './testing/script-runner.mjs';

const LOOPBACK = new Set(['127.0.0.1', 'localhost', '[::1]', '::1']);

export function checkLoopbackUrl(raw) {
  const url = new URL(raw);
  if (!['http:', 'https:'].includes(url.protocol) || !LOOPBACK.has(url.hostname) || url.username || url.password) {
    throw new Error('--ask-url must be http(s) on this machine (127.0.0.1, localhost or ::1)');
  }
  return url.toString();
}

async function main() {
  const { values } = parseArgs({
    options: {
      'ask-url': { type: 'string' },
      out: { type: 'string' },
      case: { type: 'string', multiple: true },
    },
  });
  const live = Boolean(values['ask-url']);
  const ask = live ? httpAsk(checkLoopbackUrl(values['ask-url']), { timeoutMs: 65000 }) : null;
  let cases = loadCases();
  if (live) cases = cases.filter((c) => c.live);
  if (values.case?.length) cases = cases.filter((c) => values.case.includes(c.id));

  const rows = [];
  let failed = 0;
  for (const c of cases) {
    const rec = await runCase(c, { ask });
    const failures = [...invariantFailures(rec), ...expectationFailures(c, rec, { live })];
    if (failures.length) failed += 1;
    rows.push({ rec, failures });
  }

  const mode = live ? `live via ${values['ask-url']}` : 'offline, canned /ask replies';
  console.log(`Voice adapter harness (${mode}): ${rows.length - failed}/${rows.length} cases pass\n`);
  for (const { rec, failures } of rows) {
    const last = rec.shown.at(-1);
    const summary = [
      `status=${rec.statuses.join(',') || '-'}`,
      `sent=${rec.sent.length}`,
      `spoken=${rec.spoken.length}`,
      rec.speechSkipped.length ? `not_spoken=${rec.speechSkipped.join(',')}` : null,
      rec.confirms.length ? `confirm=${rec.confirms.map((x) => x.reason).join(',')}` : null,
      rec.stale ? `stale_dropped=${rec.stale}` : null,
      rec.playbackStopped ? `playback_stopped=${rec.playbackStopped}` : null,
      `io=${rec.capabilities.input}/${rec.capabilities.output}`,
      last ? `value=${JSON.stringify(last.response.value)} sources=${last.response.sources.length}` : null,
    ].filter(Boolean).join(' ');
    console.log(`${failures.length ? 'FAIL' : 'ok  '} ${rec.id.padEnd(46)} ${summary}`);
    for (const f of failures) console.log(`       - ${f}`);
  }
  if (values.out) {
    const lines = rows.map(({ rec, failures }) => JSON.stringify({
      id: rec.id, kind: rec.kind, mode: live ? 'live' : 'canned', sent: rec.sent, statuses: rec.statuses,
      shown: rec.shown.map((s) => ({ question: s.question, ...s.response, spoken: s.speech.speak, not_spoken_reason: s.speech.reason ?? null })),
      confirms: rec.confirms, stale_dropped: rec.stale, playback_stopped: rec.playbackStopped, errors: rec.errors,
      capabilities: rec.capabilities, failures,
    }));
    writeFileSync(values.out, `${lines.join('\n')}\n`);
  }
  return failed ? 1 : 0;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().then((code) => process.exit(code), (err) => {
    console.error(err.message);
    process.exit(2);
  });
}
