"use client";

import React from "react";
import { Loader2, Mic, MicOff, PhoneOff, Volume2 } from "lucide-react";
import type { VoiceState } from "@/lib/useVoiceCall";

function fmt(ms: number) {
  const s = Math.ceil(ms / 1000);
  return `${Math.floor(s / 60)}:${(s % 60).toString().padStart(2, "0")}`;
}

export function CallPanel({
  state,
  muted,
  remainingMs,
  onToggleMute,
  onEnd,
}: {
  state: VoiceState;
  muted: boolean;
  remainingMs: number | null;
  onToggleMute: () => void;
  onEnd: () => void;
}) {
  const listening = state === "listening" && !muted;
  const label =
    state === "connecting"
      ? "Connecting…"
      : muted
        ? "Muted — tap the mic to talk"
        : state === "thinking"
          ? "Thinking…"
          : state === "speaking"
            ? "Speaking…"
            : "Listening…";

  const OrbIcon =
    state === "thinking"
      ? Loader2
      : state === "speaking"
        ? Volume2
        : muted
          ? MicOff
          : Mic;

  return (
    <div className="flex flex-col items-center gap-3 border-t border-white/10 bg-black/35 backdrop-blur-xl px-4 py-4">
      <div className="relative grid place-items-center">
        {(listening || state === "speaking") && (
          <span className="absolute inline-flex h-20 w-20 animate-ping rounded-full bg-emerald-400/25" />
        )}
        <span
          className={`relative grid h-14 w-14 place-items-center rounded-full bg-emerald-500 text-slate-950 shadow-[0_0_24px_rgba(16,185,129,0.45)] ${
            state === "speaking" ? "animate-pulse" : ""
          }`}
        >
          <OrbIcon className={`h-6 w-6 ${state === "thinking" ? "animate-spin" : ""}`} />
        </span>
      </div>

      <div className="text-center">
        <p className="text-sm font-medium text-white">{label}</p>
        {remainingMs !== null && (
          <p className="text-xs text-slate-400 tabular-nums mt-0.5">{fmt(remainingMs)} left</p>
        )}
      </div>

      <div className="flex items-center gap-4">
        <button
          type="button"
          onClick={onToggleMute}
          aria-label={muted ? "Unmute" : "Mute"}
          className={`grid h-11 w-11 cursor-pointer place-items-center rounded-full border transition-colors ${
            muted
              ? "border-white/10 bg-white/10 text-slate-400"
              : "border-white/20 bg-white/5 text-white hover:bg-white/15"
          }`}
        >
          {muted ? <MicOff className="h-5 w-5" /> : <Mic className="h-5 w-5" />}
        </button>
        <button
          type="button"
          onClick={onEnd}
          aria-label="End call"
          className="grid h-12 w-12 cursor-pointer place-items-center rounded-full bg-rose-500 hover:bg-rose-400 text-white shadow-lg transition-transform hover:scale-105"
        >
          <PhoneOff className="h-5 w-5" />
        </button>
      </div>
    </div>
  );
}
