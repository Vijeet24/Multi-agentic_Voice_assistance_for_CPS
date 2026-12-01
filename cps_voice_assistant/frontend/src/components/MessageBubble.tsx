import { useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { ChatMessage } from "../types";
import { CopyIcon, SpeakerIcon } from "./Icons";

type Props = {
  message: ChatMessage;
  onCopy: (content: string) => void;
  onSpeak: (content: string) => void;
  onGrow?: () => void;
};

const AGENT_INITIALS: Record<string, string> = {
  connection: "NW",
  software: "SW",
  maintenance: "MT",
  realtime: "RT",
  historical: "HS",
  visualization: "VZ",
};

function shortSource(path: string): string {
  return path.split("/").pop() ?? path;
}

/** Reveal a fresh answer progressively so it reads like it is being said. */
function useTypewriter(text: string, enabled: boolean, onGrow?: () => void): string {
  const [shown, setShown] = useState(enabled ? 0 : text.length);
  useEffect(() => {
    if (shown >= text.length) return;
    const step = Math.max(2, Math.ceil(text.length / 140));
    const id = window.setTimeout(() => {
      setShown((value) => Math.min(text.length, value + step));
      onGrow?.();
    }, 16);
    return () => window.clearTimeout(id);
  }, [shown, text, onGrow]);
  return shown >= text.length ? text : text.slice(0, shown);
}

export function MessageBubble({ message, onCopy, onSpeak, onGrow }: Props) {
  const isUser = message.role === "user";
  const text = useTypewriter(message.content, Boolean(message.fresh) && !isUser, onGrow);
  const typing = text.length < message.content.length;
  useEffect(() => {
    // The footer appears once typing ends; keep it in view.
    if (!typing) onGrow?.();
  }, [typing, onGrow]);
  // Charts the assistant produced but did not embed in the answer text.
  const extraCharts = (message.charts ?? []).filter((url) => !message.content.includes(url));
  const agentKey = (message.agent ?? "").split(",")[0];
  const initials = AGENT_INITIALS[agentKey] ?? "AI";

  if (isUser) {
    return (
      <article className="msg msg--user">
        <div className="msg__bubble">
          <p>{message.content}</p>
        </div>
        <time className="msg__time">{new Date(message.timestamp).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</time>
      </article>
    );
  }

  return (
    <article className={`msg msg--assistant${message.error ? " msg--error" : ""}`}>
      <div className={`avatar avatar--${agentKey || "assistant"}`} aria-hidden>
        {initials}
      </div>
      <div className="msg__main">
        <div className="msg__meta">
          <span className="msg__name">{message.roleName ?? "CPS Assistant"}</span>
          <time>{new Date(message.timestamp).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</time>
          {message.mode && (
            <span className={`tag tag--${message.mode}`}>
              {message.mode === "crewai" ? "CrewAI" : "Offline"}
            </span>
          )}
        </div>
        <div className={`msg__bubble${typing ? " is-typing" : ""}`}>
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{text}</ReactMarkdown>
          {!typing && extraCharts.map((url) => <img key={url} src={url} alt="Historical chart" />)}
        </div>
        {!typing && (
          <div className="msg__footer">
            {message.sources && message.sources.length > 0 && (
              <div className="msg__sources" title={message.sources.join("\n")}>
                {message.sources.slice(0, 3).map((source) => (
                  <span key={source} className="source-chip">
                    {shortSource(source)}
                  </span>
                ))}
                {message.sources.length > 3 && (
                  <span className="source-chip">+{message.sources.length - 3}</span>
                )}
              </div>
            )}
            <div className="msg__actions">
              <button type="button" className="icon-btn" onClick={() => onSpeak(message.content)} title="Read aloud" aria-label="Read aloud">
                <SpeakerIcon size={15} />
              </button>
              <button type="button" className="icon-btn" onClick={() => onCopy(message.content)} title="Copy" aria-label="Copy answer">
                <CopyIcon size={15} />
              </button>
              {typeof message.durationMs === "number" && (
                <span className="msg__duration">
                  {message.durationMs < 1000
                    ? `${message.durationMs} ms`
                    : `${(message.durationMs / 1000).toFixed(1)} s`}
                </span>
              )}
            </div>
          </div>
        )}
      </div>
    </article>
  );
}
