import { ApiError } from "../api";

export function Loading({ lines = 3, label = "Loading" }: { lines?: number; label?: string }) {
  return (
    <div aria-busy="true" aria-label={label} style={{ display: "grid", gap: 10, padding: "8px 0" }}>
      {Array.from({ length: lines }).map((_, i) => (
        <div key={i} className="skeleton" style={{ height: 14, width: `${90 - i * 12}%` }} />
      ))}
    </div>
  );
}

export function Failed({ error, what }: { error: unknown; what: string }) {
  const msg = error instanceof ApiError ? error.message : "The server did not answer.";
  return (
    <div className="err" role="alert">
      <b>Could not load {what}.</b>
      {msg} Try again in a moment; the free server sleeps when idle and takes about 30 seconds to wake.
    </div>
  );
}
