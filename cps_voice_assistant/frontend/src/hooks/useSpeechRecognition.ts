import { useCallback, useEffect, useRef, useState } from "react";
import type { VoiceState } from "../types";

type SpeechRecognitionLike = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  start: () => void;
  stop: () => void;
  abort: () => void;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
};

type SpeechRecognitionEventLike = {
  resultIndex: number;
  results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }>;
};

type Options = {
  /** Pause (ms) after the last word that counts as "the user finished the question". */
  silenceMs?: number;
  /** Called once per listening session with the full utterance. */
  onFinal?: (text: string) => void;
};

function getSpeechRecognitionCtor(): (new () => SpeechRecognitionLike) | null {
  const w = window as Window & {
    SpeechRecognition?: new () => SpeechRecognitionLike;
    webkitSpeechRecognition?: new () => SpeechRecognitionLike;
  };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

export function voiceStateFromFlags(flags: {
  isListening: boolean;
  isProcessing: boolean;
  isSpeaking: boolean;
  hasError: boolean;
}): VoiceState {
  if (flags.isListening) return "listening";
  if (flags.isProcessing) return "processing";
  if (flags.isSpeaking) return "speaking";
  if (flags.hasError) return "error";
  return "idle";
}

/**
 * Browser speech recognition that ends the turn by itself: after the speaker pauses for
 * `silenceMs`, the whole utterance is handed to `onFinal` and the microphone closes.
 */
export function useSpeechRecognition(lang = "en-US", options: Options = {}) {
  const Ctor = getSpeechRecognitionCtor();
  const supported = Boolean(Ctor);
  const silenceMs = options.silenceMs ?? 1300;

  const recRef = useRef<SpeechRecognitionLike | null>(null);
  const onFinalRef = useRef(options.onFinal);
  onFinalRef.current = options.onFinal;
  const finalRef = useRef("");
  const interimRef = useRef("");
  const timerRef = useRef<number | undefined>(undefined);
  const deliveredRef = useRef(true);
  const activeRef = useRef(false);

  const [isListening, setIsListening] = useState(false);
  const [transcript, setTranscript] = useState("");
  const [interimTranscript, setInterimTranscript] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [permission, setPermission] = useState<
    "unknown" | "granted" | "denied" | "unavailable"
  >(supported ? "unknown" : "unavailable");

  const deliver = useCallback(() => {
    window.clearTimeout(timerRef.current);
    if (deliveredRef.current) return;
    const text = `${finalRef.current} ${interimRef.current}`.replace(/\s+/g, " ").trim();
    if (!text) return;
    deliveredRef.current = true;
    try {
      recRef.current?.stop();
    } catch {
      /* already stopped */
    }
    onFinalRef.current?.(text);
  }, []);
  const deliverRef = useRef(deliver);
  deliverRef.current = deliver;

  useEffect(() => {
    if (!Ctor) return;
    const rec = new Ctor();
    rec.lang = lang;
    rec.continuous = true;
    rec.interimResults = true;
    rec.onresult = (event) => {
      let finalText = "";
      let interim = "";
      for (let i = 0; i < event.results.length; i += 1) {
        const piece = event.results[i][0].transcript;
        if (event.results[i].isFinal) finalText += piece;
        else interim += piece;
      }
      finalRef.current = finalText.trim();
      interimRef.current = interim.trim();
      setTranscript(finalRef.current);
      setInterimTranscript(interimRef.current);
      window.clearTimeout(timerRef.current);
      timerRef.current = window.setTimeout(() => deliverRef.current(), silenceMs);
    };
    rec.onerror = (event) => {
      if (event.error === "not-allowed" || event.error === "service-not-allowed") {
        setPermission("denied");
        setError("Microphone permission denied");
      } else if (event.error !== "no-speech" && event.error !== "aborted") {
        setError(`Speech recognition: ${event.error}`);
      }
    };
    rec.onend = () => {
      activeRef.current = false;
      window.clearTimeout(timerRef.current);
      setIsListening(false);
      // The browser ended the session (long pause, network): send what was heard.
      deliverRef.current();
      deliveredRef.current = true;
      setInterimTranscript("");
    };
    recRef.current = rec;
    return () => {
      window.clearTimeout(timerRef.current);
      rec.onresult = null;
      rec.onerror = null;
      rec.onend = null;
      rec.abort();
    };
  }, [Ctor, lang, silenceMs]);

  const startListening = useCallback(() => {
    if (!recRef.current || activeRef.current) return;
    setError(null);
    finalRef.current = "";
    interimRef.current = "";
    setTranscript("");
    setInterimTranscript("");
    deliveredRef.current = false;
    try {
      recRef.current.start();
      activeRef.current = true;
      setIsListening(true);
      if (permission !== "denied") setPermission("granted");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start microphone");
    }
  }, [permission]);

  /** Finish now and send whatever was heard. */
  const stopListening = useCallback(() => {
    deliver();
    try {
      recRef.current?.stop();
    } catch {
      /* already stopped */
    }
  }, [deliver]);

  /** Close the microphone and drop what was heard. */
  const cancelListening = useCallback(() => {
    deliveredRef.current = true;
    window.clearTimeout(timerRef.current);
    recRef.current?.abort();
    activeRef.current = false;
    setIsListening(false);
    setTranscript("");
    setInterimTranscript("");
  }, []);

  return {
    supported,
    permission,
    isListening,
    transcript,
    interimTranscript,
    error,
    startListening,
    stopListening,
    cancelListening,
  };
}
