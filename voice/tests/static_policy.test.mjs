// Static checks on what the browser page can do, and on the fixtures: node --test "voice/tests/*.test.mjs"
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, test } from 'node:test';

import { checkLoopbackUrl } from '../harness.mjs';
import { expectationFailures, invariantFailures, loadCases, runCase } from '../testing/script-runner.mjs';
import { cannedAsk } from '../testing/mocks.mjs';

const STATIC = fileURLToPath(new URL('../static/', import.meta.url));
const files = Object.fromEntries(readdirSync(STATIC).map((f) => [f, readFileSync(STATIC + f, 'utf8')]));
// Full-line comments are dropped so a comment that names a forbidden API (to say it is not used) is fine.
const scripts = Object.entries(files)
  .filter(([f]) => f.endsWith('.mjs'))
  .map(([f, src]) => [f, src.replace(/^\s*\/\/.*$/gm, '')]);

describe('the page cannot record, store or upload', () => {
  const FORBIDDEN = {
    getUserMedia: /getUserMedia/, MediaRecorder: /MediaRecorder/, AudioContext: /AudioContext/, localStorage: /localStorage/,
    sessionStorage: /sessionStorage/, indexedDB: /indexedDB/, sendBeacon: /sendBeacon/, WebSocket: /WebSocket/,
    XMLHttpRequest: /XMLHttpRequest/, cookies: /document\.cookie/, innerHTML: /innerHTML|outerHTML|insertAdjacentHTML/,
    eval: /\beval\(|new Function\(/, 'language-pack install': /\.install\(/, 'absolute URL': /https?:\/\//,
    'direct fetch': /(?<![.\w])fetch\(/,
  };
  for (const [name, pattern] of Object.entries(FORBIDDEN)) {
    test(`no ${name} in the page scripts`, () => {
      for (const [file, src] of scripts) assert.doesNotMatch(src, pattern, `${file} uses ${name}`);
    });
  }

  test('the only request the page makes is POST /voice/ask on its own origin', () => {
    const fetchCalls = scripts.flatMap(([, src]) => [...src.matchAll(/httpAsk\(([^)]*)\)/g)].map((m) => m[1]));
    assert.deepEqual(fetchCalls.filter((a) => !a.startsWith('url')), ["'/voice/ask'"]);
  });

  test('index.html has no inline script, style or event handlers (CSP can stay strict)', () => {
    const html = files['index.html'];
    assert.doesNotMatch(html, /<script(?![^>]*\bsrc=)[^>]*>/);
    assert.doesNotMatch(html, /\sstyle=/);
    assert.doesNotMatch(html, /\son[a-z]+=/);
    assert.doesNotMatch(html, /<style/);
  });
});

describe('synthetic fixtures', () => {
  const raw = readFileSync(fileURLToPath(new URL('../fixtures/speech_scripts.json', import.meta.url)), 'utf8');
  const cases = loadCases();

  test('use only synthetic callers and claims', () => {
    for (const m of raw.matchAll(/\b(?:CU|ST|CL)-[\d-]*\d(?![\dx-])/g)) { // CU-999xx in prose is a pattern, not an ID
      assert.match(m[0], /^(CU-999\d\d|ST-90\d|CL-26-99999\d\d)$/, `non-synthetic ID ${m[0]}`);
    }
    for (const m of raw.matchAll(/[\w.+-]+@[\w-]+(?:\.[\w-]+)+/g)) assert.match(m[0], /@example\.test$/);
    for (const m of raw.matchAll(/"[^"]*\.(pdf|docx|xlsx)[^"]*"/g)) assert.match(m[0], /"SYN-/, `non-synthetic source ${m[0]}`);
  });

  test('cover every required path', () => {
    const kinds = new Set(cases.map((c) => c.kind));
    for (const k of ['allowed', 'refused', 'uncertain_stt', 'cancellation', 'unavailable_provider', 'typed_fallback', 'speech_guard', 'error']) {
      assert.ok(kinds.has(k), `no ${k} case`);
    }
  });

  for (const c of cases) {
    test(`case ${c.id} passes offline`, async () => {
      const rec = await runCase(c);
      assert.deepEqual([...invariantFailures(rec), ...expectationFailures(c, rec)], []);
    });
  }

  test('cancellation cases also pass with a client that aborts like fetch()', async () => {
    for (const c of cases.filter((x) => x.kind === 'cancellation')) {
      const rec = await runCase(c, { ask: cannedAsk(c.replies, { honourAbort: true }) });
      assert.deepEqual([...invariantFailures(rec), ...expectationFailures(c, rec)], [], c.id);
    }
  });
});

test('the harness live mode accepts loopback URLs only', () => {
  assert.equal(checkLoopbackUrl('http://127.0.0.1:8010/voice/ask'), 'http://127.0.0.1:8010/voice/ask');
  assert.ok(checkLoopbackUrl('http://localhost:8010/voice/ask'));
  assert.ok(checkLoopbackUrl('http://[::1]:8010/voice/ask'));
  for (const bad of ['https://example.com/ask', 'http://10.0.0.5:8000/ask', 'http://0.0.0.0:8000/ask', 'http://u:p@127.0.0.1/ask', 'file:///tmp/x']) {
    assert.throws(() => checkLoopbackUrl(bad), bad);
  }
});
