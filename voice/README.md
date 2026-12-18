# Claims desk page (voice optional)

The demo front end for the LaneSure claims desk. One page asks the same read-only `POST /ask` the text assistant uses, shows the single outcome it returned, the exact sources it cited, and a short account of how that answer was grounded. Voice is an optional half-duplex push-to-talk layer on the same page.

It is plain ES modules and CSS served by a small loopback adapter (`server.py`): no framework, no build step, no web fonts, no new dependencies. The page does not change `/ask`, import its code or decide anything itself.

```mermaid
flowchart LR
    K([Keyboard]) --> Q["Question box"]
    M([Mic, push-to-talk]) --> S["On-device speech-to-text<br/>(browser, processLocally)"]
    S -- "interim captions<br/>(shown, never sent)" --> UI["Claims desk page"]
    S -- "final transcript" --> G{"Confident?"}
    G -- "no / unknown" --> Q
    G -- yes --> P
    Q -- Enter --> P["POST /voice/ask<br/>(loopback adapter)"]
    P -- "question, user, conversation_id only" --> A["POST /ask<br/>planner → authorize → handbooks<br/>→ deterministic math → citations"]
    A -- "answer, value, sources, refused" --> C{"Contract check"}
    C -- valid --> R["Outcome, answer, cited sources<br/>and grounding checks on screen"]
    R --> V{"Speech guard"}
    V -- ok --> TTS["On-device voice reads the answer verbatim"]
    V -- "contact details, credential-like, too long" --> X["On screen only"]
```

## Rehearse it on synthetic data (one command)

```bash
pip install -r app/requirements.txt     # once: fastapi, uvicorn and the /ask app's own packages
python voice/demo.py                     # page: http://127.0.0.1:8010   (Ctrl+C stops everything)
```

`demo.py` starts the real `/ask` app (`create_app` and `AskService` from `app/service.py`) on `127.0.0.1:8011` over the synthetic world in `eval/app/fixtures/synthetic_world.json`, with the rules planner only, and puts the page in front of it on `127.0.0.1:8010`. It reads nothing under `data/`, makes no network or model call, opens a throwaway SQLite file read-only and deletes it on exit. It refuses any host other than loopback. The masthead says **Synthetic data**.

A three-minute run in desktop Chrome:

1. **Persona** `Customer · CU-99901`. Under *Try as this persona*, pick *How much will LaneSure pay on my claim CL-26-9999901?*. It fills the box; press **Enter**. Expect **Cited result**, ₹23,500, and four numbered citations. Press citation 1: the matching source opens and takes focus in the Evidence panel.
2. Same persona, *What is the status of claim CL-26-9999902?*: **Refused**, nothing disclosed, no case or source shown.
3. `Customer · CU-99905`, the payout prompt: **Not found**. The supporting circular is unverified, so `/ask` will not pay on it.
4. `Customer · CU-99903`, *What is the status of my claim?*: **Needs one detail** (two claims; it asks which). The cursor stays in the box.
5. `ST-903 claiming claims manager` (under *Test callers*), the fraud-flag prompt: **Refused**, because the staff register does not give this ID that role.
6. Optional voice: press **Turn on voice**. If the page reports on-device recognition, hold **Hold to talk** (or hold Space on it), ask a prompt aloud and release; the answer is read aloud and **Esc** stops it. If it reports no on-device engine, carry on typing: that message is the expected fallback.

Keys: `/` jumps to the question, **Enter** asks, **Esc** stops a pending request or the voice.

To point the page at another `/ask` on this machine instead, for example the app on its real data:

```bash
ASK_MODEL_PLANNER=off python -m uvicorn app:app --app-dir app --host 127.0.0.1 --port 8000
python voice/server.py                   # second terminal: page on http://127.0.0.1:8010, /ask at :8000
```

`ASK_MODEL_PLANNER=off` overrides `app/.env`, so no paid model is called; `--host 127.0.0.1` keeps it off the network (`python app/app.py` binds all interfaces). Against any `/ask` other than `demo.py`'s, the masthead reads **Local /ask** and the demo personas are only a convenience: choose *Type a caller ID…* to send another caller.

## What the page shows

The page has one composition: the caller and case on top, one question box, the result under it, and an Evidence panel beside it (below it on a phone).

| `/ask` reply | Shown as |
|---|---|
| `sources` non-empty, not refused | **Cited result**: the value (₹ only when the answer text states that rupee amount), the answer verbatim with amounts emphasized, and numbered citations that open the matching source |
| `refused: true` | **Refused**, *nothing disclosed*: the answer text only, no value, no case, no sources |
| `value: "not_found"` | **Not found**: not in trusted records, or unverified |
| a question back, no value | **Needs one detail** |
| a value with no sources | **Uncited: treat as unverified** |
| no value, no sources | **No figure** |
| still waiting | **Checking…** with seconds elapsed; Esc or Stop cancels, and a late reply is dropped |
| adapter or `/ask` failure, invalid reply | an alert naming the problem, nothing spoken, and **Ask again** |

**Evidence panel.** Each source string is split into the document and locator it already names (or the database tables it lists) and shown as written. The page never builds a link, opens a file or fills in a missing source. The panel also lists the checks a judge can verify against the reply: the four contract fields are present; a refusal carries no value or sources; the value appears word for word in the answer; every source names a clause or tables; a value without sources is flagged. The request as sent (`question`, `user`, `conversation_id`) is shown alongside.

**Personas.** A persona is the request's `user` field, exactly as the `/ask` contract defines it. The page says so next to the picker. It is not a sign-in, there is no actor picker in any deployed service (only this loopback adapter serves the page), and the synthetic IDs (`CU-999xx`, `ST-90x`, `CL-26-99999xx`) exist only in the synthetic world. The case shown is the claim ID the question names, read from the question as asked, and cleared on a refusal.

**Look.** Ink, ivory and one signal orange from the deck, Georgia for figures and headings, the system sans for everything else. Light and dark follow the system setting; motion is one rule drawn under the outcome and stops under reduced motion. Text contrast is at least 4.5:1 in both themes. Below 960 px the Evidence panel moves under the result; at 390 px nothing scrolls sideways.

## What it guarantees, and where that is enforced

| Guarantee | How | Tested in |
|---|---|---|
| Audio never leaves the device | Speech-to-text runs only through the Web Speech API with `processLocally = true` (Chrome 139+). A browser without that attribute, or without an installed on-device language pack, is reported as unavailable and the mic stays off. The page never calls the language-pack install method, `getUserMedia` or `MediaRecorder`. Text-to-speech uses only voices with `localService === true`. | `tests/providers.test.mjs`, `tests/static_policy.test.mjs` |
| Nothing is recorded, stored or uploaded | No storage APIs, beacons, sockets or third-party URLs in the page. The server's CSP is `default-src 'none'` with only same-origin scripts, styles, images and `connect-src 'self'`, and it accepts only the JSON question, never audio. It logs no question text, IDs or replies. | `tests/static_policy.test.mjs`, `tests/test_server.py` |
| Only finalized utterances are sent | Interim captions are displayed only. A final transcript is sent on its own only when its confidence is at least 0.6. Low or unknown confidence puts it in the question box for the user to check and press Enter. | `tests/voice_core.test.mjs`, fixtures `uncertain-*` |
| Same `/ask`, same authorization | The page posts to `/voice/ask` on its own loopback server. That server forwards exactly `question`, `user` and `conversation_id` to the configured `/ask`, which must be on loopback; proxies and redirects are refused. Planner, authorization, evidence, arithmetic and citations stay in `/ask`. | `tests/test_server.py`, `tests/test_demo.py` |
| The answer is never generated or altered | The reply must pass the `/ask` contract, otherwise it is neither shown nor spoken. The answer is shown and spoken verbatim. The page formats only a number the answer already states in rupees, and makes no citation link. Errors are shown, never spoken. | `tests/desk_view.test.mjs`, `tests/voice_core.test.mjs`, `tests/test_server.py` |
| No restricted fields read aloud | Answers containing unmasked phone numbers, e-mail addresses or credential-like strings are shown but not read aloud. Masked values may be read. | `tests/voice_core.test.mjs`, fixture `manager-contact-details-shown-not-spoken` |
| Interrupting stops playback and drops stale replies | Pressing talk, sending a new question, Stop, Esc or changing the caller stops the voice and aborts the pending request. A reply for a cancelled or superseded turn is dropped, never shown or spoken. | `tests/voice_core.test.mjs`, fixtures `barge-in-*`, `stop-*` |
| Voice is opt-in, with an explicit typed fallback | The page starts typed-only. **Turn on voice** (a click, which the browser needs for the mic and audio) checks each direction separately and states the reason for anything unavailable. Typing always works. | `tests/voice_core.test.mjs`, fixtures `unavailable-*`, `mic-permission-denied-*` |
| Synthetic by default | `demo.py` builds `/ask` from synthetic fixtures only; the page labels itself synthetic only when that launcher says so, and every demo persona prompt gives the outcome it is listed with. | `tests/test_demo.py`, `tests/desk_view.test.mjs` |

**Duplex:** half-duplex push-to-talk only. The mic is off while an answer is read, and pressing talk stops the voice first. Full duplex (talking over the voice with an open mic) is **not supported, tested or claimed**.

## Tests and harness (offline)

```bash
node --test "voice/tests/*.test.mjs"                # 119 tests: view model, core, providers, static policy, fixtures
pip install -r voice/requirements-dev.txt
python -m pytest voice/tests                        # 71 tests: adapter, contract, loopback, headers, synthetic demo
node voice/harness.mjs                              # 15 synthetic speech scripts, canned /ask replies
python voice/demo.py &                              # then, live through the page's own proxy:
node voice/harness.mjs --ask-url http://127.0.0.1:8010/voice/ask   # 11 live cases
```

Node 20 or later. The fixtures contain no audio and only synthetic callers, claims and sources; a test fails if a non-synthetic ID, address or source name appears.

## Limits

- Real microphone and speaker audio were not tested end to end. The push-to-talk flow was exercised in headless Chrome with injected stand-in engines (hold, caption, release, send, read aloud, Esc); headless Chrome itself reported no installed on-device recognizer and a local system voice, so a typed question was answered and read aloud there.
- On-device recognition needs Chrome 139+ with an installed language pack (`en-US` most likely; `en-IN` may be missing). The page never downloads one. Other browsers fall back to typing. The adapter relies on the browser honouring `processLocally`; it cannot inspect the browser's internals.
- Some recognizers report no confidence, which sends every utterance to the check-and-Enter step. Hinglish recognition quality with English models is untested with real speech.
- Claim, customer and staff IDs said with spaces are joined (`CL 26 999 9901` → `CL-26-9999901`); IDs spoken as words are not, so the user fixes them in the box.
- The speech guard is pattern-based. It can withhold speech unnecessarily or miss an unusual format; withholding never changes what is shown.
- The caller comes from the request body, exactly as in `/ask`. This is not authentication, and the page does not claim it is.
- `/ask` returns no payout breakdown field, so the page shows none; the answer text is the breakdown, verbatim.
- The voice reads `₹`, masked asterisks and clause labels however the device's engine pronounces them.
