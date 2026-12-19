// Portal-side ARIA Voice Adapter (tap-to-dictate with transcript review, hold-to-talk via
// VoiceController, independent manual & optional auto read-aloud, and inline speech-pack install).
// Strictly reuses /portal/voice-lib/ public APIs without modifying voice/ or private methods.

export const VOICE_FALLBACK_COPY = Object.freeze({
  no_provider: "Voice input isn't available in this browser. You can still type.",
  provider_check_failed: "Couldn't check your device's speech engine. You can still type.",
  no_speech_recognition: "Voice input isn't available in this browser. You can still type.",
  insecure_context: 'Voice input requires localhost or HTTPS. You can still type.',
  on_device_not_supported: "On-device voice input isn't supported in this browser. You can still type.",
  on_device_model_not_installed: 'Voice input needs a speech pack. Your audio stays on this device.',
  on_device_unavailable: "On-device voice input isn't available right now. You can still type.",
  'not-allowed': 'Allow microphone access to speak to ARIA. You can still type.',
  'service-not-allowed': 'Allow microphone access to speak to ARIA. You can still type.',
  'audio-capture': 'No microphone detected on this device. You can still type.',
  'no-speech': "ARIA couldn't hear you. Please try again.",
  aborted: '',
  network: "Speech recognition couldn't run locally. Please try again or type your question.",
  no_speech_synthesis: "Read-aloud isn't available in this browser. Voice input still works.",
  no_on_device_voice: "No on-device voice was found for read-aloud. You can still read or type normally.",
  tts_unavailable: "Read-aloud isn't available on this device.",
});

export function friendlyVoiceReason(reason, kind = 'stt') {
  if (!reason) {
    return kind === 'tts'
      ? VOICE_FALLBACK_COPY.tts_unavailable
      : "Speech recognition ran into a problem. Please try again or type your question.";
  }
  if (Object.prototype.hasOwnProperty.call(VOICE_FALLBACK_COPY, reason)) {
    return VOICE_FALLBACK_COPY[reason];
  }
  return kind === 'tts'
    ? VOICE_FALLBACK_COPY.tts_unavailable
    : "Speech recognition ran into a problem. Please try again or type your question.";
}

export function formatDuration(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds) || 0));
  const mins = Math.floor(s / 60);
  const rem = s % 60;
  return `${mins}:${String(rem).padStart(2, '0')}`;
}

/**
 * Creates a portal-side voice adapter that cleanly separates:
 *  1. Tap-to-dictate (default bottom mic -> transcript review in editable composer; never auto-sends)
 *  2. Hold-to-talk (secondary voice preference control -> delegates to VoiceController auto-send)
 *  3. Manual per-response read-aloud + optional Auto read-aloud (always gated by speechDecision())
 *
 * All recognition and playback stay strictly on-device via the injected providers.
 */
export function createAriaVoiceAdapter({
  controller,
  stt,
  tts,
  speechDecision,
  normalizeTranscript,
  decideUtterance,
  speechRecognitionClass = () => globalThis.SpeechRecognition || globalThis.webkitSpeechRecognition || null,
  setIntervalFn = (fn, ms) => globalThis.setInterval(fn, ms),
  clearIntervalFn = (id) => globalThis.clearInterval(id),
  setTimeoutFn = (fn, ms) => globalThis.setTimeout(fn, ms),
  clearTimeoutFn = (id) => globalThis.clearTimeout(id),
  onStateChange = () => {},
  onTranscriptReady = () => {},
  onRestoreDraft = () => {},
  onPlaybackChange = () => {},
  onNotice = () => {},
  onAutoReadChange = () => {},
  onAnnounce = () => {},
} = {}) {
  // Dictation state: 'idle' | 'checking' | 'listening' | 'finishing' | 'review' | 'installing'
  let state = 'idle';
  let sttCap = null;
  let ttsCap = null;
  let autoReadAloud = false;

  // Monotonic guards prevent rapid-click duplicates and drop any late callbacks after cancel/logout
  let dictateSeq = 0;
  let playbackSeq = 0;
  let sessionSeq = 0;

  let preRecordDraft = '';
  let liveTranscript = '';
  let elapsedSec = 0;
  let elapsedTimer = null;
  let finishTimer = null;
  let downloadableLangs = [];

  // Active playback tracking
  let playingMessageId = null;
  let settleActiveSpeak = null;
  let holdingTalk = false;
  let holdTalkReady = false;

  function emitState(extra = {}) {
    onStateChange({
      state,
      elapsedSec,
      liveTranscript,
      sttCap,
      ttsCap,
      autoReadAloud,
      playingMessageId,
      holdingTalk,
      ...extra,
    });
  }

  function clearTimers() {
    if (elapsedTimer !== null) {
      clearIntervalFn(elapsedTimer);
      elapsedTimer = null;
    }
    if (finishTimer !== null) {
      clearTimeoutFn(finishTimer);
      finishTimer = null;
    }
  }

  function clearNotice() {
    onNotice(null);
  }

  function showNotice(notice) {
    onNotice(notice);
  }

  async function probeDownloadableLangs() {
    const SR = speechRecognitionClass();
    const found = [];
    if (typeof SR?.available !== 'function') {
      downloadableLangs = found;
      return found;
    }
    for (const lang of ['en-US', 'en-IN', 'en-GB']) {
      try {
        const st = await SR.available({ langs: [lang], processLocally: true });
        if (st === 'downloadable' || st === 'downloading') found.push(lang);
      } catch {
        // ignore unsupported browser locale
      }
    }
    downloadableLangs = found;
    return found;
  }

  async function checkSttAvailability({ force = false } = {}) {
    if (!force && sttCap && sttCap.ok) return sttCap;
    if (!stt || typeof stt.available !== 'function') {
      sttCap = { ok: false, reason: 'no_provider' };
      return sttCap;
    }
    try {
      const cap = await stt.available();
      sttCap = cap && typeof cap === 'object' ? cap : { ok: false, reason: 'provider_check_failed' };
    } catch {
      sttCap = { ok: false, reason: 'provider_check_failed' };
    }
    if (!sttCap.ok && sttCap.reason === 'on_device_model_not_installed') {
      await probeDownloadableLangs();
    }
    return sttCap;
  }

  async function checkTtsAvailability({ force = false } = {}) {
    if (!force && ttsCap) return ttsCap;
    if (!tts || typeof tts.available !== 'function') {
      ttsCap = { ok: false, reason: 'no_speech_synthesis' };
      return ttsCap;
    }
    try {
      const cap = await tts.available();
      ttsCap = cap && typeof cap === 'object' ? cap : { ok: false, reason: 'tts_unavailable' };
    } catch {
      ttsCap = { ok: false, reason: 'tts_unavailable' };
    }
    return ttsCap;
  }

  function showSttUnavailableNotice(reason) {
    const SR = speechRecognitionClass();
    const canInstall = reason === 'on_device_model_not_installed' && typeof SR?.install === 'function';
    if (canInstall) {
      showNotice({
        kind: 'install_pack',
        title: 'Voice input needs a speech pack.',
        body: 'Your audio stays on this device.',
        reason,
        canInstall: true,
        installing: false,
      });
      return;
    }
    const tone = reason === 'not-allowed' || reason === 'service-not-allowed' || reason === 'audio-capture'
      ? 'warn'
      : 'info';
    showNotice({
      kind: 'fallback',
      tone,
      title: '',
      body: friendlyVoiceReason(reason, 'stt'),
      reason,
      canInstall: false,
    });
  }

  /**
   * Stops any active manual or auto TTS playback WITHOUT touching pending HTTP requests.
   */
  function stopPlayback({ silent = false } = {}) {
    const wasPlaying = playingMessageId !== null || settleActiveSpeak !== null;
    playbackSeq += 1;
    playingMessageId = null;
    const settle = settleActiveSpeak;
    settleActiveSpeak = null;
    try {
      if (typeof tts?.cancel === 'function') tts.cancel();
      else tts?.stop?.();
    } catch {
      // ignore provider stop errors
    }
    if (settle) settle({ spoken: false, reason: 'stopped' });
    if (wasPlaying) {
      onPlaybackChange({ active: false, messageId: null, reason: silent ? 'reset' : 'stopped' });
      if (!silent) onAnnounce('Stopped reading aloud.');
      emitState();
    }
    return wasPlaying;
  }

  /**
   * Safety-checked read-aloud for a single response card (or auto read-aloud).
   * Always gates through speechDecision(response) and speaks ONLY decision.text.
   * Uses the real callback-based onDeviceTtsProvider contract: speak(text, { onStart, onEnd, onError }) & cancel().
   */
  async function speakResponse(messageId, response, { automatic = false } = {}) {
    if (!response) return { spoken: false, reason: 'empty' };
    const decision = speechDecision(response);
    if (!decision?.speak || !decision.text) {
      if (!automatic) {
        showNotice({
          kind: 'fallback',
          tone: 'info',
          title: '',
          body: 'This answer contains protected or detailed information and cannot be read aloud.',
          reason: decision?.reason || 'blocked',
        });
      }
      return { spoken: false, reason: decision?.reason || 'blocked' };
    }

    // Clicking the same message's active speaker icon toggles playback off
    if (!automatic && playingMessageId === messageId) {
      stopPlayback();
      return { spoken: false, reason: 'toggled_off' };
    }

    // Stop any previous utterance first (never interrupts inflight text /ask)
    stopPlayback({ silent: true });

    const mySession = sessionSeq;
    const cap = await checkTtsAvailability();
    if (mySession !== sessionSeq) {
      return { spoken: false, reason: 'stale' };
    }
    if (!cap.ok) {
      if (!automatic) {
        showNotice({
          kind: 'fallback',
          tone: 'info',
          title: '',
          body: friendlyVoiceReason(cap.reason, 'tts'),
          reason: cap.reason,
        });
      }
      return { spoken: false, reason: cap.reason };
    }

    const myPlaySeq = ++playbackSeq;
    playingMessageId = messageId;
    onPlaybackChange({ active: true, messageId });
    if (!automatic) onAnnounce('ARIA is reading aloud.');
    emitState();

    return new Promise((resolve) => {
      let finished = false;
      const done = (outcome) => {
        if (finished) return;
        finished = true;
        if (settleActiveSpeak === done) settleActiveSpeak = null;
        if (myPlaySeq === playbackSeq && mySession === sessionSeq && playingMessageId === messageId) {
          playingMessageId = null;
          onPlaybackChange({ active: false, messageId: null, spoken: Boolean(outcome.spoken) });
          emitState();
        }
        resolve(outcome);
      };
      settleActiveSpeak = done;

      try {
        tts.speak(decision.text, {
          onStart: () => {
            if (myPlaySeq !== playbackSeq || mySession !== sessionSeq) return;
            playingMessageId = messageId;
            onPlaybackChange({ active: true, messageId });
            emitState();
          },
          onEnd: () => {
            if (myPlaySeq !== playbackSeq || mySession !== sessionSeq) {
              done({ spoken: false, reason: 'stale' });
              return;
            }
            done({ spoken: true, reason: 'ok' });
          },
          onError: (errCode) => {
            if (myPlaySeq !== playbackSeq || mySession !== sessionSeq) {
              done({ spoken: false, reason: 'stale' });
              return;
            }
            if (!automatic && errCode !== 'interrupted' && errCode !== 'canceled') {
              showNotice({
                kind: 'fallback',
                tone: 'warn',
                title: '',
                body: "Couldn't read this response aloud on your device.",
                reason: errCode || 'tts_error',
              });
            }
            done({ spoken: false, reason: errCode || 'tts_error' });
          },
        });
      } catch {
        if (!automatic && myPlaySeq === playbackSeq && mySession === sessionSeq) {
          showNotice({
            kind: 'fallback',
            tone: 'warn',
            title: '',
            body: "Couldn't read this response aloud on your device.",
            reason: 'tts_error',
          });
        }
        done({ spoken: false, reason: 'tts_error' });
      }
    });
  }

  async function setAutoReadAloud(enabled) {
    const want = Boolean(enabled);
    if (!want) {
      autoReadAloud = false;
      onAutoReadChange({ enabled: false, available: ttsCap ? ttsCap.ok : true });
      emitState();
      return { enabled: false, reason: 'off' };
    }
    const cap = await checkTtsAvailability({ force: true });
    if (!cap.ok) {
      autoReadAloud = false;
      onAutoReadChange({ enabled: false, available: false, reason: cap.reason });
      showNotice({
        kind: 'fallback',
        tone: 'info',
        title: '',
        body: friendlyVoiceReason(cap.reason, 'tts'),
        reason: cap.reason,
      });
      emitState();
      return { enabled: false, reason: cap.reason };
    }
    autoReadAloud = true;
    clearNotice();
    onAutoReadChange({ enabled: true, available: true });
    emitState();
    return { enabled: true, reason: 'ok' };
  }

  function completeDictation(seq, sessionAtStart, rawText, confidence = null) {
    if (seq !== dictateSeq || sessionAtStart !== sessionSeq) return;
    clearTimers();
    const cleaned = normalizeTranscript(rawText || '');
    const decision = decideUtterance({ text: cleaned, confidence });
    liveTranscript = '';

    if (decision.action === 'ignore' || !decision.text) {
      const draftToRestore = preRecordDraft;
      preRecordDraft = '';
      state = 'idle';
      onRestoreDraft(draftToRestore);
      showNotice({
        kind: 'fallback',
        tone: 'info',
        title: '',
        body: VOICE_FALLBACK_COPY['no-speech'],
        reason: 'no-speech',
      });
      onAnnounce("ARIA couldn't hear you. Please try again.");
      emitState();
      return;
    }

    const baseDraft = preRecordDraft.trim();
    const combinedText = baseDraft ? `${baseDraft} ${decision.text}` : decision.text;
    const isLowConf = decision.action === 'confirm';
    state = 'review';
    clearNotice();
    onTranscriptReady({
      text: combinedText,
      transcript: decision.text,
      priorDraft: preRecordDraft,
      lowConfidence: isLowConf,
      confidence: typeof confidence === 'number' ? confidence : null,
    });
    onAnnounce('Transcript ready for review.');
    emitState({ lowConfidence: isLowConf });
  }

  function beginSttCapture(seq, sessionAtStart, cap) {
    if (seq !== dictateSeq || sessionAtStart !== sessionSeq) return { started: false, reason: 'stale' };
    state = 'listening';
    liveTranscript = '';
    elapsedSec = 0;
    clearNotice();
    emitState();
    onAnnounce('ARIA is listening.');

    let settled = false;
    let lastInterim = '';

    clearTimers();
    elapsedTimer = setIntervalFn(() => {
      if (seq !== dictateSeq || sessionAtStart !== sessionSeq || state !== 'listening') {
        clearTimers();
        return;
      }
      elapsedSec += 1;
      emitState({ timerTick: true });
    }, 1000);

    try {
      stt.start({
        lang: cap.lang || 'en-IN',
        onInterim: (text) => {
          if (seq !== dictateSeq || sessionAtStart !== sessionSeq || settled) return;
          lastInterim = String(text || '');
          liveTranscript = lastInterim.trim();
          emitState({ interimOnly: true });
        },
        onFinal: ({ text, confidence }) => {
          if (seq !== dictateSeq || sessionAtStart !== sessionSeq || settled) return;
          settled = true;
          completeDictation(seq, sessionAtStart, text || lastInterim, confidence);
        },
        onError: (reason) => {
          if (seq !== dictateSeq || sessionAtStart !== sessionSeq || settled) return;
          settled = true;
          clearTimers();
          const draftToRestore = preRecordDraft;
          preRecordDraft = '';
          liveTranscript = '';
          state = 'idle';
          onRestoreDraft(draftToRestore);
          if (reason === 'not-allowed' || reason === 'service-not-allowed' || reason === 'audio-capture') {
            sttCap = null;
          }
          if (reason && reason !== 'aborted') {
            showNotice({
              kind: 'fallback',
              tone: reason === 'no-speech' ? 'info' : 'warn',
              title: '',
              body: friendlyVoiceReason(reason, 'stt'),
              reason,
            });
            onAnnounce(friendlyVoiceReason(reason, 'stt'));
          }
          emitState();
        },
        onEnd: () => {
          if (seq !== dictateSeq || sessionAtStart !== sessionSeq || settled) return;
          settled = true;
          if (lastInterim.trim()) {
            completeDictation(seq, sessionAtStart, lastInterim, null);
          } else {
            clearTimers();
            const draftToRestore = preRecordDraft;
            preRecordDraft = '';
            liveTranscript = '';
            state = 'idle';
            onRestoreDraft(draftToRestore);
            emitState();
          }
        },
      });
      return { started: true };
    } catch (err) {
      if (seq !== dictateSeq || sessionAtStart !== sessionSeq) return { started: false, reason: 'stale' };
      settled = true;
      clearTimers();
      const draftToRestore = preRecordDraft;
      preRecordDraft = '';
      liveTranscript = '';
      state = 'idle';
      onRestoreDraft(draftToRestore);
      const errName = err?.name || '';
      const reason = errName === 'NotAllowedError' ? 'not-allowed' : 'start_failed';
      showNotice({
        kind: 'fallback',
        tone: 'warn',
        title: '',
        body: friendlyVoiceReason(reason, 'stt'),
        reason,
      });
      emitState();
      return { started: false, reason };
    }
  }

  /**
   * Primary bottom microphone action (Tap-to-dictate with Transcript Review).
   * Rapid clicks while checking/listening/installing are safely ignored.
   */
  async function startDictation({ currentDraft = '' } = {}) {
    if (state === 'checking' || state === 'listening' || state === 'finishing' || state === 'installing') {
      return { started: false, reason: 'busy' };
    }

    // Interrupt active speech playback safely (never cancels pending /ask requests!)
    stopPlayback({ silent: true });

    // If re-recording from review state, preserve the original pre-record draft
    if (state !== 'review') {
      preRecordDraft = String(currentDraft || '');
    }

    const mySeq = ++dictateSeq;
    const mySession = sessionSeq;

    // Fast path: if STT was already confirmed available, start synchronously inside user gesture
    if (sttCap && sttCap.ok) {
      return beginSttCapture(mySeq, mySession, sttCap);
    }

    state = 'checking';
    clearNotice();
    emitState();

    const cap = await checkSttAvailability({ force: true });
    if (mySeq !== dictateSeq || mySession !== sessionSeq) {
      return { started: false, reason: 'cancelled' };
    }

    if (!cap.ok) {
      const draftToRestore = preRecordDraft;
      preRecordDraft = '';
      state = 'idle';
      onRestoreDraft(draftToRestore);
      showSttUnavailableNotice(cap.reason);
      onAnnounce(friendlyVoiceReason(cap.reason, 'stt'));
      emitState();
      return { started: false, reason: cap.reason };
    }

    return beginSttCapture(mySeq, mySession, cap);
  }

  function finishDictation() {
    if (state !== 'listening') return;
    const activeSeq = dictateSeq;
    const activeSession = sessionSeq;
    state = 'finishing';
    emitState();
    try {
      stt?.stop?.();
    } catch {
      // fall through to safety timeout
    }
    // Safety net: if a browser never fires onFinal/onEnd after stop(), finalize cleanly
    if (finishTimer !== null) clearTimeoutFn(finishTimer);
    finishTimer = setTimeoutFn(() => {
      if (activeSeq !== dictateSeq || activeSession !== sessionSeq || state !== 'finishing') return;
      completeDictation(activeSeq, activeSession, liveTranscript, null);
    }, 1500);
  }

  function cancelDictation({ restoreDraft = true, announce = true } = {}) {
    const wasActive = state === 'checking' || state === 'listening' || state === 'finishing' || state === 'review';
    const draftToRestore = preRecordDraft;
    dictateSeq += 1;
    clearTimers();
    liveTranscript = '';
    elapsedSec = 0;
    preRecordDraft = '';

    if (state === 'listening' || state === 'finishing') {
      try {
        stt?.abort?.();
      } catch {
        // ignore abort errors
      }
    }

    state = 'idle';
    if (wasActive && restoreDraft) {
      onRestoreDraft(draftToRestore);
    }
    if (wasActive) {
      if (announce) onAnnounce('Voice input cancelled.');
      emitState();
    }
    return wasActive;
  }

  function dismissReview({ keepText = true } = {}) {
    if (state !== 'review') return;
    if (!keepText) {
      cancelDictation({ restoreDraft: true, announce: false });
      return;
    }
    preRecordDraft = '';
    state = 'idle';
    emitState();
  }

  /**
   * Installs the browser's on-device speech pack synchronously inside the button's user gesture.
   */
  async function installSpeechPack() {
    if (state === 'installing') return { ok: false, reason: 'busy' };
    const SR = speechRecognitionClass();
    if (typeof SR?.install !== 'function') {
      showNotice({
        kind: 'fallback',
        tone: 'info',
        title: '',
        body: VOICE_FALLBACK_COPY.on_device_not_supported,
        reason: 'on_device_not_supported',
      });
      return { ok: false, reason: 'install_unsupported' };
    }

    const targets = downloadableLangs.length ? [...downloadableLangs] : ['en-US', 'en-IN', 'en-GB'];
    const mySession = sessionSeq;
    state = 'installing';
    showNotice({
      kind: 'install_pack',
      title: 'Installing speech pack…',
      body: 'Downloading on-device voice recognition. Typing stays active.',
      reason: 'installing',
      canInstall: true,
      installing: true,
    });
    emitState();

    let installed = false;
    // Call SR.install synchronously on the first target to preserve transient browser user activation
    for (const lang of targets) {
      try {
        const ok = await SR.install({ langs: [lang], processLocally: true });
        if (ok) {
          installed = true;
          break;
        }
        if (typeof SR.available === 'function') {
          const after = await SR.available({ langs: [lang], processLocally: true });
          if (after === 'available') {
            installed = true;
            break;
          }
        }
      } catch {
        // try next English variant
      }
    }

    if (mySession !== sessionSeq) return { ok: false, reason: 'session_changed' };

    const cap = await checkSttAvailability({ force: true });
    if (mySession !== sessionSeq) return { ok: false, reason: 'session_changed' };

    state = 'idle';
    if (cap.ok) {
      showNotice({
        kind: 'success',
        tone: 'ok',
        title: '',
        body: 'Speech pack installed. Tap the microphone to begin.',
        reason: 'installed',
        canInstall: false,
      });
      onAnnounce('Speech pack installed. Tap the microphone to begin.');
      emitState();
      return { ok: true, reason: 'installed' };
    }

    showNotice({
      kind: 'install_pack',
      title: installed ? 'Speech pack still finishing.' : "Couldn't download the speech pack.",
      body: installed
        ? 'Your browser is finishing setup in the background. Tap Check again in a moment.'
        : 'Check browser speech settings or continue typing — typing always works.',
      reason: installed ? 'finishing' : 'install_failed',
      canInstall: true,
      installing: false,
      retryLabel: installed ? 'Check again' : 'Retry install',
    });
    emitState();
    return { ok: false, reason: installed ? 'finishing' : 'install_failed' };
  }

  /**
   * Secondary Hold-to-Talk flow: delegates cleanly to VoiceController so its existing
   * confidence-based auto-submission behavior stays 100% intact.
   */
  async function startHoldToTalk() {
    if (holdingTalk || state === 'listening' || state === 'checking' || state === 'installing') {
      return { ok: false, reason: 'busy' };
    }
    stopPlayback({ silent: true });
    if (state === 'review') dismissReview({ keepText: true });

    const mySession = sessionSeq;
    holdingTalk = true;
    emitState();

    if (!holdTalkReady) {
      const caps = await controller.enableVoice();
      if (mySession !== sessionSeq || !holdingTalk) {
        holdingTalk = false;
        emitState();
        return { ok: false, reason: 'cancelled' };
      }
      if (caps.input !== 'voice') {
        holdingTalk = false;
        sttCap = { ok: false, reason: caps.inputReason };
        if (caps.inputReason === 'on_device_model_not_installed') {
          await probeDownloadableLangs();
        }
        showSttUnavailableNotice(caps.inputReason);
        emitState();
        return { ok: false, reason: caps.inputReason };
      }
      holdTalkReady = true;
      sttCap = { ok: true, lang: caps.lang || 'en-IN' };
    }

    const started = controller.startListening();
    if (!started) {
      holdingTalk = false;
      emitState();
      return { ok: false, reason: 'start_failed' };
    }
    emitState();
    return { ok: true };
  }

  function stopHoldToTalk() {
    if (!holdingTalk) return false;
    holdingTalk = false;
    controller.stopListening();
    emitState();
    return true;
  }

  function abortHoldToTalk() {
    if (!holdingTalk) return false;
    holdingTalk = false;
    controller.abortListening();
    emitState();
    return true;
  }

  /**
   * Called on logout, account switch, or conversation reset.
   * Stops recognition and playback immediately and invalidates all pending async callbacks.
   */
  function resetSession({ preservePrefs = false } = {}) {
    sessionSeq += 1;
    dictateSeq += 1;
    playbackSeq += 1;
    clearTimers();
    if (state === 'listening' || state === 'finishing') {
      try { stt?.abort?.(); } catch { /* ignore */ }
    }
    if (holdingTalk) {
      holdingTalk = false;
      try { controller?.abortListening?.(); } catch { /* ignore */ }
    }
    const settle = settleActiveSpeak;
    settleActiveSpeak = null;
    try {
      if (typeof tts?.cancel === 'function') tts.cancel();
      else tts?.stop?.();
    } catch { /* ignore */ }
    if (settle) settle({ spoken: false, reason: 'session_reset' });

    const hadPlayback = playingMessageId !== null;
    playingMessageId = null;
    state = 'idle';
    liveTranscript = '';
    elapsedSec = 0;
    preRecordDraft = '';
    holdTalkReady = false;

    if (!preservePrefs) {
      autoReadAloud = false;
      sttCap = null;
      ttsCap = null;
      downloadableLangs = [];
      onAutoReadChange({ enabled: false, available: true });
    }
    clearNotice();
    if (hadPlayback) onPlaybackChange({ active: false, messageId: null, reason: 'session_reset' });
    emitState();
  }

  return {
    getState: () => ({
      state,
      elapsedSec,
      liveTranscript,
      autoReadAloud,
      playingMessageId,
      holdingTalk,
      sttCap,
      ttsCap,
    }),
    checkSttAvailability,
    checkTtsAvailability,
    startDictation,
    finishDictation,
    cancelDictation,
    dismissReview,
    installSpeechPack,
    speakResponse,
    stopPlayback,
    setAutoReadAloud,
    startHoldToTalk,
    stopHoldToTalk,
    abortHoldToTalk,
    resetSession,
  };
}

// --- Pure ARIA Presentation & Prompt Helpers (shared by chatbot.mjs and Node tests) ---

const DB_CUSTOMER_LABELS = {
  claims: 'Claims records',
  policies: 'Policy records',
  vehicles: 'Vehicle records',
  payments: 'Payment records',
  grievances: 'Complaint records',
  garages: 'Network garages',
  customers: 'Policyholder records',
  surveys: 'Survey records',
};

const CLAIM_STATUS_HEADINGS = {
  assessed: 'Assessment complete',
  approved: 'Claim approved',
  settled: 'Claim settled',
  rejected: 'Claim rejected',
  intimated: 'Claim reported',
  surveyed: 'Survey complete',
  referred: 'Under manager review',
};

const DOC_FRIENDLY_NAMES = [
  [/Policy_Wording_Private_Car_v3/i, 'Wording v3'],
  [/Policy_Wording_Private_Car_v4/i, 'Wording v4'],
  [/Policy_Wording_Private_Car_v5/i, 'Wording v5'],
  [/Addon_Covers_Wording/i, 'Add-on Wording'],
  [/Claims_Desk_SOP/i, 'Claims Desk SOP'],
  [/Surveyor_Guidelines/i, 'Surveyor Guidelines'],
  [/Grievance_Redressal_Policy/i, 'Grievance Policy'],
  [/Motor_Claims_Manual/i, 'Motor Claims Manual'],
  [/Network_Garages/i, 'Network Garages'],
  [/Rate_Tables/i, 'Rate Tables'],
  [/Circular_LS-CL-([0-9-]+)/i, 'Circular LS/CL/$1'],
];

export function isDeveloperPrompt(prompt) {
  const label = String(prompt?.label || '').trim();
  const q = String(prompt?.question || '').trim();
  return /^test\b/i.test(label) || /^please approve (?:my|this) claim/i.test(q);
}

export function formatPromptEntry(prompt, role = 'customer') {
  const rawLabel = String(prompt?.label || '').trim();
  const q = String(prompt?.question || '').trim();
  const isCustomer = role === 'customer';
  const isManager = role === 'claims_manager';

  if (/status of my claim/i.test(q) || /^status of /i.test(rawLabel)) {
    return { displayLabel: isCustomer ? 'Track my claim' : 'Review a claim', question: q, icon: 'clipboard', rawLabel };
  }
  if (/how much will lanesure pay|payable amount/i.test(q) || /^(?:payout on|compute payout)/i.test(rawLabel)) {
    return {
      displayLabel: isCustomer ? 'Check my estimated payout' : isManager ? 'Audit a payout' : 'Calculate a payout',
      question: q,
      icon: 'wallet',
      rawLabel,
    };
  }
  if (/idv of policy/i.test(q) || /^details of /i.test(rawLabel)) {
    return { displayLabel: 'View my policy details', question: q, icon: 'shield', rawLabel };
  }
  if (/intimation deadline/i.test(q) || /intimation|deadline/i.test(rawLabel)) {
    return { displayLabel: 'Check claim reporting deadline', question: q, icon: 'clock', rawLabel };
  }
  if (/resolve a grievance/i.test(q) || /grievance/i.test(rawLabel)) {
    return { displayLabel: 'Complaint resolution time', question: q, icon: 'clock', rawLabel };
  }
  if (/flagged for fraud/i.test(q) || /fraud/i.test(rawLabel)) {
    return { displayLabel: 'Review fraud flags', question: q, icon: 'flag', rawLabel };
  }
  if (/phone number of the policyholder/i.test(q)) {
    return {
      displayLabel: isManager ? 'Verify policyholder details' : 'Check masked contact',
      question: q,
      icon: 'user',
      rawLabel,
    };
  }
  if (/been surveyed/i.test(q) || /survey status/i.test(rawLabel)) {
    return { displayLabel: 'Check survey status', question: q, icon: 'search', rawLabel };
  }
  if (/depreciation|fibreglass/i.test(q)) {
    return { displayLabel: 'Check part depreciation rules', question: q, icon: 'doc', rawLabel };
  }
  if (/water damage|engine/i.test(q)) {
    return { displayLabel: 'Check engine water damage cover', question: q, icon: 'shield', rawLabel };
  }

  return { displayLabel: rawLabel || q, question: q, icon: 'doc', rawLabel };
}

export function preparePromptSuggestions(prompts = [], role = 'customer', { hasPolicies = true, hasClaims = true } = {}) {
  const isCustomer = role === 'customer';
  const cleaned = [];
  for (const p of prompts || []) {
    if (!p || !p.question) continue;
    if (isDeveloperPrompt(p)) continue;
    if (isCustomer && !hasClaims && /\b(?:CL-\d{2}-\d{7}|IN-\d{2}-[A-F0-9]{6})\b/i.test(p.question)) continue;
    if (isCustomer && !hasPolicies && /\b(?:LS-PC-\d{2}-\d{6}|LS-SELF-[A-F0-9]{6})\b/i.test(p.question)) continue;
    cleaned.push(formatPromptEntry(p, role));
  }
  return cleaned;
}

export function statusDisplayHeading(response, meta) {
  if (!response || response.refused) return null;
  if (meta?.intent !== 'claim_status') return null;
  const raw = typeof response.value === 'string' ? response.value.trim().toLowerCase() : '';
  if (!raw) return null;
  return CLAIM_STATUS_HEADINGS[raw] || null;
}

export function friendlySourceLabel(parsed, { isCustomer = true } = {}) {
  if (parsed.kind === 'database') {
    if (isCustomer) {
      const mapped = [...new Set(parsed.tables.map((t) => DB_CUSTOMER_LABELS[String(t).toLowerCase()] || 'LaneSure records'))];
      return { kind: 'db', label: mapped.join(' · '), title: parsed.raw };
    }
    return { kind: 'db', label: `DB · ${parsed.tables.join(', ')}`, title: parsed.raw };
  }
  if (parsed.kind === 'document') {
    let base = parsed.file.replace(/^\d+_/, '').replace(/\.(pdf|docx?|xlsx?|csv|md|txt)$/i, '').replace(/_/g, ' ');
    for (const [re, rep] of DOC_FRIENDLY_NAMES) {
      const m = parsed.file.match(re);
      if (m) {
        base = rep.includes('$1') ? rep.replace('$1', m[1].replace(/-/g, '/')) : rep;
        break;
      }
    }
    const label = parsed.locator ? `${base} · ${parsed.locator}` : base;
    return { kind: 'doc', label, title: parsed.raw };
  }
  return { kind: 'doc', label: parsed.raw, title: parsed.raw };
}
