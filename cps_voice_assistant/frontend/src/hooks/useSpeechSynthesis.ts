import { useCallback, useEffect, useRef, useState } from "react";

/** Split text into sentence-sized pieces: browsers cut off long single utterances. */
function toChunks(text: string, max = 220): string[] {
  const sentences = text.match(/[^.!?]+[.!?]*\s*/g) ?? [text];
  const chunks: string[] = [];
  let current = "";
  for (const sentence of sentences) {
    if (current && (current + sentence).length > max) {
      chunks.push(current.trim());
      current = "";
    }
    current += sentence;
  }
  if (current.trim()) chunks.push(current.trim());
  return chunks;
}

/** Prefer a natural-sounding voice when the browser offers one. */
function pickVoice(lang: string): SpeechSynthesisVoice | null {
  const voices = window.speechSynthesis.getVoices().filter((v) => v.lang.startsWith(lang.slice(0, 2)));
  const preferred = ["Natural", "Neural", "Google US English", "Aria", "Jenny", "Samantha"];
  for (const name of preferred) {
    const match = voices.find((v) => v.name.includes(name));
    if (match) return match;
  }
  return voices.find((v) => v.lang === lang) ?? voices[0] ?? null;
}

export function useSpeechSynthesis(lang = "en-US") {
  const supported = typeof window !== "undefined" && "speechSynthesis" in window;
  const [muted, setMutedState] = useState(() => {
    try {
      return localStorage.getItem("cps-muted") === "1";
    } catch {
      return false;
    }
  });
  const [speaking, setSpeaking] = useState(false);
  const [paused, setPaused] = useState(false);
  const [lastSpokenText, setLastSpokenText] = useState("");
  const mutedRef = useRef(muted);
  const generationRef = useRef(0);
  const voiceRef = useRef<SpeechSynthesisVoice | null>(null);

  useEffect(() => {
    if (!supported) return;
    const load = () => {
      voiceRef.current = pickVoice(lang);
    };
    load();
    window.speechSynthesis.addEventListener("voiceschanged", load);
    return () => window.speechSynthesis.removeEventListener("voiceschanged", load);
  }, [lang, supported]);

  const setMuted = useCallback((value: boolean) => {
    mutedRef.current = value;
    setMutedState(value);
    try {
      localStorage.setItem("cps-muted", value ? "1" : "0");
    } catch {
      /* storage unavailable */
    }
    if (value && supported) {
      generationRef.current += 1;
      window.speechSynthesis.cancel();
      setSpeaking(false);
      setPaused(false);
    }
  }, [supported]);

  const stop = useCallback(() => {
    if (!supported) return;
    generationRef.current += 1;
    window.speechSynthesis.cancel();
    setSpeaking(false);
    setPaused(false);
  }, [supported]);

  /** Speak `text`; `onDone` runs when it has been read out (or straight away when muted). */
  const speak = useCallback(
    (text: string, onDone?: () => void) => {
      if (!text.trim()) {
        onDone?.();
        return;
      }
      setLastSpokenText(text);
      if (!supported || mutedRef.current) {
        if (onDone) window.setTimeout(onDone, 300);
        return;
      }
      generationRef.current += 1;
      const generation = generationRef.current;
      window.speechSynthesis.cancel();
      const chunks = toChunks(text);
      setSpeaking(true);
      setPaused(false);
      chunks.forEach((chunk, index) => {
        const utterance = new SpeechSynthesisUtterance(chunk);
        utterance.lang = lang;
        utterance.rate = 1.03;
        if (voiceRef.current) utterance.voice = voiceRef.current;
        const finish = () => {
          if (generation !== generationRef.current) return;
          if (index === chunks.length - 1) {
            setSpeaking(false);
            setPaused(false);
            onDone?.();
          }
        };
        utterance.onend = finish;
        utterance.onerror = finish;
        window.speechSynthesis.speak(utterance);
      });
    },
    [lang, supported],
  );

  const pause = useCallback(() => {
    if (!supported) return;
    window.speechSynthesis.pause();
    setPaused(true);
  }, [supported]);

  const resume = useCallback(() => {
    if (!supported) return;
    window.speechSynthesis.resume();
    setPaused(false);
  }, [supported]);

  useEffect(() => () => stop(), [stop]);

  return {
    supported,
    muted,
    setMuted,
    speaking,
    paused,
    lastSpokenText,
    speak,
    stop,
    pause,
    resume,
  };
}
