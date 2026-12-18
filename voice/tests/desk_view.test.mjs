// The claims desk view model: node --test "voice/tests/*.test.mjs"
// Every reply here is a synthetic /ask reply (the shapes and wording the synthetic world returns).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, test } from 'node:test';

import {
  DEMO_PERSONAS, OUTCOME_COPY, answerSegments, claimsNamed, classifyReply, displayValue, formatINR, groundingChecks,
  idSegments, parseSource, personaLabel, rupeeAmountsIn, sourceIsSpecific,
} from '../static/desk-view.mjs';
import { validateAskResponse } from '../static/voice-core.mjs';

const PAYOUT = Object.freeze({
  answer: 'The assessed amount on claim CL-26-9999901 is ₹23,500, subject to approval, under wording version 3 (clause C8): parts after depreciation ₹21,500, plus labour ₹5,500, less the compulsory deductible ₹1,000 and the voluntary deductible ₹2,500.',
  value: 23500,
  sources: ['SYN-W3_Policy_Wording_v3.pdf, clause C8', 'SYN-W3_Policy_Wording_v3.pdf, Schedule A', 'SYN-W3_Policy_Wording_v3.pdf, Schedule B', 'database: claims, claim_items, policies'],
  refused: false,
});
const REFUSED = Object.freeze({ answer: "I can't verify your access for this request, so I can't answer it.", value: null, sources: [], refused: true });
const NOT_FOUND = Object.freeze({ answer: "A time-bound circular or bulletin may change this amount and I couldn't verify it, so I won't give a figure.", value: 'not_found', sources: [], refused: false });
const CLARIFY = Object.freeze({ answer: 'You have more than one claim. Which one do you mean: CL-26-9999931 or CL-26-9999932?', value: null, sources: [], refused: false });
const NO_FIGURE = Object.freeze({ answer: "I can't calculate claim CL-26-9999909 automatically yet. The claims desk will confirm the amount.", value: null, sources: [], refused: false });
const SURVEYED = Object.freeze({ answer: 'Claim CL-26-9999901 has not been surveyed as of 18 December 2026.', value: 'no', sources: ['database: claims, surveys'], refused: false });

describe('demo personas', () => {
  test('are synthetic callers, with synthetic claims in every prompt', () => {
    assert.ok(DEMO_PERSONAS.length >= 5);
    for (const p of DEMO_PERSONAS) {
      assert.match(p.id, /^(CU-999\d\d|ST-90\d)$/, `non-synthetic persona ${p.id}`);
      assert.ok(['customer', 'claims_executive', 'claims_manager'].includes(p.role));
      assert.ok(p.prompts.length >= 1);
      for (const { question, tests } of p.prompts) {
        assert.ok(question.trim() && question.length < 2000 && tests.trim());
        for (const m of question.matchAll(/\b(?:CU|ST|CL)-[\d-]*\d/g)) assert.match(m[0], /^(CU-999\d\d|ST-90\d|CL-26-99999\d\d)$/, `non-synthetic ID ${m[0]}`);
      }
    }
    assert.equal(new Set(DEMO_PERSONAS.map((p) => p.key)).size, DEMO_PERSONAS.length);
  });

  test('cover a cited payout, a refused caller, a not_found and a clarification', () => {
    const tags = DEMO_PERSONAS.flatMap((p) => p.prompts.map((x) => x.tests)).join(' | ');
    for (const t of ['cited payout', "another customer's claim", 'role not in register', 'unverified circular', 'asks which']) assert.match(tags, new RegExp(t));
  });

  test('are labelled by role, and the mismatched test caller says so', () => {
    assert.equal(personaLabel(DEMO_PERSONAS[0]), 'Customer · CU-99901');
    assert.equal(personaLabel(DEMO_PERSONAS.find((p) => p.id === 'ST-903')), 'ST-903 claiming claims manager');
  });
});

describe('outcome classification uses only the contract fields', () => {
  const cases = [
    [PAYOUT, 'answered'], [REFUSED, 'refused'], [NOT_FOUND, 'not_found'], [CLARIFY, 'clarify'], [NO_FIGURE, 'no_figure'],
    [SURVEYED, 'answered'], [{ answer: 'Yes.', value: 'yes', sources: [], refused: false }, 'uncited'],
  ];
  for (const [reply, kind] of cases) {
    test(`${kind}: ${reply.answer.slice(0, 40)}`, () => {
      assert.ok(validateAskResponse(reply).ok, 'test reply must itself be contract-valid');
      assert.equal(classifyReply(reply), kind);
      assert.ok(OUTCOME_COPY[kind].label);
    });
  }
});

describe('money', () => {
  test('a numeric value is shown in rupees only when the answer states that amount with ₹', () => {
    assert.deepEqual(displayValue(PAYOUT), { kind: 'inr', text: '₹23,500' });
    assert.deepEqual(displayValue({ ...PAYOUT, answer: 'There are 23500 parts.' }), { kind: 'number', text: '23,500' });
    assert.deepEqual(displayValue({ ...PAYOUT, value: 3, answer: 'You have 3 claims.' }), { kind: 'number', text: '3' });
  });

  test('uses Indian digit grouping and keeps paise only when present', () => {
    assert.equal(formatINR(123500), '₹1,23,500');
    assert.equal(formatINR(10000000), '₹1,00,00,000');
    assert.equal(formatINR(35970.5), '₹35,970.50');
    assert.deepEqual(displayValue({ answer: 'LaneSure pays ₹1,23,500.', value: 123500, sources: ['database: claims'], refused: false }), { kind: 'inr', text: '₹1,23,500' });
  });

  test('reads every ₹ amount in the answer, without the punctuation after it', () => {
    assert.deepEqual(rupeeAmountsIn(PAYOUT.answer), [23500, 21500, 5500, 1000, 2500]);
    assert.deepEqual(rupeeAmountsIn('Paid ₹ 10,000, then ₹2,500.50.'), [10000, 2500.5]);
  });

  test('splitting the answer for emphasis never changes its text', () => {
    for (const r of [PAYOUT, REFUSED, NOT_FOUND, CLARIFY, { ...PAYOUT, answer: '₹5 at the start, ₹6 at the end ₹7' }]) {
      const parts = answerSegments(r.answer);
      assert.equal(parts.map((p) => p.text).join(''), r.answer);
      for (const p of parts.filter((x) => x.amount)) assert.match(p.text, /^₹\s?\d[\d,]*(?:\.\d+)?$/);
      for (const p of parts.filter((x) => x.amount)) assert.doesNotMatch(p.text, /,$/);
    }
  });

  test('record IDs are kept whole for display without changing the text', () => {
    const text = 'Is claim CL-26-9999902 for CU-99901 flagged? Ask ST-902, not CL-26-99.';
    const parts = idSegments(text);
    assert.equal(parts.map((p) => p.text).join(''), text);
    assert.deepEqual(parts.filter((p) => p.id).map((p) => p.text), ['CL-26-9999902', 'CU-99901', 'ST-902']);
    for (const r of [PAYOUT, REFUSED, NOT_FOUND, CLARIFY]) assert.equal(idSegments(r.answer).map((p) => p.text).join(''), r.answer);
    assert.deepEqual(idSegments(''), []);
  });

  test('non-numeric values are shown exactly as returned; null and not_found show none', () => {
    assert.deepEqual(displayValue({ ...SURVEYED, value: '50%' }), { kind: 'text', text: '50%' });
    assert.deepEqual(displayValue({ ...SURVEYED, value: '***********0001' }), { kind: 'text', text: '***********0001' });
    assert.equal(displayValue(NOT_FOUND).kind, 'none');
    assert.equal(displayValue(CLARIFY).kind, 'none');
  });
});

describe('sources', () => {
  test('a document source splits into the file and the locator it names', () => {
    assert.deepEqual(parseSource('SYN-W3_Policy_Wording_v3.pdf, clause C8'),
      { kind: 'document', file: 'SYN-W3_Policy_Wording_v3.pdf', locator: 'clause C8', raw: 'SYN-W3_Policy_Wording_v3.pdf, clause C8' });
    assert.deepEqual(parseSource('SYN-RT_Rates.xlsx, sheet Depreciation, row 4'),
      { kind: 'document', file: 'SYN-RT_Rates.xlsx', locator: 'sheet Depreciation, row 4', raw: 'SYN-RT_Rates.xlsx, sheet Depreciation, row 4' });
    const bare = parseSource('SYN-FAQ.md');
    assert.equal(bare.locator, null);
    assert.equal(sourceIsSpecific(bare), false);
  });

  test('a database source lists its tables', () => {
    assert.deepEqual(parseSource('database: claims, claim_items, policies'), { kind: 'database', tables: ['claims', 'claim_items', 'policies'], raw: 'database: claims, claim_items, policies' });
    assert.deepEqual(parseSource('database'), { kind: 'database', tables: [], raw: 'database' });
  });

  test('anything else is kept verbatim, and no source ever becomes a link', () => {
    assert.deepEqual(parseSource('Claims Desk SOP section 4'), { kind: 'other', raw: 'Claims Desk SOP section 4' });
    for (const s of [...PAYOUT.sources, 'SYN-FAQ.md', 'database', 'Claims Desk SOP section 4']) {
      assert.doesNotMatch(JSON.stringify(parseSource(s)), /https?:|file:|\/\//);
    }
  });
});

describe('grounding checks', () => {
  test('a cited payout passes every check', () => {
    const checks = groundingChecks(PAYOUT);
    assert.equal(checks.length, 3);
    assert.ok(checks.every((c) => c.status === 'pass'));
    assert.match(checks[1].text, /₹23,500/);
  });

  test('a value is "stated" only as a whole word: no is not found in not', () => {
    const [, stated] = groundingChecks(SURVEYED);
    assert.equal(stated.status, 'warn');
    assert.equal(groundingChecks({ ...SURVEYED, answer: 'No. It has not been surveyed.' })[1].status, 'pass');
    assert.equal(groundingChecks({ ...SURVEYED, value: '50%', answer: 'Depreciation is 50% here.' })[1].status, 'pass');
  });

  test('a refusal is checked for carrying nothing, and shows no value check', () => {
    const checks = groundingChecks(REFUSED);
    assert.deepEqual(checks.map((c) => c.status), ['pass', 'pass']);
    assert.match(checks[1].text, /no value and no sources/);
  });

  test('a value without sources, or a vague source, is flagged', () => {
    assert.ok(groundingChecks({ answer: 'Yes.', value: 'yes', sources: [], refused: false }).some((c) => c.status === 'warn' && /No source/.test(c.text)));
    assert.ok(groundingChecks({ ...PAYOUT, sources: ['SYN-FAQ.md', 'database: claims'] }).some((c) => c.status === 'warn' && /1 of 2/.test(c.text)));
  });
});

test('every canned reply in the voice fixtures renders without error', () => {
  const raw = JSON.parse(readFileSync(fileURLToPath(new URL('../fixtures/speech_scripts.json', import.meta.url)), 'utf8'));
  const bodies = raw.cases.flatMap((c) => c.replies.map((r) => r.body)).filter((b) => b && validateAskResponse(b).ok);
  assert.ok(bodies.length >= 8);
  for (const b of bodies) {
    const kind = classifyReply(b);
    assert.ok(OUTCOME_COPY[kind]);
    assert.equal(answerSegments(b.answer).map((p) => p.text).join(''), b.answer);
    assert.ok(groundingChecks(b).length >= 2);
    if (kind === 'refused') assert.equal(displayValue(b).kind, 'none');
  }
});

test('case context is the claim the question names, never a lookup', () => {
  assert.deepEqual(claimsNamed('How much on cl-26-9999901 and CL-26-9999901 or CL-26-9999902?'), ['CL-26-9999901', 'CL-26-9999902']);
  assert.deepEqual(claimsNamed('What is the status of my claim?'), []);
  assert.deepEqual(claimsNamed(null), []);
});
