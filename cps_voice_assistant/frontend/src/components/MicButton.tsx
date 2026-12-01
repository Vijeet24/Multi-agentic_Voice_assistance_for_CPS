import type { VoiceState } from "../types";
import { MicIcon, StopIcon } from "./Icons";

type Props = {
  state: VoiceState;
  onClick: () => void;
  disabled?: boolean;
};

const LABELS: Record<VoiceState, string> = {
  idle: "Start speaking",
  listening: "Finish and send",
  processing: "Thinking",
  speaking: "Interrupt and speak",
  error: "Try the microphone again",
};

export function MicButton({ state, onClick, disabled }: Props) {
  return (
    <button
      type="button"
      className={`mic-btn mic-btn--${state}`}
      onClick={onClick}
      disabled={disabled}
      aria-label={LABELS[state]}
      title={LABELS[state]}
    >
      <span className="mic-btn__pulse" aria-hidden />
      {state === "listening" ? <StopIcon size={18} /> : <MicIcon size={20} />}
    </button>
  );
}
