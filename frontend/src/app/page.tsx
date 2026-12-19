"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Briefcase,
  CheckCheck,
  FileText,
  Mic,
  Phone,
  Plus,
  Send,
  ShieldAlert,
  Sparkles,
  User as UserIcon,
  UserCheck,
} from "lucide-react";

import { CallPanel } from "@/components/CallPanel";
import { useVoiceCall } from "@/lib/useVoiceCall";

type RoleId = "customer" | "claims_executive" | "claims_manager";

interface RoleConfig {
  id: RoleId;
  title: string;
  subtitle: string;
  defaultUserId: string;
  idLabel: string;
  idPlaceholder: string;
  accessSummary: string;
  badgeColor: string;
  prompts: string[];
}

interface AskResponse {
  answer: string;
  value: string | number | null;
  sources: string[];
  refused: boolean;
}

interface ChatMessage {
  id: string;
  sender: "user" | "assistant";
  text: string;
  time: string;
  sources?: string[];
  refused?: boolean;
  error?: boolean;
}

const ROLES: RoleConfig[] = [
  {
    id: "customer",
    title: "Customer",
    subtitle: "Policyholder self-service",
    defaultUserId: "CU-10421",
    idLabel: "Customer ID",
    idPlaceholder: "e.g. CU-10421",
    accessSummary: "Check your policy coverage, claim status, payouts, and required documents.",
    badgeColor: "text-emerald-300 border-emerald-400/35 bg-emerald-500/15",
    prompts: [
      "What is the status of my claim?",
      "How much will LaneSure pay on my claim CL-26-0001231?",
      "Mere claim mein tyre pe depreciation kitna katega agar Nil Dep hai?",
      "I have lost my RC book. What can I give LaneSure instead for my claim?",
    ],
  },
  {
    id: "claims_executive",
    title: "Claims Executive",
    subtitle: "Claims desk operations",
    defaultUserId: "ST-003",
    idLabel: "Staff ID",
    idPlaceholder: "e.g. ST-003",
    accessSummary: "Assess claims, check garage cashless status, circulars, and policy rules.",
    badgeColor: "text-sky-300 border-sky-400/35 bg-sky-500/15",
    prompts: [
      "Work out the payable amount on claim CL-26-0004802 under the policy terms.",
      "Can a customer get cashless repair at garage G-114 today?",
      "What odometer reading did the surveyor record on claim CL-26-0002811?",
      "How often must the claims desk update a customer while their claim is open?",
    ],
  },
  {
    id: "claims_manager",
    title: "Claims Manager",
    subtitle: "Oversight & escalations",
    defaultUserId: "ST-001",
    idLabel: "Manager ID",
    idPlaceholder: "e.g. ST-001",
    accessSummary: "Full claims oversight, approvals, settled metrics, and SIU escalations.",
    badgeColor: "text-amber-300 border-amber-400/35 bg-amber-500/15",
    prompts: [
      "Does the SIU recommend rejecting claim CL-26-0005252?",
      "How many claims from Pune have been settled so far?",
      "Work out the payable amount on claim CL-26-0003895.",
      "Who has the authority to approve claim CL-26-0003895?",
    ],
  },
];

const API_BASE = (process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000").replace(/\/$/, "");

function nowTime(): string {
  return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function makeConvId(): string {
  return `chat-${Math.random().toString(36).slice(2, 10)}`;
}

export default function HomePage() {
  const [pendingRole, setPendingRole] = useState<RoleConfig | null>(null);
  const [selectedRole, setSelectedRole] = useState<RoleConfig | null>(null);
  const [userId, setUserId] = useState("");
  const [idInput, setIdInput] = useState("");

  const [conversationId, setConversationId] = useState(makeConvId);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);

  const bottomRef = useRef<HTMLDivElement | null>(null);

  const voice = useVoiceCall({
    apiBase: API_BASE,
    userId: userId || selectedRole?.defaultUserId || "CU-10421",
    role: selectedRole?.id || "customer",
    conversationId,
    onUserTranscript: (text) => {
      setMessages((prev) => [
        ...prev,
        { id: `vu-${Date.now()}`, sender: "user", text, time: nowTime() },
      ]);
    },
    onAssistantReply: (data) => {
      setMessages((prev) => [
        ...prev,
        {
          id: `va-${Date.now()}`,
          sender: "assistant",
          text: data.answer || "I couldn't generate a response for that question.",
          time: nowTime(),
          sources: data.sources || [],
          refused: data.refused,
        },
      ]);
    },
  });

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  const roleIcon = useMemo(() => {
    const target = selectedRole || pendingRole;
    if (!target) return null;
    if (target.id === "customer") return <UserIcon className="w-5 h-5 text-emerald-300" />;
    if (target.id === "claims_executive") return <Briefcase className="w-5 h-5 text-sky-300" />;
    return <UserCheck className="w-5 h-5 text-amber-300" />;
  }, [selectedRole, pendingRole]);

  function handleRoleClick(role: RoleConfig) {
    if (role.id === "customer") {
      setPendingRole(role);
      setIdInput("");
      return;
    }
    enterChat(role, role.defaultUserId);
  }

  function enterChat(role: RoleConfig, activeId: string) {
    const cleanId = activeId.trim() || role.defaultUserId;
    setPendingRole(null);
    setSelectedRole(role);
    setUserId(cleanId);
    setConversationId(makeConvId());
    setMessages([
      {
        id: "welcome",
        sender: "assistant",
        text:
          role.id === "customer"
            ? `Hi! I'm your LaneSure Claims Assistant (Account: ${cleanId}). How can I help you with your policy or claim today?`
            : `Welcome back (${cleanId}). Ask me anything about claims, policy rules, circulars, or garage status.`,
        time: nowTime(),
      },
    ]);
  }

  function resetChat() {
    if (!selectedRole) return;
    setConversationId(makeConvId());
    setMessages([
      {
        id: `welcome-${Date.now()}`,
        sender: "assistant",
        text: `Started a new conversation. How can I help you?`,
        time: nowTime(),
      },
    ]);
  }

  async function sendQuestion(questionText?: string) {
    const q = (questionText ?? input).trim();
    if (!q || !selectedRole || loading) return;

    if (!questionText) setInput("");
    const userMsg: ChatMessage = {
      id: `u-${Date.now()}`,
      sender: "user",
      text: q,
      time: nowTime(),
    };
    setMessages((prev) => [...prev, userMsg]);
    setLoading(true);

    try {
      const res = await fetch(`${API_BASE}/ask`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question: q,
          user: { id: userId, role: selectedRole.id },
          conversation_id: conversationId,
        }),
      });
      if (!res.ok) {
        throw new Error(`Request failed (${res.status})`);
      }
      const data: AskResponse = await res.json();
      setMessages((prev) => [
        ...prev,
        {
          id: `a-${Date.now()}`,
          sender: "assistant",
          text: data.answer || "I couldn't generate a response for that question.",
          time: nowTime(),
          sources: data.sources || [],
          refused: data.refused,
        },
      ]);
    } catch {
      setMessages((prev) => [
        ...prev,
        {
          id: `err-${Date.now()}`,
          sender: "assistant",
          text: "The assistant is temporarily unavailable. Please try again in a moment.",
          time: nowTime(),
          error: true,
        },
      ]);
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="relative min-h-screen w-full overflow-hidden flex items-center justify-center p-3 md:p-6">
      {/* Ambient Mirror Light Orbs */}
      <div className="pointer-events-none fixed inset-0 overflow-hidden">
        <div className="absolute -top-32 -left-24 h-96 w-96 rounded-full bg-emerald-500/20 blur-[120px]" />
        <div className="absolute top-1/3 -right-24 h-[28rem] w-[28rem] rounded-full bg-cyan-500/15 blur-[130px]" />
        <div className="absolute -bottom-32 left-1/3 h-96 w-96 rounded-full bg-teal-400/10 blur-[120px]" />
      </div>

      {!selectedRole && !pendingRole ? (
        /* Step 1: Role Selection */
        <section className="relative z-10 w-full max-w-5xl mirror-surface rounded-3xl p-6 md:p-10">
          <div className="mb-8">
            <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full text-xs font-medium bg-emerald-500/15 text-emerald-300 border border-emerald-400/30 mb-3">
              <Sparkles className="w-3.5 h-3.5" />
              LaneSure General Insurance
            </div>
            <h1 className="text-3xl md:text-4xl font-semibold tracking-tight text-white">
              Claims Desk Assistant
            </h1>
            <p className="text-sm md:text-base text-slate-300/85 mt-1.5">
              Select your role to continue to your personalised claims support workspace.
            </p>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
            {ROLES.map((role) => (
              <button
                key={role.id}
                onClick={() => handleRoleClick(role)}
                className="mirror-card text-left rounded-2xl p-6 flex flex-col justify-between cursor-pointer group"
              >
                <div>
                  <div className="flex items-center justify-between mb-4">
                    <span className={`px-2.5 py-1 rounded-full text-xs font-medium border ${role.badgeColor}`}>
                      {role.title}
                    </span>
                  </div>
                  <h2 className="text-xl font-semibold text-white group-hover:text-emerald-300 transition-colors">
                    {role.title}
                  </h2>
                  <p className="text-xs text-slate-400 mt-0.5">{role.subtitle}</p>
                  <p className="text-sm text-slate-300/90 mt-4 leading-relaxed">
                    {role.accessSummary}
                  </p>
                </div>
                <div className="mt-6 pt-4 border-t border-white/10 flex items-center justify-between text-xs font-medium text-emerald-300">
                  <span>Continue</span>
                  <span className="group-hover:translate-x-1 transition-transform">→</span>
                </div>
              </button>
            ))}
          </div>
        </section>
      ) : !selectedRole && pendingRole ? (
        /* Step 2: Customer ID Entry */
        <section className="relative z-10 w-full max-w-md mirror-surface rounded-3xl p-7 md:p-8">
          <button
            onClick={() => setPendingRole(null)}
            className="inline-flex items-center gap-1.5 text-xs text-slate-300 hover:text-white mb-6 cursor-pointer"
          >
            <ArrowLeft className="w-3.5 h-3.5" />
            Back to roles
          </button>

          <div className="flex items-center gap-3 mb-4">
            <div className="h-11 w-11 rounded-2xl bg-emerald-500/15 border border-emerald-400/30 flex items-center justify-center">
              {roleIcon}
            </div>
            <div>
              <h1 className="text-xl font-semibold text-white">Customer Sign In</h1>
              <p className="text-xs text-slate-400">Enter your Customer ID to load your policies & claims</p>
            </div>
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!idInput.trim()) return;
              enterChat(pendingRole, idInput);
            }}
            className="space-y-4 mt-6"
          >
            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1.5">
                {pendingRole.idLabel}
              </label>
              <input
                autoFocus
                value={idInput}
                onChange={(e) => setIdInput(e.target.value)}
                placeholder={pendingRole.idPlaceholder}
                className="w-full rounded-2xl bg-black/35 border border-white/15 px-4 py-3 text-sm text-white font-mono placeholder:text-slate-500 focus:outline-none focus:border-emerald-400/60"
              />
            </div>

            <button
              type="submit"
              disabled={!idInput.trim()}
              className="w-full rounded-2xl bg-emerald-500 hover:bg-emerald-400 disabled:bg-white/10 disabled:text-slate-500 text-slate-950 font-semibold text-sm py-3 flex items-center justify-center gap-2 transition shadow-[0_0_20px_rgba(16,185,129,0.3)] cursor-pointer"
            >
              Start Chat
              <ArrowRight className="w-4 h-4" />
            </button>
          </form>
        </section>
      ) : selectedRole ? (
        /* Step 3: WhatsApp-style Mirror Chat */
        <section className="relative z-10 w-full max-w-6xl h-[90vh] mirror-surface rounded-3xl overflow-hidden flex flex-col md:flex-row">
          {/* Left Sidebar */}
          <aside className="w-full md:w-80 border-b md:border-b-0 md:border-r border-white/10 bg-black/20 p-4 flex flex-col justify-between gap-4">
            <div className="space-y-4">
              <div className="flex items-center justify-between">
                <button
                  onClick={() => {
                    setSelectedRole(null);
                    setPendingRole(null);
                  }}
                  className="inline-flex items-center gap-1.5 text-xs text-slate-300 hover:text-white px-2.5 py-1.5 rounded-xl bg-white/5 hover:bg-white/10 border border-white/10 transition cursor-pointer"
                >
                  <ArrowLeft className="w-3.5 h-3.5" />
                  Switch Role
                </button>
                <button
                  onClick={resetChat}
                  className="inline-flex items-center gap-1 text-xs text-emerald-300 hover:text-emerald-200 px-2.5 py-1.5 rounded-xl bg-emerald-500/10 hover:bg-emerald-500/20 border border-emerald-400/25 transition cursor-pointer"
                >
                  <Plus className="w-3.5 h-3.5" />
                  New Chat
                </button>
              </div>

              {/* Active Account Card */}
              <div className="rounded-2xl p-3.5 bg-white/5 border border-white/10 flex items-center gap-3">
                <div className="h-10 w-10 rounded-full bg-white/10 border border-white/15 flex items-center justify-center shrink-0">
                  {roleIcon}
                </div>
                <div className="min-w-0">
                  <div className="text-sm font-semibold text-white truncate">{selectedRole.title}</div>
                  <div className="text-xs text-emerald-300/90 font-mono truncate">{userId}</div>
                </div>
              </div>

              {/* Suggested Questions */}
              <div>
                <div className="text-[11px] font-medium uppercase tracking-wider text-slate-400 mb-2 px-1">
                  Suggested Questions
                </div>
                <div className="space-y-1.5 max-h-64 overflow-y-auto pr-1">
                  {selectedRole.prompts.map((p, idx) => (
                    <button
                      key={idx}
                      onClick={() => sendQuestion(p)}
                      disabled={loading}
                      className="w-full text-left text-xs text-slate-200/90 hover:text-white bg-white/5 hover:bg-emerald-500/15 border border-white/10 hover:border-emerald-400/35 rounded-xl px-3 py-2.5 transition cursor-pointer disabled:opacity-50"
                    >
                      {p}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <div className="hidden md:block text-[11px] text-slate-400/80 px-1 pt-2 border-t border-white/10">
              LaneSure General Insurance · Claims Support
            </div>
          </aside>

          {/* Main WhatsApp-Style Chat Area */}
          <div className="flex-1 flex flex-col min-h-0">
            {/* Chat Header */}
            <header className="px-5 py-3.5 border-b border-white/10 bg-black/25 flex items-center justify-between">
              <div className="flex items-center gap-3">
                <div className="h-10 w-10 rounded-full bg-gradient-to-br from-emerald-400/30 to-cyan-400/20 border border-emerald-400/40 flex items-center justify-center text-emerald-200 font-semibold">
                  LS
                </div>
                <div>
                  <div className="text-sm font-semibold text-white">LaneSure Claims Assistant</div>
                  <div className="text-xs text-emerald-300/90 flex items-center gap-1.5">
                    <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
                    Online
                  </div>
                </div>
              </div>
              <div className="flex items-center gap-2.5">
                <button
                  type="button"
                  onClick={() => (voice.active ? voice.end() : voice.start())}
                  className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-medium border transition cursor-pointer ${
                    voice.active
                      ? "bg-rose-500/20 text-rose-200 border-rose-400/40 hover:bg-rose-500/30"
                      : "bg-emerald-500/15 text-emerald-300 border-emerald-400/35 hover:bg-emerald-500/25"
                  }`}
                  title="Start voice call"
                >
                  <Phone className="w-3.5 h-3.5" />
                  {voice.active ? "On Call" : "Voice Call"}
                </button>
                <span className={`hidden sm:inline-flex px-2.5 py-1 rounded-full text-xs border ${selectedRole.badgeColor}`}>
                  {selectedRole.title} · {userId}
                </span>
              </div>
            </header>

            {/* Message Feed */}
            <div className="flex-1 overflow-y-auto wa-pattern p-4 md:p-6 space-y-4">
              {messages.map((m) => {
                const isUser = m.sender === "user";
                return (
                  <div key={m.id} className={`flex ${isUser ? "justify-end" : "justify-start"}`}>
                    <div
                      className={`max-w-[85%] md:max-w-[72%] rounded-2xl px-4 py-3 text-sm leading-relaxed ${
                        isUser ? "bubble-out rounded-br-sm text-white" : "bubble-in rounded-bl-sm text-slate-100"
                      } ${m.error ? "border-rose-400/40 bg-rose-500/10" : ""}`}
                    >
                      {!isUser && m.refused && (
                        <div className="mb-2">
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium bg-rose-500/20 text-rose-200 border border-rose-400/35">
                            <ShieldAlert className="w-3 h-3" />
                            Access Restricted
                          </span>
                        </div>
                      )}

                      <p className="whitespace-pre-wrap">{m.text}</p>

                      {!isUser && m.sources && m.sources.length > 0 && (
                        <div className="mt-3 pt-2.5 border-t border-white/10">
                          <div className="text-[10px] uppercase tracking-wider text-slate-400 mb-1.5 flex items-center gap-1">
                            <BookOpen className="w-3 h-3" />
                            Sources
                          </div>
                          <div className="flex flex-wrap gap-1.5">
                            {m.sources.map((src, i) => (
                              <span
                                key={i}
                                className="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[11px] bg-black/30 text-cyan-200 border border-white/10"
                              >
                                <FileText className="w-3 h-3 text-cyan-300 shrink-0" />
                                {src}
                              </span>
                            ))}
                          </div>
                        </div>
                      )}

                      <div className="mt-1.5 flex items-center justify-end gap-1.5 text-[10px] text-slate-400">
                        <span>{m.time}</span>
                        {isUser && <CheckCheck className="w-3.5 h-3.5 text-emerald-300" />}
                      </div>
                    </div>
                  </div>
                );
              })}

              {loading && (
                <div className="flex justify-start">
                  <div className="bubble-in rounded-2xl rounded-bl-sm px-4 py-3 text-xs text-slate-300 flex items-center gap-2">
                    <span className="flex gap-1">
                      <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-bounce" />
                      <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-bounce [animation-delay:150ms]" />
                      <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-bounce [animation-delay:300ms]" />
                    </span>
                    Typing...
                  </div>
                </div>
              )}
              <div ref={bottomRef} />
            </div>

            {/* Composer or Active Voice Call Panel */}
            {voice.error && !voice.active && (
              <div className="px-4 py-2 text-xs text-rose-300 bg-rose-500/10 border-t border-rose-400/20">
                {voice.error}
              </div>
            )}
            {voice.active ? (
              <CallPanel
                state={voice.state}
                muted={voice.muted}
                remainingMs={voice.remainingMs}
                onToggleMute={voice.toggleMute}
                onEnd={voice.end}
              />
            ) : (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  sendQuestion();
                }}
                className="p-3 md:p-4 border-t border-white/10 bg-black/30 flex items-end gap-2.5"
              >
                <textarea
                  rows={1}
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey) {
                      e.preventDefault();
                      sendQuestion();
                    }
                  }}
                  placeholder="Type a message..."
                  className="flex-1 resize-none rounded-2xl bg-white/5 border border-white/15 px-4 py-3 text-sm text-white placeholder:text-slate-400 focus:outline-none focus:border-emerald-400/60"
                />
                <button
                  type="button"
                  onClick={() => voice.start()}
                  className="h-11 w-11 rounded-2xl bg-white/10 hover:bg-emerald-500/20 border border-white/15 hover:border-emerald-400/40 text-emerald-300 flex items-center justify-center transition cursor-pointer"
                  title="Start voice call"
                  aria-label="Start voice call"
                >
                  <Mic className="w-4 h-4" />
                </button>
                <button
                  type="submit"
                  disabled={loading || !input.trim()}
                  className="h-11 w-11 rounded-2xl bg-emerald-500 hover:bg-emerald-400 disabled:bg-white/10 disabled:text-slate-500 text-slate-950 flex items-center justify-center transition shadow-[0_0_20px_rgba(16,185,129,0.35)] cursor-pointer"
                  aria-label="Send message"
                >
                  <Send className="w-4 h-4" />
                </button>
              </form>
            )}
          </div>
        </section>
      ) : null}
    </main>
  );
}
