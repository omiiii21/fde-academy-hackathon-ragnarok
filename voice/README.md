# Voice adapter (optional)

An optional voice front end for the claims desk, built for the D9 "voice in and out" demo. It is an adapter over the same read-only `POST /ask` the text assistant uses. It does not change `/ask`, import its code or decide anything itself.

```mermaid
flowchart LR
    M([Mic]) --> S["On-device speech-to-text<br/>(browser, processLocally)"]
    S -- "interim captions<br/>(shown, never sent)" --> UI["Voice page"]
    S -- "final transcript" --> G{"Confident?"}
    G -- "no / unknown" --> T["Text box: user checks, presses Send"]
    G -- yes --> P
    K([Keyboard]) --> T --> P["POST /voice/ask<br/>(loopback server)"]
    P -- "question, user, conversation_id only" --> A["Existing POST /ask<br/>planner → authorize → handbooks<br/>→ deterministic math → citations"]
    A -- "answer, value, sources, refused" --> C{"Contract check"}
    C -- valid --> UI2["Answer, value and sources on screen"]
    UI2 --> V{"Speech guard"}
    V -- ok --> TTS["On-device voice reads the answer verbatim"]
    V -- "contact details, credential-like, too long" --> X["On screen only"]
```

## What it guarantees, and where that is enforced

| Guarantee | How | Tested in |
|---|---|---|
| Audio never leaves the device | Speech-to-text runs only through the Web Speech API with `processLocally = true` (Chrome 139+). A browser without that attribute, or without an installed on-device language pack, is reported as unavailable and the mic stays off. The page never calls the language-pack install method, `getUserMedia` or `MediaRecorder`. Text-to-speech uses only voices with `localService === true`. | `tests/providers.test.mjs`, `tests/static_policy.test.mjs` |
| Nothing is recorded, stored or uploaded | No storage APIs, beacons, sockets or third-party URLs in the page. The server's CSP is `connect-src 'self'`, and it accepts only the JSON question, never audio. It logs no question text, IDs or replies. | `tests/static_policy.test.mjs`, `tests/test_server.py` |
| Only finalized utterances are sent | Interim captions are displayed only. A final transcript is sent on its own only when its confidence is at least 0.6. Low or unknown confidence puts it in the text box for the user to check. | `tests/voice_core.test.mjs`, fixtures `uncertain-*` |
| Same `/ask`, same authorization | The page posts to `/voice/ask` on its own loopback server. That server forwards exactly `question`, `user` and `conversation_id` to the configured `/ask`, which must be on loopback; proxies and redirects are refused. Planner, authorization, evidence, arithmetic and citations stay in `/ask`. | `tests/test_server.py` |
| The answer is never generated or altered | The reply must pass the `/ask` contract, otherwise it is neither shown nor spoken. The spoken text is the reply's `answer`, verbatim, or nothing. Value and sources stay on screen. Errors are shown, never spoken. | `tests/voice_core.test.mjs`, `tests/test_server.py` |
| No restricted fields read aloud | Answers containing unmasked phone numbers, e-mail addresses or credential-like strings are shown but not read aloud (for example, a manager's contact lookup). Masked values may be read. | `tests/voice_core.test.mjs`, fixture `manager-contact-details-shown-not-spoken` |
| Interrupting stops playback and drops stale replies | Pressing talk, typing a new question, Stop, Esc or changing the caller stops the voice and aborts the pending request. A reply for a cancelled or superseded turn is dropped, never shown or spoken, even if it arrives late. | `tests/voice_core.test.mjs`, fixtures `barge-in-*`, `stop-*` |
| Voice is opt-in, with an explicit text-only fallback | The page starts text-only. "Turn on voice" (a click, which the browser needs for the mic and audio) checks each direction separately and states the reason for anything unavailable: voice in and out, voice in only, voice out only, or text only. Typing always works. | `tests/voice_core.test.mjs`, fixtures `unavailable-*`, `mic-permission-denied-*` |

**Duplex:** the page is half-duplex push-to-talk. The mic is off while an answer is read, and pressing talk stops the voice first. This is the recommended mode for the demo. Full duplex (talking over the voice with an open mic) is **not supported, tested or claimed**. The controller has an interim-caption barge-in hook covered by a unit test, but the page doesn't run an open mic.

## Run it

```bash
pip install -r app/requirements.txt
python app/app.py                                   # the claims desk: http://127.0.0.1:8000/ask
python voice/server.py                              # in a second terminal: http://127.0.0.1:8010
# or: python voice/server.py --ask-url http://127.0.0.1:8000/ask --port 8010
```

Open `http://127.0.0.1:8010` in Chrome 139 or later and press **Turn on voice (on-device only)**. If the page says the mic is off because no on-device model is installed, it stays typed-only; the page will not download one. Hold **Hold to talk**, speak, release. Use the preset synthetic callers or enter a caller as the `/ask` contract describes.

For the D9 recording, keep the answer card (with its **Sources** list) in frame while the answer is read.

## Tests and harness (offline)

```bash
node --test "voice/tests/*.test.mjs"                # 94 tests: core, providers, static policy, every fixture
pip install -r voice/requirements-dev.txt
python -m pytest voice/tests                        # 55 tests: server pass-through, contract, loopback, headers
node voice/harness.mjs                              # 15 synthetic speech scripts, canned /ask replies
node voice/harness.mjs --ask-url http://127.0.0.1:8010/voice/ask   # live: same scripts through a running /ask
```

Node 20 or later. The fixtures (`fixtures/speech_scripts.json`) contain no audio. Each one scripts what a recognizer would report (interim captions, then a final transcript with a confidence) and what `/ask` replies. The callers and claims are the fake records from the `/ask` synthetic world (`CU-999xx`, `ST-90x`, `CL-26-99999xx`); a test fails if a non-synthetic ID, address or source name appears. The live harness mode accepts only loopback URLs and runs only the cases marked `live`; cancellation and error-injection cases need canned timing.

## How this stacks on the `/ask` PR (#2)

No file overlaps: everything is under `voice/`. It works with whichever `/ask` is running. PR #2's handbook service is the intended backend; it was checked by serving PR #2's `AskService` over its synthetic world on loopback, with this adapter in front: `node voice/harness.mjs --ask-url …` gave 11/11 live cases, including the cited payouts, refusals, clarification and the contact-details speech guard. The starter `/ask` on `main` also satisfies the contract, but it never refuses and returns no value.

## Limits

- Real microphone and speaker audio were not tested end to end. In an embedded Chromium browser the capability check reported no on-device English recognizer (so the mic stayed off, with that reason shown) and found a local system voice. A typed send in that browser was not completed.
- On-device recognition depends on the browser: Chrome 139+ with an installed language pack (`en-US` is the most likely; `en-IN` may be missing). Other browsers fall back to typed input. The adapter relies on the browser honouring `processLocally`; it cannot inspect the browser's internals.
- Some recognizers report no confidence, which sends every utterance to the check-and-Send step. Hinglish recognition quality with English models is untested with real speech.
- Claim, customer and staff IDs said with spaces are joined (`CL 26 999 9901` → `CL-26-9999901`); IDs spoken as words ("nine nine…") are not, so the user fixes them in the text box.
- The speech guard is pattern-based. It can withhold speech unnecessarily or miss an unusual format; withholding never changes what is shown.
- The caller comes from the request body, exactly as in `/ask`; this is not authentication.
- The voice reads `₹`, masked asterisks and clause labels however the device's engine pronounces them.
