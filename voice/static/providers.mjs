// On-device speech providers for the browser. Both are opt-in and refuse anything that is not on-device.
//
// Speech-to-text uses the Web Speech API only with `processLocally = true` (Chrome 139+). Without that
// attribute Chrome sends audio to a server, so a browser that lacks it, or lacks an installed on-device
// language pack, is reported as unavailable and the page stays typed-only. This module never calls
// SpeechRecognition.install(), never opens getUserMedia and never records or stores audio.
//
// Text-to-speech uses speechSynthesis with voices that report `localService === true` only; network voices
// are never selected.
//
// `env` defaults to the page's global object and is injectable so Node tests can pass fakes.

export const DEFAULT_LANGS = Object.freeze(['en-IN', 'en-US', 'en-GB']);

function recognitionClass(env) {
  return env.SpeechRecognition || env.webkitSpeechRecognition || null;
}

export function onDeviceSttProvider(env = globalThis, { langs = DEFAULT_LANGS } = {}) {
  const SR = recognitionClass(env);
  let lang = null;
  let current = null;

  return {
    id: 'on-device-stt',
    get lang() {
      return lang;
    },

    async available() {
      if (!SR) return { ok: false, reason: 'no_speech_recognition' };
      if (env.isSecureContext === false) return { ok: false, reason: 'insecure_context' };
      if (!SR.prototype || !('processLocally' in SR.prototype) || typeof SR.available !== 'function') {
        return { ok: false, reason: 'on_device_not_supported' };
      }
      let sawDownloadable = false;
      for (const candidate of langs) {
        let status;
        try {
          status = await SR.available({ langs: [candidate], processLocally: true });
        } catch {
          continue;
        }
        if (status === 'available') {
          lang = candidate;
          return { ok: true, lang };
        }
        if (status === 'downloadable' || status === 'downloading') sawDownloadable = true;
      }
      return { ok: false, reason: sawDownloadable ? 'on_device_model_not_installed' : 'on_device_unavailable' };
    },

    start(handlers) {
      if (!SR || !lang) {
        handlers.onError('on_device_unavailable');
        return;
      }
      const r = new SR();
      r.processLocally = true;
      if (r.processLocally !== true) {
        handlers.onError('on_device_not_supported'); // never fall back to server recognition
        return;
      }
      r.lang = lang;
      r.interimResults = true;
      r.continuous = false; // one utterance per press
      r.maxAlternatives = 1;
      r.onresult = (event) => {
        let interim = '';
        for (let i = event.resultIndex; i < event.results.length; i += 1) {
          const result = event.results[i];
          const best = result[0];
          if (result.isFinal) handlers.onFinal({ text: best.transcript, confidence: best.confidence });
          else interim += best.transcript;
        }
        if (interim) handlers.onInterim(interim);
      };
      r.onerror = (event) => handlers.onError(event?.error || 'stt_error');
      r.onend = () => {
        if (current === r) current = null;
        handlers.onEnd();
      };
      current = r;
      r.start(); // must run inside the click/keypress, which is the browser's user-activation requirement
    },

    stop() {
      current?.stop();
    },

    abort() {
      const r = current;
      current = null;
      r?.abort();
    },
  };
}

export function pickLocalVoice(voices, langs = DEFAULT_LANGS) {
  const local = (voices || []).filter((v) => v && v.localService === true);
  for (const l of langs) {
    const exact = local.find((v) => v.lang === l || v.lang?.replace('_', '-') === l);
    if (exact) return exact;
  }
  const family = langs[0]?.split('-')[0];
  return local.find((v) => v.lang?.startsWith(family)) || null;
}

function loadVoices(synth, waitMs) {
  const now = synth.getVoices();
  if (now.length || !waitMs) return Promise.resolve(now);
  return new Promise((resolve) => {
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      synth.removeEventListener?.('voiceschanged', finish);
      resolve(synth.getVoices());
    };
    synth.addEventListener?.('voiceschanged', finish);
    setTimeout(finish, waitMs);
  });
}

export function onDeviceTtsProvider(env = globalThis, { langs = DEFAULT_LANGS, voiceWaitMs = 1500 } = {}) {
  const synth = env.speechSynthesis;
  const Utterance = env.SpeechSynthesisUtterance;
  let voice = null;

  return {
    id: 'on-device-tts',
    get voice() {
      return voice;
    },

    async available() {
      if (!synth || !Utterance) return { ok: false, reason: 'no_speech_synthesis' };
      voice = pickLocalVoice(await loadVoices(synth, voiceWaitMs), langs);
      return voice ? { ok: true, voice: voice.name, lang: voice.lang } : { ok: false, reason: 'no_on_device_voice' };
    },

    speak(text, handlers = {}) {
      if (!voice) {
        handlers.onError?.('no_on_device_voice');
        return;
      }
      synth.cancel();
      const u = new Utterance(text);
      u.voice = voice;
      u.lang = voice.lang;
      u.onstart = () => handlers.onStart?.();
      u.onend = () => handlers.onEnd?.();
      u.onerror = (event) => handlers.onError?.(event?.error || 'tts_error');
      synth.speak(u);
    },

    cancel() {
      synth?.cancel();
    },
  };
}
