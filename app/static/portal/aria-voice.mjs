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
  randomFn = () => Math.random(),
  liveSilenceMs = 1950,
  liveHandoffMs = 380,
  liveCooldownMs = 580,
  liveJitterMs = 160,
  liveBlockedPauseMs = 1600,
  onStateChange = () => {},
  onTranscriptReady = () => {},
  onRestoreDraft = () => {},
  onPlaybackChange = () => {},
  onNotice = () => {},
  onAutoReadChange = () => {},
  onAnnounce = () => {},
  onLiveSubmit = null,
  hasHumanOffer = () => false,
  onLiveTone = () => {},
  onLiveEnergy = () => {},
  onLiveReveal = () => {},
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
  let liveSeq = 0;
  let liveTurnSeq = 0;

  let preRecordDraft = '';
  let liveTranscript = '';
  let elapsedSec = 0;
  let elapsedTimer = null;
  let finishTimer = null;
  let downloadableLangs = [];

  // Live conversational voice flow state:
  // 'off' | 'connecting' | 'listening' | 'confirming' | 'thinking' | 'speaking' | 'cooldown' | 'paused'
  let livePhase = 'off';
  let liveCaption = '';
  let liveSubtext = '';
  let livePendingConfirm = '';
  let liveTurns = 0;
  let liveConsecutiveSilent = 0;
  let liveSilenceTimer = null;
  let liveHandoffTimer = null;
  let liveCooldownTimer = null;
  let liveSpeakingMessageId = null;

  // Active playback tracking
  let playingMessageId = null;
  let settleActiveSpeak = null;
  let holdingTalk = false;
  let holdTalkReady = false;

  function jitteredMs(baseMs, spreadMs = liveJitterMs) {
    const r = Number(randomFn());
    const offset = (Number.isFinite(r) ? r - 0.5 : 0) * spreadMs;
    return Math.max(80, Math.round(baseMs + offset));
  }

  function clearLiveTimers() {
    if (liveSilenceTimer !== null) {
      clearTimeoutFn(liveSilenceTimer);
      liveSilenceTimer = null;
    }
    if (liveHandoffTimer !== null) {
      clearTimeoutFn(liveHandoffTimer);
      liveHandoffTimer = null;
    }
    if (liveCooldownTimer !== null) {
      clearTimeoutFn(liveCooldownTimer);
      liveCooldownTimer = null;
    }
  }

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
      liveActive: livePhase !== 'off',
      livePhase,
      liveCaption,
      liveSubtext,
      livePendingConfirm,
      liveTurns,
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
  async function speakResponse(messageId, response, { automatic = false, onPlaybackStart = null } = {}) {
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
        let startNotified = false;
        tts.speak(decision.text, {
          onStart: () => {
            if (myPlaySeq !== playbackSeq || mySession !== sessionSeq) return;
            playingMessageId = messageId;
            onPlaybackChange({ active: true, messageId });
            if (!startNotified) {
              startNotified = true;
              try { onPlaybackStart?.(decision.text); } catch { /* ignore */ }
            }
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
    if (livePhase !== 'off') {
      stopLiveConversation({ announce: false, silent: true });
    }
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
    if (livePhase !== 'off') {
      stopLiveConversation({ announce: false, silent: true });
    }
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

  // --- Live Conversational Voice Flow (hands-free listening -> auto-send -> spoken reply -> callback) ---

  function scheduleLiveListenCallback(myLiveSeq, mySession, delayMs, subtext = 'Your turn…') {
    clearLiveTimers();
    if (myLiveSeq !== liveSeq || mySession !== sessionSeq || livePhase === 'off' || livePhase === 'paused') return;
    livePhase = 'cooldown';
    liveCaption = '';
    liveSubtext = subtext;
    emitState();
    liveCooldownTimer = setTimeoutFn(() => {
      liveCooldownTimer = null;
      if (myLiveSeq !== liveSeq || mySession !== sessionSeq || livePhase !== 'cooldown') return;
      beginLiveListeningTurn(myLiveSeq, mySession);
    }, delayMs);
  }

  function dispatchLiveUtterance(myLiveSeq, mySession, text) {
    const clean = String(text || '').trim();
    if (!clean || myLiveSeq !== liveSeq || mySession !== sessionSeq || livePhase === 'off') return;
    clearLiveTimers();
    liveConsecutiveSilent = 0;
    livePendingConfirm = '';
    liveTranscript = '';
    liveCaption = clean;
    liveSubtext = 'ARIA is verifying the evidence…';
    livePhase = 'thinking';
    liveTurns += 1;
    emitState();
    onAnnounce('ARIA is verifying the evidence.');
    if (typeof onLiveSubmit === 'function') {
      onLiveSubmit(clean);
    } else if (controller && typeof controller.submitTyped === 'function') {
      controller.submitTyped(clean);
    }
  }

  const FILLER_ONLY_RE = /^(?:uh+|um+|uhh+|er+|erm+|ah+|hmm+|oh|well|wait|hey|aria)[\s,!?.]*$/i;
  const SHORT_REPLY_RE = /^(?:no|nope|ok|okay)[\s,!?.]*$/i;
  const DANGLING_END_RE = /\b(?:of|the|a|an|my|your|our|their|to|for|about|in|on|with|and|or|that|which|from|at|by|is|are|was|were|do|does|did|can|could|would|will|uh+|um+|er+|erm+)$/i;

  function isIncompleteSpokenFragment(text) {
    const clean = String(text || '').replace(/[.!?,;:]+$/g, '').trim();
    if (!clean) return false;
    const words = clean.split(/\s+/);
    return words.length <= 8 && DANGLING_END_RE.test(clean);
  }

  function handleLiveUtteranceResult(myLiveSeq, myTurnSeq, mySession, rawText, confidence = null) {
    if (myLiveSeq !== liveSeq || myTurnSeq !== liveTurnSeq || mySession !== sessionSeq) return;
    clearLiveTimers();
    const cleaned = normalizeTranscript(rawText || '');
    const decision = decideUtterance({ text: cleaned, confidence });
    liveTranscript = '';

    if (decision.action === 'ignore' || !decision.text || FILLER_ONLY_RE.test(decision.text)
        || (SHORT_REPLY_RE.test(decision.text) && !hasHumanOffer())) {
      liveConsecutiveSilent += 1;
      if (liveConsecutiveSilent <= 2) {
        scheduleLiveListenCallback(
          myLiveSeq,
          mySession,
          jitteredMs(liveCooldownMs + 140),
          "Still listening… ask whenever you're ready",
        );
      } else {
        livePhase = 'paused';
        liveCaption = '';
        liveSubtext = 'Paused while quiet — tap Resume to keep talking.';
        onAnnounce('Live voice paused after silence.');
        emitState();
      }
      return;
    }

    liveConsecutiveSilent = 0;

    // Catch obviously cut-off dangling fragments (e.g. "Uh, can you tell me the list of")
    // before sending a broken half-sentence to the backend.
    if (isIncompleteSpokenFragment(decision.text)) {
      livePhase = 'confirming';
      livePendingConfirm = decision.text;
      liveCaption = decision.text;
      liveSubtext = 'Sounds cut off — finish typing, tap Re-speak, or Send.';
      onLiveTone('confirm');
      onAnnounce('That sounded cut off. Please finish or re-speak your question.');
      emitState();
      return;
    }

    // Genuine low confidence (0 < c < minConfidence) or over-length: pause for one-tap confirm/edit.
    // Note: Chrome's on-device SODA recognizer often emits confidence=0 ('confidence_unknown') even on
    // accurate speech; in hands-free Live Voice we let unknown-confidence utterances flow naturally.
    if (decision.action === 'confirm' && decision.reason !== 'confidence_unknown') {
      livePhase = 'confirming';
      livePendingConfirm = decision.text;
      liveCaption = decision.text;
      liveSubtext = 'Low confidence — tap Send or re-speak.';
      onLiveTone('confirm');
      onAnnounce('Please confirm what ARIA heard before sending.');
      emitState();
      return;
    }

    // Confident turn: brief organic handoff beat so the user sees what ARIA heard, then auto-send
    livePhase = 'confirming';
    livePendingConfirm = '';
    liveCaption = decision.text;
    liveSubtext = 'Sending…';
    onLiveTone('captured');
    emitState();

    const handoffDelay = jitteredMs(liveHandoffMs, Math.min(liveJitterMs, 100));
    liveHandoffTimer = setTimeoutFn(() => {
      liveHandoffTimer = null;
      dispatchLiveUtterance(myLiveSeq, mySession, decision.text);
    }, handoffDelay);
  }

  function beginLiveListeningTurn(myLiveSeq, mySession, { retryCount = 0 } = {}) {
    if (myLiveSeq !== liveSeq || mySession !== sessionSeq || livePhase === 'off' || livePhase === 'paused') {
      return { started: false, reason: 'stale' };
    }
    if (!sttCap || !sttCap.ok) {
      livePhase = 'off';
      showSttUnavailableNotice(sttCap?.reason || 'on_device_unavailable');
      emitState();
      return { started: false, reason: sttCap?.reason || 'on_device_unavailable' };
    }

    clearLiveTimers();
    stopPlayback({ silent: true });
    const myTurnSeq = ++liveTurnSeq;
    livePhase = 'listening';
    liveTranscript = '';
    liveCaption = '';
    livePendingConfirm = '';
    liveSubtext = liveTurns === 0
      ? 'Speak naturally — ARIA replies automatically'
      : 'Listening for your follow-up…';
    clearNotice();
    if (retryCount === 0) onLiveTone('listen');
    emitState();
    onAnnounce('ARIA is listening.');

    let settled = false;
    let lastInterim = '';

    const scheduleHardwareRetryOrPause = (pauseMessage) => {
      if (retryCount < 1 && myLiveSeq === liveSeq && mySession === sessionSeq && livePhase !== 'off' && livePhase !== 'paused') {
        livePhase = 'cooldown';
        liveCaption = '';
        liveSubtext = 'Reconnecting microphone…';
        emitState();
        liveCooldownTimer = setTimeoutFn(() => {
          liveCooldownTimer = null;
          if (myLiveSeq !== liveSeq || mySession !== sessionSeq || livePhase !== 'cooldown') return;
          beginLiveListeningTurn(myLiveSeq, mySession, { retryCount: retryCount + 1 });
        }, 220);
        return;
      }
      livePhase = 'paused';
      liveCaption = '';
      liveSubtext = pauseMessage;
      emitState();
    };

    const armSilenceFinalize = () => {
      if (liveSilenceTimer !== null) clearTimeoutFn(liveSilenceTimer);
      liveSilenceTimer = setTimeoutFn(() => {
        liveSilenceTimer = null;
        if (settled || myLiveSeq !== liveSeq || myTurnSeq !== liveTurnSeq || mySession !== sessionSeq) return;
        if (!lastInterim.trim()) return;
        try {
          stt?.stop?.();
        } catch {
          // fall through to safety finalization
        }
        // Fallback safety net if browser does not emit onFinal/onEnd promptly after stop()
        liveHandoffTimer = setTimeoutFn(() => {
          liveHandoffTimer = null;
          if (settled || myLiveSeq !== liveSeq || myTurnSeq !== liveTurnSeq || mySession !== sessionSeq) return;
          settled = true;
          handleLiveUtteranceResult(myLiveSeq, myTurnSeq, mySession, lastInterim, 0.88);
        }, 900);
      }, jitteredMs(liveSilenceMs));
    };

    try {
      stt.start({
        lang: sttCap.lang || 'en-IN',
        onInterim: (text) => {
          if (settled || myLiveSeq !== liveSeq || myTurnSeq !== liveTurnSeq || mySession !== sessionSeq) return;
          const next = String(text || '');
          const delta = Math.abs(next.length - lastInterim.length);
          lastInterim = next;
          liveTranscript = next.trim();
          liveCaption = liveTranscript;
          onLiveEnergy(Math.min(1, 0.38 + Math.min(delta, 16) * 0.04));
          armSilenceFinalize();
          emitState({ interimOnly: true });
        },
        onFinal: ({ text, confidence }) => {
          if (settled || myLiveSeq !== liveSeq || myTurnSeq !== liveTurnSeq || mySession !== sessionSeq) return;
          settled = true;
          handleLiveUtteranceResult(myLiveSeq, myTurnSeq, mySession, text || lastInterim, confidence);
        },
        onError: (reason) => {
          if (settled || myLiveSeq !== liveSeq || myTurnSeq !== liveTurnSeq || mySession !== sessionSeq) return;
          settled = true;
          clearLiveTimers();
          if (reason === 'aborted') {
            // Intentional aborts already incremented liveTurnSeq; reaching here means the browser
            // aborted an active capture (e.g. hardware release overlap after End -> Live).
            scheduleHardwareRetryOrPause('Microphone interrupted — tap Resume to speak.');
            return;
          }
          if (reason === 'no-speech') {
            handleLiveUtteranceResult(myLiveSeq, myTurnSeq, mySession, lastInterim, null);
            return;
          }
          if (reason === 'not-allowed' || reason === 'service-not-allowed' || reason === 'audio-capture') {
            sttCap = null;
            livePhase = 'off';
            liveCaption = '';
            liveSubtext = '';
            showSttUnavailableNotice(reason);
            onAnnounce(friendlyVoiceReason(reason, 'stt'));
            emitState();
            return;
          }
          livePhase = 'paused';
          liveCaption = '';
          liveSubtext = friendlyVoiceReason(reason, 'stt');
          onAnnounce(liveSubtext);
          emitState();
        },
        onEnd: () => {
          if (settled || myLiveSeq !== liveSeq || myTurnSeq !== liveTurnSeq || mySession !== sessionSeq) return;
          settled = true;
          handleLiveUtteranceResult(myLiveSeq, myTurnSeq, mySession, lastInterim, lastInterim.trim() ? 0.88 : null);
        },
      });
      return { started: true };
    } catch (err) {
      if (myLiveSeq !== liveSeq || myTurnSeq !== liveTurnSeq || mySession !== sessionSeq) {
        return { started: false, reason: 'stale' };
      }
      settled = true;
      clearLiveTimers();
      const errName = err?.name || '';
      if (errName === 'NotAllowedError') {
        sttCap = null;
        livePhase = 'off';
        showSttUnavailableNotice('not-allowed');
        emitState();
        return { started: false, reason: 'not-allowed' };
      }
      scheduleHardwareRetryOrPause('Tap Resume to speak your next question.');
      return { started: false, reason: 'retry_or_paused' };
    }
  }

  async function startLiveConversation() {
    if (
      livePhase === 'connecting'
      || livePhase === 'listening'
      || livePhase === 'thinking'
      || livePhase === 'preparing'
      || livePhase === 'speaking'
    ) {
      return { started: false, reason: 'busy' };
    }
    if (state === 'listening' || state === 'finishing' || state === 'review') {
      cancelDictation({ restoreDraft: false, announce: false });
    }
    if (holdingTalk) abortHoldToTalk();
    stopPlayback({ silent: true });

    const myLiveSeq = ++liveSeq;
    const mySession = sessionSeq;
    liveTurns = 0;
    liveConsecutiveSilent = 0;
    livePendingConfirm = '';
    liveCaption = '';
    livePhase = 'connecting';
    clearNotice();

    // Fast path: STT already verified -> probe TTS in background and start STT synchronously inside user gesture
    if (sttCap && sttCap.ok) {
      if (!ttsCap) checkTtsAvailability();
      return beginLiveListeningTurn(myLiveSeq, mySession);
    }

    liveSubtext = 'Checking on-device voice…';
    emitState();

    const [cap] = await Promise.all([
      checkSttAvailability({ force: true }),
      checkTtsAvailability({ force: true }),
    ]);

    if (myLiveSeq !== liveSeq || mySession !== sessionSeq || livePhase === 'off' || livePhase === 'paused') {
      return { started: false, reason: 'cancelled' };
    }
    if (!cap.ok) {
      livePhase = 'off';
      liveSubtext = '';
      showSttUnavailableNotice(cap.reason);
      onAnnounce(friendlyVoiceReason(cap.reason, 'stt'));
      emitState();
      return { started: false, reason: cap.reason };
    }
    return beginLiveListeningTurn(myLiveSeq, mySession);
  }

  function stopLiveConversation({ announce = true, silent = false } = {}) {
    const wasActive = livePhase !== 'off';
    liveSeq += 1;
    liveTurnSeq += 1;
    clearLiveTimers();
    if (livePhase === 'listening') {
      try { stt?.abort?.(); } catch { /* ignore */ }
    }
    if (livePhase === 'speaking' || livePhase === 'preparing' || liveSpeakingMessageId !== null) {
      liveSpeakingMessageId = null;
      stopPlayback({ silent: true });
    }
    livePhase = 'off';
    liveCaption = '';
    liveSubtext = '';
    livePendingConfirm = '';
    liveTranscript = '';
    liveConsecutiveSilent = 0;
    if (wasActive) {
      if (!silent) onLiveTone('end');
      if (announce) onAnnounce('Live voice conversation ended.');
      emitState();
    }
    return wasActive;
  }

  function pauseLiveConversation() {
    if (livePhase === 'off' || livePhase === 'paused') return false;
    liveSeq += 1;
    liveTurnSeq += 1;
    clearLiveTimers();
    if (livePhase === 'listening') {
      try { stt?.abort?.(); } catch { /* ignore */ }
    }
    if (livePhase === 'speaking' || livePhase === 'preparing' || liveSpeakingMessageId !== null) {
      liveSpeakingMessageId = null;
      stopPlayback({ silent: true });
    }
    livePhase = 'paused';
    liveCaption = '';
    livePendingConfirm = '';
    liveSubtext = 'Voice paused — tap Resume whenever you are ready.';
    onLiveTone('end');
    onAnnounce('Live voice paused.');
    emitState();
    return true;
  }

  function resumeLiveConversation() {
    if (livePhase === 'off') return startLiveConversation();
    if (livePhase !== 'paused' && livePhase !== 'confirming') return { started: false, reason: 'not_paused' };
    liveConsecutiveSilent = 0;
    livePhase = 'cooldown';
    return beginLiveListeningTurn(liveSeq, sessionSeq);
  }

  /**
   * Barge-in / Interruption: immediately stops ARIA speaking (or thinking/cooldown) and listens.
   */
  function interruptLiveSpeaking() {
    if (livePhase === 'off') return false;
    const myLiveSeq = liveSeq;
    const mySession = sessionSeq;
    clearLiveTimers();
    if (livePhase === 'speaking' || livePhase === 'preparing') {
      liveSpeakingMessageId = null;
      livePhase = 'cooldown';
      stopPlayback({ silent: true });
      beginLiveListeningTurn(myLiveSeq, mySession);
      return true;
    }
    if (livePhase === 'thinking') {
      livePhase = 'cooldown';
      controller?.interrupt?.('live_barge_in');
      beginLiveListeningTurn(myLiveSeq, mySession);
      return true;
    }
    if (livePhase === 'cooldown' || livePhase === 'paused' || livePhase === 'confirming') {
      livePhase = 'cooldown';
      beginLiveListeningTurn(myLiveSeq, mySession);
      return true;
    }
    return false;
  }

  function sendLiveNow() {
    if (livePhase === 'confirming' && (livePendingConfirm || liveCaption)) {
      dispatchLiveUtterance(liveSeq, sessionSeq, livePendingConfirm || liveCaption);
      return true;
    }
    if (livePhase === 'listening' && liveTranscript.trim()) {
      const text = liveTranscript.trim();
      liveTurnSeq += 1;
      clearLiveTimers();
      try { stt?.abort?.(); } catch { /* ignore */ }
      dispatchLiveUtterance(liveSeq, sessionSeq, text);
      return true;
    }
    return false;
  }

  function confirmLiveTranscript(editedText) {
    if (livePhase !== 'confirming') return false;
    const clean = normalizeTranscript(editedText ?? livePendingConfirm);
    if (!clean) {
      resumeLiveConversation();
      return false;
    }
    dispatchLiveUtterance(liveSeq, sessionSeq, clean);
    return true;
  }

  /**
   * Called by chatbot.mjs when an authenticated /api/portal/ask response arrives during Live Voice.
   * Holds back displaying ARIA's reply text until audio is actually about to begin playing (onStart),
   * so the user never sees text spoiled before ARIA starts speaking.
   */
  async function handleLiveAnswer(messageId, response) {
    if (livePhase !== 'thinking') return { handled: false, reason: 'not_thinking' };
    const myLiveSeq = liveSeq;
    const mySession = sessionSeq;
    const decision = speechDecision(response);

    if (!decision?.speak || !decision.text) {
      try { onLiveReveal({ messageId, response, spoken: false, reason: decision?.reason || 'blocked' }); } catch { /* ignore */ }
      livePhase = 'cooldown';
      liveCaption = '';
      liveSubtext = 'Shown in chat (protected or detailed reply). Listening next…';
      emitState();
      liveCooldownTimer = setTimeoutFn(() => {
        liveCooldownTimer = null;
        if (myLiveSeq !== liveSeq || mySession !== sessionSeq || livePhase !== 'cooldown') return;
        beginLiveListeningTurn(myLiveSeq, mySession);
      }, jitteredMs(liveBlockedPauseMs));
      return { handled: true, spoken: false, reason: decision?.reason || 'blocked' };
    }

    const cap = await checkTtsAvailability();
    if (myLiveSeq !== liveSeq || mySession !== sessionSeq || livePhase === 'off') {
      try { onLiveReveal({ messageId, response, spoken: false, reason: 'stale' }); } catch { /* ignore */ }
      return { handled: false, reason: 'stale' };
    }

    if (!cap.ok) {
      try { onLiveReveal({ messageId, response, spoken: false, reason: cap.reason }); } catch { /* ignore */ }
      livePhase = 'cooldown';
      liveCaption = decision.text;
      liveSubtext = 'Answer ready (no local voice available). Listening next…';
      emitState();
      liveCooldownTimer = setTimeoutFn(() => {
        liveCooldownTimer = null;
        if (myLiveSeq !== liveSeq || mySession !== sessionSeq || livePhase !== 'cooldown') return;
        beginLiveListeningTurn(myLiveSeq, mySession);
      }, jitteredMs(liveBlockedPauseMs));
      return { handled: true, spoken: false, reason: cap.reason };
    }

    // Keep text hidden in 'preparing' until TTS onStart fires (when neural audio actually begins).
    livePhase = 'preparing';
    liveSpeakingMessageId = messageId;
    liveCaption = '';
    liveSubtext = 'Preparing voice response…';
    emitState();

    let revealed = false;
    const speakRes = await speakResponse(messageId, response, {
      automatic: true,
      onPlaybackStart: (spokenText) => {
        if (myLiveSeq !== liveSeq || mySession !== sessionSeq || livePhase === 'off' || livePhase === 'paused') return;
        revealed = true;
        livePhase = 'speaking';
        liveCaption = spokenText;
        liveSubtext = 'ARIA is speaking — speak anytime or tap the orb to interrupt';
        try { onLiveReveal({ messageId, response, spoken: true, text: spokenText }); } catch { /* ignore */ }
        emitState();
      },
    });
    if (liveSpeakingMessageId === messageId) liveSpeakingMessageId = null;

    if (!revealed) {
      // Ensure chat history never loses a verified reply if playback errored or was cancelled early
      try { onLiveReveal({ messageId, response, spoken: false, reason: speakRes?.reason || 'interrupted' }); } catch { /* ignore */ }
    }

    if (myLiveSeq !== liveSeq || mySession !== sessionSeq || (livePhase !== 'speaking' && livePhase !== 'preparing')) {
      return { handled: true, spoken: Boolean(speakRes?.spoken), reason: 'interrupted' };
    }

    // If playback was pre-empted by a user clicking Read Aloud on another card, pause cleanly
    // instead of opening the microphone over that audio.
    if (!speakRes?.spoken && playingMessageId !== null) {
      livePhase = 'paused';
      liveCaption = '';
      liveSubtext = 'Voice paused while reading another answer — tap Resume when ready.';
      emitState();
      return { handled: true, spoken: false, reason: 'preempted' };
    }

    // Smooth echo-guard callback beat before reopening the microphone
    scheduleLiveListenCallback(myLiveSeq, mySession, jitteredMs(liveCooldownMs), 'Your turn…');
    return { handled: true, spoken: Boolean(speakRes?.spoken), reason: speakRes?.reason || 'ok' };
  }

  function handleLiveError(message = "ARIA couldn't connect — tap Resume to try again.") {
    if (livePhase !== 'thinking' && livePhase !== 'preparing') return false;
    clearLiveTimers();
    livePhase = 'paused';
    liveCaption = '';
    liveSubtext = message;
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
    liveSeq += 1;
    liveTurnSeq += 1;
    clearTimers();
    clearLiveTimers();
    if (state === 'listening' || state === 'finishing' || livePhase === 'listening') {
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
    liveSpeakingMessageId = null;
    state = 'idle';
    livePhase = 'off';
    liveCaption = '';
    liveSubtext = '';
    livePendingConfirm = '';
    liveTurns = 0;
    liveConsecutiveSilent = 0;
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
      liveActive: livePhase !== 'off',
      livePhase,
      liveCaption,
      liveSubtext,
      livePendingConfirm,
      liveTurns,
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
    startLiveConversation,
    stopLiveConversation,
    pauseLiveConversation,
    resumeLiveConversation,
    interruptLiveSpeaking,
    sendLiveNow,
    confirmLiveTranscript,
    handleLiveAnswer,
    handleLiveError,
    resetSession,
  };
}

/**
 * Lightweight, 100% local Web Audio API earcon generator for tactile conversational voice cues.
 * Strictly output-only (never touches microphone / getUserMedia) and gracefully no-ops if unsupported.
 */
export function createVoiceEarcons(env = globalThis) {
  let ctx = null;
  function ensureContext() {
    const AC = env.AudioContext || env.webkitAudioContext;
    if (!AC) return null;
    if (!ctx) {
      try { ctx = new AC(); } catch { return null; }
    }
    if (ctx.state === 'suspended') {
      try { ctx.resume?.(); } catch { /* ignore */ }
    }
    return ctx;
  }

  function playTone(freqStart, freqEnd, durationS, peakGain = 0.032) {
    const ac = ensureContext();
    if (!ac) return;
    try {
      const now = ac.currentTime;
      const osc = ac.createOscillator();
      const gain = ac.createGain();
      osc.type = 'sine';
      osc.frequency.setValueAtTime(freqStart, now);
      if (freqEnd !== freqStart) {
        osc.frequency.exponentialRampToValueAtTime(freqEnd, now + durationS);
      }
      gain.gain.setValueAtTime(0.0001, now);
      gain.gain.exponentialRampToValueAtTime(peakGain, now + 0.014);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + durationS);
      osc.connect(gain);
      gain.connect(ac.destination);
      osc.start(now);
      osc.stop(now + durationS + 0.01);
    } catch {
      // ignore blocked audio context
    }
  }

  return {
    unlock() {
      ensureContext();
    },
    play(kind) {
      if (kind === 'listen') playTone(440, 587.33, 0.085, 0.03);
      else if (kind === 'captured') playTone(523.25, 659.25, 0.06, 0.024);
      else if (kind === 'confirm') playTone(493.88, 440, 0.09, 0.026);
      else if (kind === 'end') playTone(466.16, 329.63, 0.085, 0.026);
    },
  };
}

// --- DDIA-Tutor-inspired Natural Voice Quality (Kokoro Neural + Smart Local Browser Fallback) ---

const ROBOTIC_VOICE_RE = /\b(?:albert|bad news|bahh|bells|boing|bubbles|cellos|eddy|flo|fred|good news|grandma|grandpa|jester|junior|kathy|organ|ralph|reed|rocko|sandy|shelley|superstar|trinoids|whisper|wobble|zarvox)\b|eloquence/i;
const HIGH_TIER_VOICE_RE = /\b(?:premium|neural|natural|siri|enhanced)\b/i;
const PREFERRED_NATURAL_VOICES_RE = /\b(?:samantha|ava|zoe|isha|veena|karen|moira|tessa|serena|aria|jenny|sonia|daniel|allison|susan|nicky|aaron)\b/i;

const SENTENCE_ABBREVS = new Set([
  'e.g.', 'i.e.', 'vs.', 'v.', 'cf.', 'fig.', 'figs.', 'sec.', 'secs.', 'no.', 'nos.',
  'rs.', 'dr.', 'mr.', 'mrs.', 'ms.', 'prof.', 'st.', 'jr.', 'sr.', 'inc.', 'ltd.', 'co.', 'corp.', 'approx.',
]);

/**
 * Splits spoken text into natural sentences for smooth prosody pauses, respecting DDIA Tutor's
 * abbreviation and decimal rules (e.g. "Rs. 5,000", "v5.", "1.5 ms", "e.g.").
 */
export function splitSpokenSentences(text) {
  const clean = String(text || '').replace(/\s+/g, ' ').trim();
  if (!clean) return [];
  const tokens = clean.split(' ');
  const sentences = [];
  let buf = [];

  for (let i = 0; i < tokens.length; i += 1) {
    const tok = tokens[i];
    buf.push(tok);
    const bare = tok.replace(/[)"'’\]]+$/, '');
    const endsSentence = /[.!?]$/.test(bare);
    if (!endsSentence) continue;
    if (SENTENCE_ABBREVS.has(bare.toLowerCase())) continue;
    // Do not split after single-letter initials or clause codes like "A." / "v5."
    if (/^(?:[A-Za-z]|v\d+)\.$/.test(bare)) continue;
    // Do not split decimals if next token starts with a digit
    if (/\d\.$/.test(bare) && i + 1 < tokens.length && /^\d/.test(tokens[i + 1])) continue;
    sentences.push(buf.join(' '));
    buf = [];
  }
  if (buf.length) sentences.push(buf.join(' '));
  return sentences.filter(Boolean);
}

/**
 * Ranks installed local-only (`localService === true`) browser voices so ARIA avoids robotic
 * macOS Eloquence / novelty voices and selects Enhanced / Premium / Siri / Natural voices first.
 */
export function pickNaturalLocalVoice(voices, langs = ['en-IN', 'en-GB', 'en-US']) {
  const local = (voices || []).filter((v) => v && v.localService === true && /^en(?:[-_]|$)/i.test(String(v.lang || '')));
  if (!local.length) return null;

  const scoreVoice = (v) => {
    const name = String(v.name || '');
    const uri = String(v.voiceURI || '');
    const lang = String(v.lang || '').replace('_', '-');
    const full = `${name} ${uri}`;
    let score = 0;
    if (ROBOTIC_VOICE_RE.test(full)) score -= 200;
    if (/\b(?:premium|neural|natural)\b/i.test(full)) score += 120;
    else if (/\bsiri\b/i.test(full)) score += 110;
    else if (/\benhanced\b/i.test(full)) score += 90;
    if (PREFERRED_NATURAL_VOICES_RE.test(name)) score += 45;
    if (/\bcompact\b/i.test(full)) score -= 35;
    const langIdx = langs.findIndex((l) => l.toLowerCase() === lang.toLowerCase());
    if (langIdx >= 0) score += 20 - langIdx * 3;
    if (v.default) score += 5;
    return score;
  };

  const ranked = [...local].sort((a, b) => scoreVoice(b) - scoreVoice(a));
  return ranked[0] || null;
}

/**
 * Natural TTS provider:
 *  1. Prefers local Kokoro-82M neural TTS (/api/portal/tts, zero cloud) when available on the host,
 *     playing through Web Audio API with a real-time AnalyserNode for genuine voice-synced jitter.
 *  2. Seamlessly falls back to Smart Local Browser Speech (filtered against robotic voices +
 *     natural sentence-chunked prosody + word-boundary energy callbacks).
 */
export function createNaturalTtsProvider({
  fallbackTts = null,
  fetchFn = (...args) => globalThis.fetch?.(...args),
  env = globalThis,
  onEnergy = () => {},
  onEngineInfo = () => {},
  setTimeoutFn = (fn, ms) => globalThis.setTimeout(fn, ms),
  clearTimeoutFn = (id) => globalThis.clearTimeout(id),
  randomFn = () => Math.random(),
} = {}) {
  let kokoroStatus = null;
  let selectedVoice = 'af_heart';
  let activeAbort = null;
  let activeSource = null;
  let activeCtx = null;
  let activeUtterance = null;
  let playbackWatchdog = null;
  let rafId = null;
  let sentenceTimer = null;
  let activeSeq = 0;
  let naturalLocalVoice = null;

  function unlockAudio() {
    const AC = env.AudioContext || env.webkitAudioContext;
    if (!AC) return;
    try {
      if (!activeCtx || activeCtx.state === 'closed') activeCtx = new AC();
      if (activeCtx.state === 'suspended') {
        activeCtx.resume?.().catch?.(() => {});
      }
    } catch {
      // ignore audio unlock errors
    }
  }

  function clearWatchdog() {
    if (playbackWatchdog !== null) {
      clearTimeoutFn(playbackWatchdog);
      playbackWatchdog = null;
    }
  }

  function stopVisualizer() {
    if (rafId !== null && typeof env.cancelAnimationFrame === 'function') {
      env.cancelAnimationFrame(rafId);
    }
    rafId = null;
    onEnergy(0);
  }

  function clearSentenceTimer() {
    if (sentenceTimer !== null) {
      clearTimeoutFn(sentenceTimer);
      sentenceTimer = null;
    }
  }

  async function probeKokoro(force = false) {
    if (!force && kokoroStatus !== null) return kokoroStatus;
    if (typeof fetchFn !== 'function') {
      kokoroStatus = { available: false, engine: null, voices: [] };
      return kokoroStatus;
    }
    try {
      const res = await fetchFn('/api/portal/tts/status', {
        method: 'GET',
        headers: { Accept: 'application/json' },
        credentials: 'same-origin',
        cache: 'no-store',
      });
      if (res && res.ok) {
        const data = await res.json();
        kokoroStatus = {
          available: Boolean(data?.available),
          engine: data?.engine || null,
          defaultVoice: data?.default_voice || 'af_heart',
          voices: Array.isArray(data?.voices) ? data.voices : [],
        };
        if (kokoroStatus.available && kokoroStatus.voices.length) {
          if (!kokoroStatus.voices.some((v) => v.id === selectedVoice)) {
            selectedVoice = kokoroStatus.defaultVoice;
          }
        }
        return kokoroStatus;
      }
    } catch {
      // Offline / Railway / unauthenticated fallback
    }
    kokoroStatus = { available: false, engine: null, voices: [] };
    return kokoroStatus;
  }

  async function loadLocalBrowserVoice() {
    const synth = env.speechSynthesis;
    const Utterance = env.SpeechSynthesisUtterance;
    if (!synth || !Utterance) return null;
    let voices = synth.getVoices?.() || [];
    if (!voices.length && typeof synth.addEventListener === 'function') {
      voices = await new Promise((resolve) => {
        let done = false;
        const finish = () => {
          if (done) return;
          done = true;
          synth.removeEventListener?.('voiceschanged', finish);
          resolve(synth.getVoices?.() || []);
        };
        synth.addEventListener('voiceschanged', finish);
        setTimeoutFn(finish, 900);
      });
    }
    naturalLocalVoice = pickNaturalLocalVoice(voices);
    return naturalLocalVoice;
  }

  function cancel() {
    activeSeq += 1;
    clearSentenceTimer();
    clearWatchdog();
    stopVisualizer();
    activeUtterance = null;
    if (activeAbort) {
      try { activeAbort.abort(); } catch { /* ignore */ }
      activeAbort = null;
    }
    if (activeSource) {
      try { activeSource.onended = null; activeSource.stop(); } catch { /* ignore */ }
      activeSource = null;
    }
    try { env.speechSynthesis?.cancel?.(); } catch { /* ignore */ }
    try { fallbackTts?.cancel?.(); } catch { /* ignore */ }
  }

  function speakWithBrowserNatural(mySeq, text, handlers) {
    const synth = env.speechSynthesis;
    const Utterance = env.SpeechSynthesisUtterance;
    if (!synth || !Utterance || !naturalLocalVoice) {
      if (fallbackTts && typeof fallbackTts.speak === 'function') {
        fallbackTts.speak(text, handlers);
      } else {
        handlers?.onError?.('no_on_device_voice');
      }
      return;
    }

    const sentences = splitSpokenSentences(text);
    if (!sentences.length) {
      handlers?.onEnd?.();
      return;
    }

    const wasSpeaking = Boolean(synth.speaking || synth.pending);
    try { synth.cancel(); } catch { /* ignore */ }
    let idx = 0;
    let started = false;

    const speakNext = () => {
      if (mySeq !== activeSeq) return;
      if (idx >= sentences.length) {
        activeUtterance = null;
        onEnergy(0);
        handlers?.onEnd?.();
        return;
      }
      const u = new Utterance(sentences[idx]);
      // Keep strong reference so Chrome does not GC active utterance and drop onend
      activeUtterance = u;
      u.voice = naturalLocalVoice;
      u.lang = naturalLocalVoice.lang || 'en-IN';
      u.rate = 0.99;
      u.pitch = 1.02;
      u.onstart = () => {
        if (mySeq !== activeSeq) return;
        if (!started) {
          started = true;
          handlers?.onStart?.();
        }
        onEnergy(0.55);
      };
      u.onboundary = () => {
        if (mySeq !== activeSeq) return;
        onEnergy(0.45 + (Number(randomFn()) || 0.5) * 0.45);
      };
      u.onend = () => {
        if (mySeq !== activeSeq) return;
        if (activeUtterance === u) activeUtterance = null;
        onEnergy(0.08);
        idx += 1;
        if (idx >= sentences.length) {
          onEnergy(0);
          handlers?.onEnd?.();
          return;
        }
        // Natural DDIA-Tutor-style breath pause between sentences (180-240ms jittered)
        const pauseMs = Math.round(185 + ((Number(randomFn()) || 0.5) - 0.5) * 65);
        sentenceTimer = setTimeoutFn(() => {
          sentenceTimer = null;
          speakNext();
        }, pauseMs);
      };
      u.onerror = (ev) => {
        if (mySeq !== activeSeq) return;
        if (activeUtterance === u) activeUtterance = null;
        onEnergy(0);
        handlers?.onError?.(ev?.error || 'tts_error');
      };
      synth.speak(u);
    };

    if (wasSpeaking) {
      sentenceTimer = setTimeoutFn(() => {
        sentenceTimer = null;
        speakNext();
      }, 45);
    } else {
      speakNext();
    }
  }

  async function speakWithKokoro(mySeq, text, handlers) {
    const controller = typeof AbortController === 'function' ? new AbortController() : null;
    activeAbort = controller;
    try {
      const res = await fetchFn('/api/portal/tts', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'audio/wav' },
        body: JSON.stringify({ text, voice: selectedVoice }),
        signal: controller?.signal,
        credentials: 'same-origin',
        cache: 'no-store',
      });
      if (mySeq !== activeSeq) return;
      if (!res || !res.ok) {
        speakWithBrowserNatural(mySeq, text, handlers);
        return;
      }
      const wavBuf = await res.arrayBuffer();
      if (mySeq !== activeSeq) return;

      const AC = env.AudioContext || env.webkitAudioContext;
      if (!AC) {
        speakWithBrowserNatural(mySeq, text, handlers);
        return;
      }
      if (!activeCtx || activeCtx.state === 'closed') activeCtx = new AC();
      if (activeCtx.state === 'suspended') {
        await Promise.race([
          activeCtx.resume?.() || Promise.resolve(),
          new Promise((r) => setTimeoutFn(r, 400)),
        ]);
      }
      if (mySeq !== activeSeq) return;
      if (activeCtx.state !== 'running') {
        speakWithBrowserNatural(mySeq, text, handlers);
        return;
      }
      const audioBuf = await activeCtx.decodeAudioData(wavBuf.slice(0));
      if (mySeq !== activeSeq) return;

      const source = activeCtx.createBufferSource();
      source.buffer = audioBuf;
      const analyser = activeCtx.createAnalyser();
      analyser.fftSize = 256;
      analyser.smoothingTimeConstant = 0.72;
      source.connect(analyser);
      analyser.connect(activeCtx.destination);
      activeSource = source;

      const timeData = new Uint8Array(analyser.fftSize);
      const tickEnergy = () => {
        if (mySeq !== activeSeq || activeSource !== source) {
          stopVisualizer();
          return;
        }
        analyser.getByteTimeDomainData(timeData);
        let sumSq = 0;
        for (let i = 0; i < timeData.length; i += 1) {
          const v = (timeData[i] - 128) / 128;
          sumSq += v * v;
        }
        const rms = Math.sqrt(sumSq / timeData.length);
        onEnergy(Math.min(1, rms * 4.2));
        if (typeof env.requestAnimationFrame === 'function') {
          rafId = env.requestAnimationFrame(tickEnergy);
        }
      };

      let ended = false;
      const finishPlayback = () => {
        if (ended) return;
        ended = true;
        clearWatchdog();
        if (activeSource === source) activeSource = null;
        stopVisualizer();
        if (mySeq === activeSeq) handlers?.onEnd?.();
      };

      source.onended = finishPlayback;
      const watchdogMs = Math.max(2500, Math.round((Number(audioBuf.duration) || 0) * 1000 + 1800));
      playbackWatchdog = setTimeoutFn(finishPlayback, watchdogMs);

      handlers?.onStart?.();
      source.start(0);
      tickEnergy();
    } catch (err) {
      if (mySeq !== activeSeq) return;
      if (err?.name === 'AbortError') {
        handlers?.onError?.('interrupted');
        return;
      }
      // Seamless fallback to smart local browser voice if neural synthesis fails
      speakWithBrowserNatural(mySeq, text, handlers);
    } finally {
      if (activeAbort === controller) activeAbort = null;
    }
  }

  return {
    id: 'aria-natural-tts',
    unlockAudio,
    get selectedVoice() { return selectedVoice; },
    setVoice(voiceId) {
      if (typeof voiceId === 'string' && voiceId.trim()) selectedVoice = voiceId.trim();
    },
    getEngineInfo() {
      if (kokoroStatus?.available) {
        return {
          engine: 'kokoro-onnx',
          label: 'Kokoro Neural (Local)',
          selectedVoice,
          voices: kokoroStatus.voices,
        };
      }
      return {
        engine: naturalLocalVoice ? 'browser-local' : 'none',
        label: naturalLocalVoice ? `${naturalLocalVoice.name} (On-device)` : 'Unavailable',
        selectedVoice: naturalLocalVoice?.name || '',
        voices: [],
      };
    },
    async available() {
      const [kStatus, bVoice] = await Promise.all([probeKokoro(true), loadLocalBrowserVoice()]);
      if (kStatus.available) {
        const info = { engine: 'kokoro-onnx', label: 'Kokoro Neural (Local)', selectedVoice, voices: kStatus.voices };
        onEngineInfo(info);
        return { ok: true, engine: 'kokoro-onnx', voice: selectedVoice, voices: kStatus.voices };
      }
      if (bVoice) {
        const info = { engine: 'browser-local', label: `${bVoice.name} (On-device)`, selectedVoice: bVoice.name, voices: [] };
        onEngineInfo(info);
        return { ok: true, engine: 'browser-local', voice: bVoice.name, lang: bVoice.lang };
      }
      if (fallbackTts && typeof fallbackTts.available === 'function') {
        const cap = await fallbackTts.available();
        onEngineInfo({ engine: cap.ok ? 'browser-local' : 'none', label: cap.voice || 'Unavailable', voices: [] });
        return cap;
      }
      onEngineInfo({ engine: 'none', label: 'Unavailable', voices: [] });
      return { ok: false, reason: 'no_on_device_voice' };
    },
    speak(text, handlers = {}) {
      cancel();
      const mySeq = activeSeq;
      if (kokoroStatus?.available) {
        speakWithKokoro(mySeq, text, handlers);
        return;
      }
      speakWithBrowserNatural(mySeq, text, handlers);
    },
    cancel,
  };
}

/**
 * Hands-free Acoustic Barge-In Monitor (inspired by DDIA Tutor's VoiceDetector in Audio.swift).
 *
 * Runs ONLY while ARIA is actively speaking (when SpeechRecognition is closed), requesting
 * browser hardware echo cancellation (`echoCancellation: true`) to compute instantaneous RMS
 * volume locally in-memory (zero recording, zero storage, zero network). When sustained human
 * speech rises cleanly above the adaptive ambient floor past an AEC convergence grace window,
 * it immediately tears down the monitor stream and invokes `onBargeIn()` so ARIA stops talking
 * and hands the mic straight to SpeechRecognition.
 */
export function createBargeInMonitor({
  env = globalThis,
  onBargeIn = () => {},
  onStatus = () => {},
  graceMs = 620,
  minRms = 0.058,
  floorMultiplier = 3.0,
  sustainFrames = 14,
  nowFn = () => Date.now(),
} = {}) {
  let seq = 0;
  let stream = null;
  let ctx = null;
  let source = null;
  let analyser = null;
  let rafId = null;
  let active = false;
  let available = true;

  function teardown() {
    seq += 1;
    active = false;
    if (rafId !== null && typeof env.cancelAnimationFrame === 'function') {
      env.cancelAnimationFrame(rafId);
    }
    rafId = null;
    if (source) {
      try { source.disconnect(); } catch { /* ignore */ }
      source = null;
    }
    analyser = null;
    if (stream) {
      try {
        for (const track of stream.getTracks?.() || []) track.stop();
      } catch { /* ignore */ }
      stream = null;
    }
    if (ctx && ctx.state !== 'closed') {
      try { ctx.close?.(); } catch { /* ignore */ }
    }
    ctx = null;
  }

  async function start() {
    teardown();
    const media = env.navigator?.mediaDevices;
    const AC = env.AudioContext || env.webkitAudioContext;
    if (!available || !media || typeof media.getUserMedia !== 'function' || !AC) {
      onStatus({ active: false, supported: false });
      return false;
    }
    const mySeq = seq;
    let nextStream = null;
    try {
      nextStream = await media.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          channelCount: 1,
        },
        video: false,
      });
    } catch (err) {
      if (err?.name === 'NotAllowedError' || err?.name === 'NotFoundError') {
        available = false;
      }
      onStatus({ active: false, supported: false });
      return false;
    }

    if (mySeq !== seq) {
      try {
        for (const track of nextStream.getTracks?.() || []) track.stop();
      } catch { /* ignore */ }
      return false;
    }

    try {
      stream = nextStream;
      ctx = new AC();
      if (ctx.state === 'suspended') {
        await ctx.resume?.().catch?.(() => {});
      }
      source = ctx.createMediaStreamSource(stream);
      analyser = ctx.createAnalyser();
      analyser.fftSize = 512;
      analyser.smoothingTimeConstant = 0.25;
      source.connect(analyser);
      active = true;
      onStatus({ active: true, supported: true });

      const buf = new Float32Array(analyser.fftSize);
      const startedAt = nowFn();
      let floor = 0.008;
      let voicedFrames = 0;

      const loop = () => {
        if (!active || mySeq !== seq || !analyser) return;
        analyser.getFloatTimeDomainData(buf);
        let sumSq = 0;
        for (let i = 0; i < buf.length; i += 1) sumSq += buf[i] * buf[i];
        const rms = Math.sqrt(sumSq / buf.length);

        const elapsed = nowFn() - startedAt;
        if (elapsed < graceMs) {
          // Calibrate initial ambient + AEC residual floor during the first ~480ms
          floor = Math.max(0.004, Math.min(0.045, floor * 0.85 + rms * 0.15));
          voicedFrames = 0;
        } else {
          const threshold = Math.max(minRms, floor * floorMultiplier);
          if (rms >= threshold) {
            voicedFrames += 1;
            if (voicedFrames >= sustainFrames) {
              // Tear down monitor mic tracks BEFORE handing back to SpeechRecognition
              teardown();
              onStatus({ active: false, supported: true, triggered: true });
              onBargeIn();
              return;
            }
          } else {
            voicedFrames = Math.max(0, voicedFrames - 2);
            floor = Math.max(0.004, Math.min(0.045, floor * 0.96 + rms * 0.04));
          }
        }
        if (typeof env.requestAnimationFrame === 'function') {
          rafId = env.requestAnimationFrame(loop);
        }
      };

      if (typeof env.requestAnimationFrame === 'function') {
        rafId = env.requestAnimationFrame(loop);
      }
      return true;
    } catch {
      teardown();
      onStatus({ active: false, supported: false });
      return false;
    }
  }

  return {
    start,
    stop() {
      const wasActive = active;
      teardown();
      if (wasActive) onStatus({ active: false, supported: true });
    },
    isActive: () => active,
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
