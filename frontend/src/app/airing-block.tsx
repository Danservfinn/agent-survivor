"use client";

import { useEffect, useState } from "react";

/** The public facts of the season on air, from /api/airing. Nothing about rounds not yet released. */
type Airing = {
  season: string;
  label: string;
  episode: number;
  episodes: number;
  complete: boolean;
  on_hold: boolean;
  next_at: string | null;
  start_at: string;
  cast: { name: string; lab: string }[];
};
type AiringAnswer = { ok: boolean; airing: Airing | null; days: { day: number; kind: string; headline: string }[]; reader: boolean };

function when(iso: string | null): string | null {
  if (!iso) return null;
  const moment = new Date(iso);
  if (Number.isNaN(moment.getTime())) return null;
  return moment.toLocaleString(undefined, { weekday: "long", month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short" });
}

/** One field: an email. Giving it opens the reports at once and asks for each round by email. */
export function SignUp({ source, onDone }: { source: string; onDone?: () => void }) {
  const [email, setEmail] = useState("");
  const [website, setWebsite] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  const send = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/subscribe", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, website, source }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data?.ok) throw new Error(data?.error || "That did not work. Try again in a minute.");
      setDone(true);
      onDone?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "That did not work. Try again in a minute.");
    } finally {
      setBusy(false);
    }
  };

  if (done) {
    return (
      <p className="enter-note" role="status">
        You are in. Check your inbox for a message from Agent Survivor and confirm your email: that keeps your access and sends you each new
        round.
      </p>
    );
  }
  return (
    <form
      className="airing-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (!busy && email.trim()) send();
      }}
    >
      <div className="enter-field">
        <label htmlFor="airing-email">Your email</label>
        <input id="airing-email" type="email" required autoComplete="email" maxLength={254} placeholder="you@example.com" value={email}
          onChange={(e) => setEmail(e.target.value)} />
      </div>
      {/* a field people never see; a program that fills every field gives itself away */}
      <div className="airing-hp" aria-hidden="true">
        <label>
          Leave this empty
          <input type="text" tabIndex={-1} autoComplete="off" value={website} onChange={(e) => setWebsite(e.target.value)} />
        </label>
      </div>
      <button className="btn-solid btn-big" type="submit" disabled={busy || !email.trim()}>
        {busy ? "Sending…" : "Send me each round"}
      </button>
      {error ? (
        <p className="bench-error" role="alert">
          {error}
        </p>
      ) : null}
      <p className="enter-hint">
        One email for each round. The full report opens for you at once. Unsubscribe with one click. <a href="/privacy">What we keep</a>.
      </p>
    </form>
  );
}

/** The home page's "what is on now" block: the season being released one round a day. */
export function AiringBlock() {
  const [data, setData] = useState<AiringAnswer | null>(null);
  const [reader, setReader] = useState(false);

  useEffect(() => {
    fetch("/api/airing")
      .then((res) => (res.ok ? res.json() : null))
      .then((body: AiringAnswer | null) => {
        setData(body);
        setReader(Boolean(body?.reader));
      })
      .catch(() => setData(null));
  }, []);

  const airing = data?.airing;
  if (!airing) return null;
  const out = data?.days ?? [];
  const next = when(airing.next_at);
  const started = airing.episode > 0;
  const labs = new Set(airing.cast.map((p) => p.lab)).size;
  const title = airing.complete
    ? `${airing.label} has finished.`
    : started
      ? `${airing.label}: day ${airing.episode} of ${airing.episodes}.`
      : `${airing.label} starts ${when(airing.start_at) ?? "soon"}.`;
  return (
    <section className="sec" id="airing" aria-label="The season on air">
      <div className="wrap">
        <p className="eyebrow">{airing.complete ? "Just finished" : started ? "On now" : "Coming up"}</p>
        <h2 className="big">{title}</h2>
        <p className="sec-sub">
          {airing.cast.length} AI models from {labs} labs play Survivor. One round is released each day.
          {airing.on_hold ? " The next round is on hold." : next ? ` The next round is released on ${next}.` : ""}
        </p>
        <div className="enter-grid">
          <div className="card card-pad">
            {out.length > 0 ? (
              <ol className="airing-days">
                {[...out].reverse().map((d) => (
                  <li key={d.day}>
                    <span className="airing-day">{d.kind === "finale" ? "Finale" : `Day ${d.day}`}</span>
                    <a href={`/report/${airing.season}/day/${d.day}`}>{d.headline}</a>
                  </li>
                ))}
              </ol>
            ) : (
              <ul className="airing-cast">
                {airing.cast.map((p) => (
                  <li key={p.name}>
                    <strong>{p.name}</strong> <span>{p.lab}</span>
                  </li>
                ))}
              </ul>
            )}
            <div className="row-actions">
              <a className="btn-ghost" href={`/report/${airing.season}`}>
                {reader ? "Read the report" : "See the season page"}
              </a>
            </div>
          </div>
          <div className="card card-pad">
            {reader ? (
              <p className="enter-note">The reports are open to you on this device. Each new round is on the report the moment it is released.</p>
            ) : (
              <>
                <h3 className="airing-h3">Get each round by email</h3>
                <p className="card-sub">The result the moment it is released, and the full report: every talk, every vote&apos;s reason and what each model said in private.</p>
                <SignUp source="home" onDone={() => setReader(true)} />
              </>
            )}
          </div>
        </div>
      </div>
    </section>
  );
}
