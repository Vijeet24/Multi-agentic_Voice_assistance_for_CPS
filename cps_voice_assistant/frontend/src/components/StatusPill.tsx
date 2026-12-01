type Props = {
  tone: "ok" | "warn" | "bad" | "neutral";
  label: string;
};

export function StatusPill({ tone, label }: Props) {
  return (
    <span className={`status status--${tone}`}>
      <span className="status__dot" aria-hidden />
      {label}
    </span>
  );
}
