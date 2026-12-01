import { FormEvent, KeyboardEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { fetchHealth, fetchRealtime, submitQuery } from "./api";
import {
  CloseIcon,
  MenuIcon,
  MoonIcon,
  MutedIcon,
  PauseIcon,
  PlayIcon,
  PlusIcon,
  SendIcon,
  SpeakerIcon,
  StopIcon,
  SunIcon,
  WaveIcon,
} from "./components/Icons";
import { MessageBubble } from "./components/MessageBubble";
import { MicButton } from "./components/MicButton";
import { StatusPill } from "./components/StatusPill";
import { SUGGESTED_QUERIES } from "./config/suggestedQueries";
import { useSpeechRecognition, voiceStateFromFlags } from "./hooks/useSpeechRecognition";
import { useSpeechSynthesis } from "./hooks/useSpeechSynthesis";
import type { ChatMessage, HealthStatus, RealtimeSnapshot } from "./types";

/** Turn the Markdown answer into text that sounds natural when read aloud. */
function toSpeech(markdown: string): string {
  return markdown
    .replace(/```[\s\S]*?```/g, " (details shown on screen) ")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, " The chart is on screen. ")
    .replace(/^\|.*\|$/gm, "")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/^\s*[-*]\s+/gm, "")
    .replace(/[*_`#>]/g, "")
    .replace(/\bUTC\b/g, "U T C")
    .replace(/\n{2,}/g, ". ")
    .replace(/\n/g, ". ")
    .replace(/([.!?:])\s*\./g, "$1")
    .replace(/\s+/g, " ")
    .trim();
}

function createId(): string {
  return `${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
}

function readSetting(key: string, fallback: string): string {
  try {
    return localStorage.getItem(key) ?? fallback;
  } catch {
    return fallback;
  }
}

function writeSetting(key: string, value: string) {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* storage unavailable */
  }
}

function greeting(): string {
  const hour = new Date().getHours();
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

type Theme = "dark" | "light";

export default function App() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [isProcessing, setIsProcessing] = useState(false);
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [realtime, setRealtime] = useState<RealtimeSnapshot | null>(null);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [handsFree, setHandsFree] = useState(() => readSetting("cps-handsfree", "1") === "1");
  const [theme, setTheme] = useState<Theme>(() => {
    // Classic blue (light) is the default look; dark is opt-in from the header toggle.
    return readSetting("cps-theme-v2", "light") === "dark" ? "dark" : "light";
  });

  const threadRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const processingRef = useRef(false);
  const handsFreeRef = useRef(handsFree);
  const conversationRef = useRef<string | null>(null);
  const stickToBottom = useRef(true);
  const askRef = useRef<(query: string) => void>(() => undefined);

  const tts = useSpeechSynthesis("en-US");
  const speech = useSpeechRecognition("en-US", {
    silenceMs: 1300,
    onFinal: (text) => askRef.current(text),
  });

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    writeSetting("cps-theme-v2", theme);
  }, [theme]);

  useEffect(() => {
    handsFreeRef.current = handsFree;
    writeSetting("cps-handsfree", handsFree ? "1" : "0");
  }, [handsFree]);

  const voiceState = voiceStateFromFlags({
    isListening: speech.isListening,
    isProcessing,
    isSpeaking: tts.speaking,
    hasError: Boolean(speech.error),
  });

  const backendTone = useMemo(() => {
    if (healthError) return "bad" as const;
    if (!health) return "neutral" as const;
    if (health.agent_system === "ready") return "ok" as const;
    return "warn" as const;
  }, [health, healthError]);

  const refreshHealth = useCallback(async () => {
    try {
      setHealth(await fetchHealth());
      setHealthError(null);
    } catch (err) {
      setHealth(null);
      setHealthError(err instanceof Error ? err.message : "Backend unreachable");
    }
  }, []);

  const refreshRealtime = useCallback(async () => {
    try {
      setRealtime(await fetchRealtime());
    } catch {
      setRealtime(null);
    }
  }, []);

  useEffect(() => {
    void refreshHealth();
    void refreshRealtime();
    const id = window.setInterval(() => {
      void refreshHealth();
      void refreshRealtime();
    }, 5000);
    return () => window.clearInterval(id);
  }, [refreshHealth, refreshRealtime]);

  const scrollToBottom = useCallback((force = false) => {
    const el = threadRef.current;
    if (!el || (!force && !stickToBottom.current)) return;
    el.scrollTop = el.scrollHeight;
  }, []);

  useEffect(() => {
    scrollToBottom(true);
  }, [messages.length, isProcessing, scrollToBottom]);

  const onThreadScroll = () => {
    const el = threadRef.current;
    if (!el) return;
    stickToBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  };

  const flash = (text: string) => {
    setNotice(text);
    window.setTimeout(() => setNotice(null), 1800);
  };

  /** After an answer has been read out, reopen the mic in hands-free mode. */
  const continueConversation = useCallback(() => {
    if (handsFreeRef.current && !processingRef.current) {
      speech.startListening();
    }
  }, [speech]);

  const askAgents = useCallback(
    async (rawQuery: string) => {
      const query = rawQuery.trim();
      if (!query || processingRef.current) return;

      processingRef.current = true;
      setIsProcessing(true);
      tts.stop();
      stickToBottom.current = true;
      setMessages((prev) => [
        ...prev,
        { id: createId(), role: "user", content: query, timestamp: new Date().toISOString() },
      ]);
      setDraft("");

      let spoken = "";
      try {
        const result = await submitQuery(query, conversationRef.current);
        if (result.conversation_id) {
          conversationRef.current = result.conversation_id;
          setConversationId(result.conversation_id);
        }
        setMessages((prev) => [
          ...prev,
          {
            id: createId(),
            role: "assistant",
            content: result.answer,
            timestamp: new Date().toISOString(),
            durationMs: result.duration_ms,
            agent: result.agent,
            roleName: result.role,
            sources: result.sources,
            charts: result.charts,
            mode: result.mode,
            fresh: true,
          },
        ]);
        spoken = toSpeech(result.answer);
      } catch (err) {
        const message = err instanceof Error ? err.message : "Request failed";
        setMessages((prev) => [
          ...prev,
          {
            id: createId(),
            role: "assistant",
            content: `Sorry, I couldn't get an answer just now (${message}). Could you try asking again?`,
            timestamp: new Date().toISOString(),
            error: true,
            fresh: true,
          },
        ]);
      } finally {
        processingRef.current = false;
        setIsProcessing(false);
        void refreshHealth();
      }
      if (spoken) tts.speak(spoken, continueConversation);
      else continueConversation();
    },
    [continueConversation, refreshHealth, tts],
  );
  askRef.current = (query) => void askAgents(query);

  const onSubmit = (event?: FormEvent) => {
    event?.preventDefault();
    if (speech.isListening) speech.cancelListening();
    void askAgents(draft);
  };

  const onComposerKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      if (!isProcessing) onSubmit();
    }
  };

  const onMicClick = () => {
    if (speech.isListening) {
      speech.stopListening();
      return;
    }
    if (isProcessing) return;
    tts.stop(); // barge in: stop reading the answer and listen
    speech.startListening();
  };

  const newConversation = () => {
    tts.stop();
    speech.cancelListening();
    setMessages([]);
    setDraft("");
    setConversationId(null);
    conversationRef.current = null;
    setSidebarOpen(false);
  };

  const toggleHandsFree = () => {
    const next = !handsFree;
    setHandsFree(next);
    handsFreeRef.current = next;
    if (!next && speech.isListening) speech.cancelListening();
    if (next && !isProcessing && !tts.speaking && !speech.isListening && speech.supported) {
      speech.startListening();
    }
  };

  const onCopy = async (content: string) => {
    try {
      await navigator.clipboard.writeText(content);
      flash("Copied to clipboard");
    } catch {
      flash("Copy failed");
    }
  };

  const onSpeak = (content: string) => {
    speech.cancelListening();
    tts.speak(toSpeech(content));
  };

  const askSuggestion = (query: string) => {
    setSidebarOpen(false);
    void askAgents(query);
  };

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 180)}px`;
  }, [draft]);

  const liveTranscript = [speech.transcript, speech.interimTranscript].filter(Boolean).join(" ");
  const lastAssistant = [...messages].reverse().find((m) => m.role === "assistant");
  const realtimeTopics = Object.keys(realtime?.topics ?? {});

  const statusLine = (() => {
    if (speech.isListening) return liveTranscript ? liveTranscript : "Listening… just pause when you're done.";
    if (isProcessing) return "Thinking it through with the specialists…";
    if (tts.speaking) return "Speaking… tap the mic to interrupt.";
    if (speech.error) return speech.error;
    if (!speech.supported) return "Voice isn't supported in this browser. Typing works everywhere.";
    return handsFree
      ? "Hands-free is on. Tap the mic and we can talk back and forth."
      : "Tap the mic and ask your question. It sends when you pause.";
  })();

  return (
    <div className="app">
      <div
        className={`scrim${sidebarOpen ? " is-open" : ""}`}
        onClick={() => setSidebarOpen(false)}
        aria-hidden
      />
      <aside className={`sidebar${sidebarOpen ? " is-open" : ""}`} aria-label="Assistant controls">
        <div className="sidebar__top">
          <div className="brand">
            <div className="brand__logo">
              <img src="/logo.png" alt="I-CPS Lab, Polytechnique Montréal" />
            </div>
            <div>
              <p className="brand__name">CPS Voice Assistant</p>
              <p className="brand__org">I-CPS Lab · Polytechnique Montréal</p>
            </div>
          </div>
          <button type="button" className="icon-btn sidebar__close" onClick={() => setSidebarOpen(false)} aria-label="Close menu">
            <CloseIcon />
          </button>
        </div>

        <button type="button" className="new-chat" onClick={newConversation}>
          <PlusIcon size={16} /> New conversation
        </button>

        <section className="panel">
          <h2 className="panel__title">Voice</h2>
          <label className="switch">
            <input type="checkbox" checked={handsFree} onChange={toggleHandsFree} />
            <span className="switch__track" aria-hidden />
            <span className="switch__text">
              <strong>Hands-free conversation</strong>
              <small>Listens again after each answer</small>
            </span>
          </label>
          <div className="voice-row">
            <button
              type="button"
              className={`chip-btn${tts.muted ? " is-active" : ""}`}
              onClick={() => tts.setMuted(!tts.muted)}
              disabled={!tts.supported}
            >
              {tts.muted ? <MutedIcon size={15} /> : <SpeakerIcon size={15} />}
              {tts.muted ? "Muted" : "Voice on"}
            </button>
            {tts.speaking && !tts.paused && (
              <button type="button" className="chip-btn" onClick={tts.pause}>
                <PauseIcon size={15} /> Pause
              </button>
            )}
            {tts.paused && (
              <button type="button" className="chip-btn" onClick={tts.resume}>
                <PlayIcon size={15} /> Resume
              </button>
            )}
            {(tts.speaking || tts.paused) && (
              <button type="button" className="chip-btn" onClick={tts.stop}>
                <StopIcon size={15} /> Stop
              </button>
            )}
            {!tts.speaking && !tts.paused && lastAssistant && (
              <button type="button" className="chip-btn" onClick={() => onSpeak(lastAssistant.content)}>
                <WaveIcon size={15} /> Replay
              </button>
            )}
          </div>
        </section>

        <section className="panel">
          <h2 className="panel__title">System</h2>
          <div className="status-list">
            <StatusPill
              tone={backendTone}
              label={
                healthError
                  ? "Backend offline"
                  : health?.agent_system === "ready"
                    ? `Agents ready · ${health.mode === "crewai" ? "CrewAI" : "Offline engine"}`
                    : health
                      ? "Agents degraded"
                      : "Checking agents…"
              }
            />
            <StatusPill
              tone={realtime?.connected ? "ok" : realtime?.live ? "warn" : "neutral"}
              label={
                realtime?.connected
                  ? "Live feed connected"
                  : realtime?.live
                    ? `Last live snapshot · ${realtimeTopics.length} topics`
                    : "Live feed waiting"
              }
            />
            <StatusPill
              tone={!speech.supported || speech.permission === "denied" ? "bad" : speech.permission === "granted" ? "ok" : "neutral"}
              label={
                !speech.supported
                  ? "Mic unsupported"
                  : speech.permission === "denied"
                    ? "Mic blocked"
                    : speech.permission === "granted"
                      ? "Mic ready"
                      : "Mic not used yet"
              }
            />
          </div>
        </section>

        <section className="panel panel--grow">
          <h2 className="panel__title">Try asking</h2>
          <div className="suggestion-list">
            {SUGGESTED_QUERIES.map((item) => (
              <button
                key={item.label}
                type="button"
                className="suggestion-link"
                disabled={isProcessing}
                onClick={() => askSuggestion(item.query)}
              >
                {item.label}
              </button>
            ))}
          </div>
        </section>

        <p className="sidebar__foot">
          Read-only: answers come from each specialist's own data, and this assistant never sends
          commands to the PLC.
        </p>
      </aside>

      <main className="chat">
        <header className="chat__header">
          <button type="button" className="icon-btn menu-btn" onClick={() => setSidebarOpen(true)} aria-label="Open menu">
            <MenuIcon />
          </button>
          <div className="chat__title">
            <h1>{messages.length ? "Lab conversation" : "CPS Voice Assistant"}</h1>
            <p>
              {conversationId
                ? `${messages.filter((m) => m.role === "user").length} question${messages.filter((m) => m.role === "user").length === 1 ? "" : "s"} in this conversation`
                : "Ask about the network, software, maintenance or live status"}
            </p>
          </div>
          <button
            type="button"
            className="icon-btn"
            onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
            aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
            title={theme === "dark" ? "Light theme" : "Dark theme"}
          >
            {theme === "dark" ? <SunIcon /> : <MoonIcon />}
          </button>
        </header>

        <div className="thread" ref={threadRef} onScroll={onThreadScroll} aria-live="polite">
          <div className="thread__inner">
            {messages.length === 0 && (
              <div className="welcome">
                <div className="welcome__orb" aria-hidden>
                  <MicButton state={voiceState} onClick={onMicClick} disabled={!speech.supported} />
                </div>
                <h2>{greeting()}! How can I help in the lab today?</h2>
                <p>
                  Just talk to me like you would a colleague. I'll listen until you pause, answer
                  out loud, and keep track of the conversation so you can ask follow-ups like
                  <em> "what about RFID 2?"</em> or <em>"tell me more"</em>.
                </p>
                <div className="welcome__grid">
                  {SUGGESTED_QUERIES.slice(0, 4).map((item) => (
                    <button
                      key={item.label}
                      type="button"
                      className="suggestion-card"
                      disabled={isProcessing}
                      onClick={() => askSuggestion(item.query)}
                    >
                      <span className="suggestion-card__group">{item.group}</span>
                      <span>{item.label}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            {messages.map((message) => (
              <MessageBubble
                key={message.id}
                message={message}
                onCopy={onCopy}
                onSpeak={onSpeak}
                onGrow={scrollToBottom}
              />
            ))}

            {isProcessing && (
              <div className="msg msg--assistant" role="status">
                <div className="avatar" aria-hidden>
                  AI
                </div>
                <div className="msg__main">
                  <div className="msg__bubble thinking">
                    <span className="dots" aria-hidden>
                      <i />
                      <i />
                      <i />
                    </span>
                    <span className="sr-only">Thinking</span>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>

        <footer className="dock">
          <div className={`voice-strip voice-strip--${voiceState}`}>
            <span className="voice-strip__bars" aria-hidden>
              <i />
              <i />
              <i />
              <i />
              <i />
            </span>
            <span className="voice-strip__text">{statusLine}</span>
            {notice && <span className="voice-strip__notice">{notice}</span>}
          </div>
          <form className="composer" onSubmit={onSubmit}>
            <label htmlFor="query-input" className="sr-only">
              Message
            </label>
            <textarea
              id="query-input"
              ref={textareaRef}
              rows={1}
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={onComposerKey}
              placeholder={isProcessing ? "You can type your next question…" : "Ask anything about the lab…"}
            />
            <MicButton
              state={voiceState}
              onClick={onMicClick}
              disabled={!speech.supported || (isProcessing && !speech.isListening)}
            />
            <button
              type="submit"
              className="send-btn"
              disabled={isProcessing || !draft.trim()}
              aria-label="Send"
              title="Send (Enter)"
            >
              <SendIcon />
            </button>
          </form>
          <p className="dock__hint">
            Enter to send · Shift+Enter for a new line · {handsFree ? "Hands-free on" : "Hands-free off"}
          </p>
        </footer>
      </main>
    </div>
  );
}
