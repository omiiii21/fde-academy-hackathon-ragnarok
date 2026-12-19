"use client";

import { useEffect, useRef, useState } from "react";

export type VoiceState =
  | "idle"
  | "connecting"
  | "listening"
  | "thinking"
  | "speaking"
  | "ended"
  | "denied"
  | "unsupported";

export interface VoiceAskResult {
  answer: string;
  value: string | number | null;
  sources: string[];
  refused: boolean;
}

interface UseVoiceCallOptions {
  apiBase: string;
  userId: string;
  role: string;
  conversationId: string;
  onUserTranscript: (text: string) => void;
  onAssistantReply: (res: VoiceAskResult) => void;
}

const CAP_MS = 180_000;
const SILENCE_MS = 800;
const MAX_SEG_MS = 15_000;
const SPEECH_LEVEL = 0.02;
const CALL_GREETING = "Hello! Welcome to LaneSure Claims Desk. How can I help you today?";
const THINKING_FILLERS = [
  "Um, hmm, let me check that for you.",
  "Um, hmm, one moment while I pull up the details.",
  "Um, hmm, checking LaneSure's records for you.",
];

function isSupported(): boolean {
  return (
    typeof navigator !== "undefined" &&
    !!navigator.mediaDevices?.getUserMedia &&
    typeof MediaRecorder !== "undefined" &&
    (typeof AudioContext !== "undefined" ||
      typeof (window as unknown as { webkitAudioContext?: unknown }).webkitAudioContext !== "undefined")
  );
}

function recorderOpts(): MediaRecorderOptions {
  for (const mimeType of ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"]) {
    if (MediaRecorder.isTypeSupported(mimeType)) return { mimeType };
  }
  return {};
}

export function useVoiceCall(opts: UseVoiceCallOptions) {
  const [state, setState] = useState<VoiceState>("idle");
  const [error, setError] = useState<string | null>(null);
  const [remainingMs, setRemainingMs] = useState<number | null>(null);
  const [muted, setMuted] = useState(false);

  const optsRef = useRef(opts);
  optsRef.current = opts;

  const activeRef = useRef(false);
  const mutedRef = useRef(false);
  const streamRef = useRef<MediaStream | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const audioElRef = useRef<HTMLAudioElement | null>(null);
  const rafRef = useRef<number>(0);
  const capTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const startedAtRef = useRef<number>(0);
  const greetedConvRef = useRef<string | null>(null);

  function cleanup() {
    cancelAnimationFrame(rafRef.current);
    if (capTimerRef.current) {
      clearInterval(capTimerRef.current);
      capTimerRef.current = null;
    }
    if (recorderRef.current && recorderRef.current.state !== "inactive") {
      recorderRef.current.onstop = null;
      try {
        recorderRef.current.stop();
      } catch {
        /* ignore */
      }
    }
    recorderRef.current = null;
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
    audioCtxRef.current?.close().catch(() => {});
    audioCtxRef.current = null;
    analyserRef.current = null;
    if (audioElRef.current) {
      audioElRef.current.pause();
      audioElRef.current = null;
    }
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
  }

  function endCall(nextState: VoiceState = "ended") {
    activeRef.current = false;
    cleanup();
    setRemainingMs(null);
    setMuted(false);
    mutedRef.current = false;
    setState(nextState);
  }

  function splitSpeechChunks(text: string): string[] {
    const raw = text
      .split(/(?<=[.!?।;:])\s+/)
      .map((s) => s.trim())
      .filter(Boolean);
    const chunks: string[] = [];
    for (const part of raw.length ? raw : [text]) {
      if (part.length <= 140) {
        chunks.push(part);
      } else {
        // Split long first/middle sentences at comma boundaries for fast first-byte TTS
        const sub = part.split(/(?<=,)\s+/);
        let buf = "";
        for (const s of sub) {
          if (buf && (buf + " " + s).length > 140) {
            chunks.push(buf.trim());
            buf = s;
          } else {
            buf = buf ? `${buf} ${s}` : s;
          }
        }
        if (buf.trim()) chunks.push(buf.trim());
      }
    }
    return chunks.length > 0 ? chunks : [text];
  }

  async function fetchTtsUrl(sentence: string): Promise<string | null> {
    const { apiBase } = optsRef.current;
    try {
      const res = await fetch(`${apiBase}/voice/synthesize`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: sentence, language: "en" }),
      });
      if (res.status === 200) {
        const blob = await res.blob();
        return URL.createObjectURL(blob);
      }
    } catch {
      /* fallback below */
    }
    return null;
  }

  async function playUrl(url: string): Promise<void> {
    await new Promise<void>((resolve) => {
      const audio = new Audio(url);
      audioElRef.current = audio;
      audio.onended = () => {
        URL.revokeObjectURL(url);
        resolve();
      };
      audio.onerror = () => {
        URL.revokeObjectURL(url);
        resolve();
      };
      audio.play().catch(() => {
        URL.revokeObjectURL(url);
        resolve();
      });
    });
  }

  async function speakText(
    text: string,
    waitBeforePlay?: Promise<void>
  ): Promise<void> {
    if (!activeRef.current || !text.trim()) return;
    setState("speaking");

    // 1-ahead pipelined TTS: fetch chunk 0 immediately (even while a filler
    // finishes playing) with zero request contention, then prefetch chunk i+1
    // while chunk i plays.
    const chunks = splitSpeechChunks(text);
    let currentFetch: Promise<string | null> = fetchTtsUrl(chunks[0]);

    if (waitBeforePlay) {
      await waitBeforePlay;
    }

    let usedFallback = false;
    for (let i = 0; i < chunks.length; i++) {
      if (!activeRef.current) break;
      const nextFetch = i + 1 < chunks.length ? fetchTtsUrl(chunks[i + 1]) : null;
      const url = await currentFetch;
      if (url) {
        await playUrl(url);
      } else if (!usedFallback && typeof window !== "undefined" && "speechSynthesis" in window) {
        usedFallback = true;
        await new Promise<void>((resolve) => {
          const utter = new SpeechSynthesisUtterance(chunks.slice(i).join(" "));
          utter.onend = () => resolve();
          utter.onerror = () => resolve();
          window.speechSynthesis.speak(utter);
        });
        break;
      }
      if (nextFetch) {
        currentFetch = nextFetch;
      }
    }
  }

  function listenOnce() {
    if (!activeRef.current || !streamRef.current || !analyserRef.current) return;
    setState("listening");

    const chunks: Blob[] = [];
    const rec = new MediaRecorder(streamRef.current, recorderOpts());
    recorderRef.current = rec;
    const segStart = Date.now();
    let hasSpoken = false;
    let lastSpeech = Date.now();

    rec.ondataavailable = (e) => {
      if (e.data.size > 0) chunks.push(e.data);
    };

    rec.onstop = async () => {
      if (!activeRef.current) return;
      if (!hasSpoken || chunks.length === 0) {
        // Speak greeting once per conversation on connect before listening
      if (greetedConvRef.current !== optsRef.current.conversationId) {
        greetedConvRef.current = optsRef.current.conversationId;
        optsRef.current.onAssistantReply({
          answer: CALL_GREETING,
          value: null,
          sources: [],
          refused: false,
        });
        await speakText(CALL_GREETING);
      }

      if (activeRef.current) {
        await new Promise((r) => setTimeout(r, 350));
        if (activeRef.current) listenOnce();
      }
        return;
      }
      setState("thinking");
      const blob = new Blob(chunks, { type: rec.mimeType || "audio/webm" });
      const { apiBase, userId, role, conversationId, onUserTranscript, onAssistantReply } = optsRef.current;

      try {
        const form = new FormData();
        form.append("session_id", conversationId);
        form.append("audio", blob, "turn.webm");
        const tRes = await fetch(`${apiBase}/voice/transcribe`, { method: "POST", body: form });
        const tData = await tRes.json();
        if (tData.call_ended) {
          setError("Call ended (3-minute limit).");
          endCall("ended");
          return;
        }
        const transcript = (tData.transcript || "").trim();
        if (!transcript) {
          // Speak greeting once per conversation on connect before listening
      if (greetedConvRef.current !== optsRef.current.conversationId) {
        greetedConvRef.current = optsRef.current.conversationId;
        optsRef.current.onAssistantReply({
          answer: CALL_GREETING,
          value: null,
          sources: [],
          refused: false,
        });
        await speakText(CALL_GREETING);
      }

      if (activeRef.current) {
        await new Promise((r) => setTimeout(r, 350));
        if (activeRef.current) listenOnce();
      }
          return;
        }
        onUserTranscript(transcript);

        let fillerDone: Promise<void> = Promise.resolve();
        let fillerFired = false;
        const fillerTimer = setTimeout(() => {
          if (!activeRef.current) return;
          fillerFired = true;
          const phrase = THINKING_FILLERS[Math.floor(Math.random() * THINKING_FILLERS.length)];
          fillerDone = fetchTtsUrl(phrase).then((url) => (url ? playUrl(url) : Promise.resolve()));
        }, 5000);

        let rData: VoiceAskResult;
        try {
          const rRes = await fetch(`${apiBase}/voice/respond`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              transcript,
              user: { id: userId, role },
              conversation_id: conversationId,
            }),
          });
          rData = await rRes.json();
        } finally {
          clearTimeout(fillerTimer);
        }

        onAssistantReply(rData);
        await speakText(rData.answer, fillerFired ? fillerDone : undefined);
      } catch {
        setError("Voice request failed. Please try again.");
      }

      if (activeRef.current) {
        // Speak greeting once per conversation on connect before listening
      if (greetedConvRef.current !== optsRef.current.conversationId) {
        greetedConvRef.current = optsRef.current.conversationId;
        optsRef.current.onAssistantReply({
          answer: CALL_GREETING,
          value: null,
          sources: [],
          refused: false,
        });
        await speakText(CALL_GREETING);
      }

      if (activeRef.current) {
        await new Promise((r) => setTimeout(r, 350));
        if (activeRef.current) listenOnce();
      }
      }
    };

    rec.start(250);
    const data = new Float32Array(analyserRef.current.fftSize);

    const tick = () => {
      if (!activeRef.current || !analyserRef.current || rec.state !== "recording") return;
      if (mutedRef.current) {
        lastSpeech = Date.now();
        rafRef.current = requestAnimationFrame(tick);
        return;
      }
      analyserRef.current.getFloatTimeDomainData(data);
      let sum = 0;
      for (let i = 0; i < data.length; i++) sum += data[i] * data[i];
      const rms = Math.sqrt(sum / data.length);
      const now = Date.now();
      if (rms > SPEECH_LEVEL) {
        hasSpoken = true;
        lastSpeech = now;
      }
      if ((hasSpoken && now - lastSpeech > SILENCE_MS) || now - segStart > MAX_SEG_MS) {
        rec.stop();
        return;
      }
      rafRef.current = requestAnimationFrame(tick);
    };
    rafRef.current = requestAnimationFrame(tick);
  }

  async function start() {
    if (activeRef.current || state === "connecting") return;
    if (!isSupported()) {
      setState("unsupported");
      setError("Voice calls require microphone and Web Audio support in this browser.");
      return;
    }
    setError(null);
    setState("connecting");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      streamRef.current = stream;
      const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      const ctx = new AudioCtx();
      audioCtxRef.current = ctx;
      const src = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 1024;
      src.connect(analyser);
      analyserRef.current = analyser;

      const form = new FormData();
      form.append("session_id", optsRef.current.conversationId);
      await fetch(`${optsRef.current.apiBase}/voice/start`, { method: "POST", body: form });

      activeRef.current = true;
      startedAtRef.current = Date.now();
      setRemainingMs(CAP_MS);
      capTimerRef.current = setInterval(() => {
        const rem = Math.max(0, CAP_MS - (Date.now() - startedAtRef.current));
        setRemainingMs(rem);
        if (rem <= 0) {
          setError("Call ended (3-minute limit).");
          endCall("ended");
        }
      }, 250);

      // Speak greeting once per conversation on connect before listening
      if (greetedConvRef.current !== optsRef.current.conversationId) {
        greetedConvRef.current = optsRef.current.conversationId;
        optsRef.current.onAssistantReply({
          answer: CALL_GREETING,
          value: null,
          sources: [],
          refused: false,
        });
        await speakText(CALL_GREETING);
      }

      if (activeRef.current) {
        await new Promise((r) => setTimeout(r, 350));
        if (activeRef.current) listenOnce();
      }
    } catch {
      cleanup();
      setState("denied");
      setError("Microphone access was denied.");
    }
  }

  function toggleMute() {
    const next = !mutedRef.current;
    mutedRef.current = next;
    setMuted(next);
  }

  useEffect(() => {
    return () => {
      activeRef.current = false;
      cleanup();
    };
  }, []);

  return {
    state,
    error,
    remainingMs,
    muted,
    active: state === "connecting" || state === "listening" || state === "thinking" || state === "speaking",
    start,
    end: () => endCall("ended"),
    toggleMute,
  };
}
