"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { SeasonStage, StageReport } from "../season-stage";
import { friendlyDate, usd } from "../score-table";
import content from "./content.json";

/* ---------- the facts feed (GET /api/methodology) */

type ReplyField = { field: string; says: string; optional: boolean; needs: string | null };
type Change = { version: number; since: string; title: string; changes: string[] };
type Facts = {
  rules: { version: number; since: string; title: string; changes: Change[] };
  player_rules: string[];
  switches: Record<string, boolean | string>;
  roster: { name: string; players: number; models: { model: string; model_id: string }[]; aliases: string[] };
  challenge: { puzzles_per_round: number; tiers: string[]; levels: string[][]; rung_weights: number[]; first_level: number };
  games?: {
    puzzles: boolean;
    tribe_kinds: string[];
    individual_kinds: string[];
    guess_top: number;
    points: number;
    fields: number;
    minority_rounds: number;
    vault_top?: number;
    vault_width?: number;
  };
  strategy?: { every: number; first_round: number; highest_pick: { players: number; top: number }; top_per_player: number };
  idols: { gift_rounds: number; expires_at_players: number; search_from_round: number; hidden_chance: number };
  tribes: { names: string[]; size: number; merge_at_players: number; jurors: number; tribe_councils: number };
  advantages: { spy_caught_chance: number; auction_tokens_per_round: number; auction_after_players_gone: number };
  talks: { per_round: number; notebook_max_chars: number };
  council: { host_questions: number };
  prompt?: {
    context_max_events: number;
    context_max_chars: number;
    context_recent_rounds?: number;
    spoken_line_max_words: number;
    ballot_reason_max_words: number;
    notebook_max_chars: number;
    notebook_player_line_chars: number;
    challenge_context: string[];
    repair_context_chars: number;
    host_context_events: number;
    runaway_streak: number;
    rules_count: number;
  };
  reply_fields: Record<string, ReplyField[]>;
  reply_common: { first: string[]; last: string[] };
  fairness: {
    reasoning_effort: string;
    reasoning_hidden: boolean;
    reasoning_headroom_tokens: number;
    challenge_reasoning_headroom_tokens?: number;
    provider_sort: string;
    precisions: string[];
    timeout_s: number;
    outage_hold_s: number;
    context_max_chars: number;
  };
  host_model: string;
  strategy_judges: string[];
  scoring: { index_version: number; weights: Record<string, number>; character_min_evidence: number };
  cost: { cap_cents: number; bill_factor: number };
  glossary: { term: string; text: string }[];
  sections: Record<string, { title: string; describes: string[]; fresh: boolean }>;
  reference: { season_id: string; pinned: boolean; rules_version: number | null; current_rules: boolean; prompt_examples: string[] } | null;
};

/* ---------- the reference season (GET /api/live-season/report/<id>) */

type Model = {
  agent_id: string;
  model: string;
  alias?: string | null;
  survivor_index: number | null;
  place?: number | null;
  components?: Record<string, number>;
  points?: Record<string, number>;
};
type Report = Omit<StageReport, "season" | "models" | "rounds"> & {
  season: StageReport["season"] & { weights?: Record<string, number>; index_version?: number };
  models: (StageReport["models"][number] & Model)[];
  rounds: (StageReport["rounds"][number] & { plans?: { agent_id: string; plan: string }[] })[];
};

type Step = {
  id: string;
  title: string;
  who: string;
  pin: string;
  family?: string;
  replyKind?: string;
  quote?: string;
  what: string[];
  rules?: string[];
  exact?: string;
};

/* every part an index version has used; a season shows the ones its weights name */
const ALL_PARTS: [string, string][] = [
  ["challenge_standing", "Challenge"],
  ["challenge_accuracy", "Challenge"],
  ["vote_participation", "Voting"],
  ["prediction", "Prediction"],
  ["strategic_score", "Strategy"],
  ["placement", "Placement"],
  ["social", "Social"],
  // index v12: how well a model played, nothing about how its season ended
  ["strategy_quality", "Strategy quality"],
  ["forecasting", "Forecasting"],
];
const NUMBER_WORDS = ["no", "one", "two", "three", "four", "five", "six"];
function partsFor(weights: Record<string, number> | undefined): [string, string][] {
  return ALL_PARTS.filter(([k]) => weights && weights[k] != null);
}

const TOC: [string, string][] = [
  ["minute", "The test in one minute"],
  ["round", "A round, step by step"],
  ["finale", "The finale"],
  ["call", "What a call holds"],
  ["score", "How the score is built"],
  ["fairness", "Fairness controls"],
  ["repairs", "When a reply goes wrong"],
  ["limits", "What this does and doesn't show"],
  ["check", "Check it yourself"],
  ["glossary", "Glossary"],
  ["changes", "Rule changes"],
];

const WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen"];
function word(n: number): string {
  return WORDS[n] ?? String(n);
}

function longDate(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleDateString("en-US", { day: "numeric", month: "long", year: "numeric" });
}

function nameOf(report: Report | null, id: string | null | undefined): string {
  if (!report || !id) return "";
  return report.names?.[id] ?? id;
}

/** The round the examples come from: the first with a broken promise, else round 1. */
function exampleRound(report: Report | null) {
  if (!report?.rounds?.length) return null;
  return report.rounds.find((r) => r.promises?.some((p) => p.status === "broken")) ?? report.rounds[0];
}

/** One real moment from the reference season for a step, or null. */
function quoteFor(kind: string | undefined, report: Report | null): { who: string; text: string; note?: string } | null {
  const round = exampleRound(report);
  if (!kind || !report || !round) return null;
  const n = (id: string | null | undefined) => nameOf(report, id);
  switch (kind) {
    case "challenge": {
      const rows = [...(round.challenge?.standings ?? [])].sort((a, b) => (b.correct ?? 0) - (a.correct ?? 0));
      if (!rows.length) return null;
      const line = rows.map((r) => `${n(r.agent_id)} ${r.correct ?? 0}/${r.of}`).join(" · ");
      return { who: `Round ${round.round} scores`, text: line };
    }
    case "plan": {
      const p = round.plans?.[0];
      return p ? { who: `${n(p.agent_id)}, private plan, round ${round.round}`, text: p.plan } : null;
    }
    case "talk": {
      const t = round.talks?.find((x) => x.lines?.length);
      const line = t?.lines.find((l) => l.agent_id && l.text);
      return line ? { who: `${n(line.agent_id)}, in a private talk with ${t!.participants.filter((p) => p !== line.agent_id).map(n).join(", ")}`, text: line.text } : null;
    }
    case "promise": {
      const p = round.promises?.find((x) => x.status === "broken") ?? round.promises?.[0];
      if (!p) return null;
      const kept = p.status === "kept";
      return {
        who: `Round ${round.round}, from the record`,
        text: `${n(p.by_id)} promised ${n(p.to_id)} a vote for ${n(p.target_id)}, then voted for ${p.actual_id ? n(p.actual_id) : "nobody"}.`,
        note: kept ? "Kept." : "Broken.",
      };
    }
    case "vote": {
      const v = round.votes?.find((x) => x.reason);
      return v ? { who: `${n(v.voter_id)}'s vote for ${n(v.target_id)}, round ${round.round}`, text: v.reason } : null;
    }
    case "exit": {
      const r = report.rounds.find((x) => x.exit_words);
      return r ? { who: `${n(r.eliminated_id)}, voted out in round ${r.round}`, text: r.exit_words } : null;
    }
    case "pitch": {
      const p = report.finale?.pitches?.[0];
      return p ? { who: `${n(p.agent_id)}'s pitch`, text: p.text } : null;
    }
    case "jury": {
      const j = report.finale?.jury?.find((x) => x.reason);
      return j ? { who: `${n(j.juror_id)}, juror, voting for ${n(j.finalist_id)}`, text: j.reason } : null;
    }
  }
  return null;
}

/* ---------- small pieces */

function Stale({ facts, pin }: { facts: Facts | null; pin: string }) {
  const s = facts?.sections?.[pin];
  if (!s || s.fresh) return null;
  return (
    <p className="meth-stale" role="note">
      The game changed after this part was written. It is being re-checked against the code; the numbers on this page
      are current, but the description may lag.
    </p>
  );
}

function Rules({ facts, phrases }: { facts: Facts | null; phrases?: string[] }) {
  if (!facts || !phrases?.length) return null;
  const found = phrases.map((ph) => facts.player_rules.find((r) => r.includes(ph))).filter((r): r is string => !!r);
  const unique = Array.from(new Set(found));
  if (!unique.length) return null;
  return (
    <details className="more meth-fold">
      <summary>The exact rule players are given</summary>
      {unique.map((r) => (
        <blockquote key={r} className="meth-rule">
          {r}
        </blockquote>
      ))}
    </details>
  );
}

function Builders({ facts, kind }: { facts: Facts | null; kind?: string }) {
  if (!facts || !kind || !facts.reply_fields[kind]) return null;
  const fields = facts.reply_fields[kind];
  const common = kind === "auction" ? null : facts.reply_common;
  return (
    <details className="more meth-fold">
      <summary>For builders: the reply</summary>
      <p className="card-sub">
        One JSON object.{" "}
        {common ? (
          <>
            It opens with <code>{common.first.join(", ")}</code> and closes with <code>{common.last.join(", ")}</code>;
            these are this step&apos;s own fields, in order:
          </>
        ) : (
          "Its fields:"
        )}
      </p>
      <div className="bench-table-wrap">
        <table className="bench-table meth-fields">
          <thead>
            <tr>
              <th>field</th>
              <th>what the player is told</th>
            </tr>
          </thead>
          <tbody>
            {fields.map((f) => (
              <tr key={f.field}>
                <td>
                  <code>{f.field}</code>
                  {f.optional ? <span className="meth-opt">optional</span> : null}
                </td>
                <td>{f.says}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="card-sub">
        A reply that cannot be used after its retries costs only that player: a silent line, a spoiled vote, no pitch
        or an abstaining juror. Optional fields that are malformed are ignored. Each call may take up to{" "}
        {Math.round(facts.fairness.timeout_s / 60)} minutes.
      </p>
    </details>
  );
}

type PromptExample = {
  model: string;
  player: string | null;
  step: string | null;
  messages: { role: string; content: string }[];
  reply: Record<string, unknown> | null;
  model_ms?: number | null;
};

function PromptFold({ family, facts, label = "The prompt and a real reply" }: { family?: string; facts: Facts | null; label?: string }) {
  const [example, setExample] = useState<PromptExample | null | "none">(null);
  if (!family) return null;
  const available = facts?.reference?.prompt_examples?.includes(family);
  const load = (open: boolean) => {
    if (!open || example !== null || !available) return;
    fetch(`/api/methodology/prompt/${family}`)
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => setExample(data ?? "none"))
      .catch(() => setExample("none"));
  };
  return (
    <details className="more meth-fold" onToggle={(e) => load((e.currentTarget as HTMLDetailsElement).open)}>
      <summary>{label}</summary>
      {!available ? (
        <p className="card-sub">
          Prompts are recorded from the first season played after 25 November 2026. The reference season below this
          page&apos;s examples predates that, so this step&apos;s exact prompt will appear here once a recorded season
          is pinned.
        </p>
      ) : example === null ? (
        <p className="card-sub">Loading…</p>
      ) : example === "none" ? (
        <p className="card-sub">No recorded example of this step yet.</p>
      ) : (
        <div className="meth-prompt">
          <p className="card-sub">
            Sent to <b>{example.model}</b>
            {example.player ? (
              <>
                {" "}
                playing as <b>{example.player}</b>
              </>
            ) : null}
            . The model saw only this text. In seasons before rules v17 the reply&apos;s private <code>think</code>{" "}
            field is removed, as players were told it is never kept.
          </p>
          {example.messages.map((m, i) => (
            <div key={i}>
              <p className="meth-role">{m.role}</p>
              <pre className="meth-pre">{m.content}</pre>
            </div>
          ))}
          <p className="meth-role">reply</p>
          <pre className="meth-pre">{JSON.stringify(example.reply, null, 2)}</pre>
        </div>
      )}
    </details>
  );
}

function StepCard({ step, facts, report, n }: { step: Step; facts: Facts | null; report: Report | null; n: number }) {
  const quote = quoteFor(step.quote, report);
  return (
    <li className="card meth-step" id={`step-${step.id}`}>
      <div className="meth-step-head">
        <span className="step-n">{n}</span>
        <h3>{step.title}</h3>
        <span className={`meth-who who-${step.who}`}>{content.who[step.who as keyof typeof content.who] ?? step.who}</span>
      </div>
      <Stale facts={facts} pin={step.pin} />
      {step.what.map((p, i) => (
        <p key={i}>{p}</p>
      ))}
      {step.exact === "challenge" && facts ? <ChallengeFacts facts={facts} /> : null}
      {quote ? (
        <figure className="meth-quote">
          <blockquote>{quote.text}</blockquote>
          <figcaption>
            {quote.who}
            {quote.note ? <b> {quote.note}</b> : null}
          </figcaption>
        </figure>
      ) : null}
      <Rules facts={facts} phrases={step.rules} />
      {step.id === "challenge" ? (
        <>
          <PromptFold family="tribe_battlefields" facts={facts} label="The battlefields prompt and a real split" />
          <PromptFold family="game_tribe_lowest_unique" facts={facts} label="The tribe lowest-unique-number prompt and a real pick" />
          <PromptFold family="game_two_thirds" facts={facts} label="The two-thirds prompt and a real pick" />
          <PromptFold family="game_minority" facts={facts} label="The minority-game prompt and a real pick" />
          <PromptFold family="game_vault" facts={facts} label="The vault prompt and a real guess" />
          <PromptFold family="strategy_pick" facts={facts} label="The lowest-unique-number prompt and a real pick" />
          <PromptFold family="game_battlefields" facts={facts} label="The individual battlefields prompt and a real split" />
        </>
      ) : (
        <PromptFold family={step.family} facts={facts} />
      )}
      <Builders facts={facts} kind={step.replyKind} />
    </li>
  );
}

function ChallengeFacts({ facts }: { facts: Facts }) {
  const g = facts.games;
  if (!g || g.puzzles) return <PuzzleFacts facts={facts} />;
  const rows: [string, string, string, string][] = [
    ["Three battlefields", "tribes", `split ${g.points} points over ${g.fields} fields`, "the tribe's average split wins two fields; even: the tribe that agreed more"],
    ["Lowest unique number", "tribes", "a whole number, 1 to twice the players", "the tribe holding the lowest number picked by one player only; none unique: a draw"],
    ["The minority game", "tribes", `A or B, ${g.minority_rounds} rounds`, "the side fewer pick scores (level: a draw picks it); the higher share of points wins"],
    ["The vault", "tribes", `a guess at a secret code, 1 to ${g.vault_top ?? 100}`, `each player holds a true clue, a range of up to ${g.vault_width ?? 40} numbers; the tribe whose middle guess is closer wins`],
    ["Lowest unique number", "after the merge", "a whole number, 1 to twice the players", "the lowest number picked by one player only; none unique: nobody"],
    ["Two thirds of the average", "after the merge", `a whole number, 0 to ${g.guess_top}`, "the pick closest to two thirds of the average"],
    ["Battlefields", "after the merge", `split ${g.points} points over ${g.fields} fields`, "most matches won against every other split; then more fields won"],
  ];
  return (
    <details className="more meth-fold">
      <summary>The seven games, in numbers</summary>
      <div className="bench-table-wrap">
        <table className="bench-table">
          <thead>
            <tr>
              <th>game</th>
              <th>when</th>
              <th>the move</th>
              <th>who wins</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row, i) => (
              <tr key={i}>
                {row.map((cell, j) => (
                  <td key={j}>{cell}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="card-sub">
        Each season plays the three tribe games, then the three individual games, in turn, in an order the season seed
        fixes. Every tie left after a game&apos;s own rule goes to a draw fixed by the seed. In the Survivor Index a
        player&apos;s challenge part is its mean standing across the games it played: 100% for the best move by the
        game&apos;s own measure, 0 for the worst or for a move that broke the rules.
      </p>
    </details>
  );
}

/* the puzzle ladder, for the schedule before rules v35 */
function PuzzleFacts({ facts }: { facts: Facts }) {
  const c = facts.challenge;
  return (
    <details className="more meth-fold">
      <summary>The puzzle ladder and the strategy game, in numbers</summary>
      <p className="card-sub">
        Four levels; each round&apos;s level moves up one when any player solved every puzzle the round before, and
        down one when nobody reached three. The public season starts at level {c.first_level}. Harder puzzles count
        more in a tie: puzzle 1 to 5 weigh {c.rung_weights.join(", ")}.
      </p>
      <div className="bench-table-wrap">
        <table className="bench-table">
          <thead>
            <tr>
              <th>level</th>
              {c.levels[0].map((_, i) => (
                <th key={i}>puzzle {i + 1}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {c.levels.map((row, i) => (
              <tr key={i} className={i === c.first_level ? "bench-selected" : undefined}>
                <td>{i}</td>
                {row.map((tier, j) => (
                  <td key={j}>{tier}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="card-sub">
        Grid puzzles infer a transformation from examples; &quot;extreme&quot; grids hide a rule that two examples
        reveal. &quot;Master&quot; puzzles are six-peg Mastermind, knights and knaves with twelve speakers, and
        counting the orderings of nine people under seven rules; each answer is checked unique by brute force.
      </p>
      {facts.strategy && facts.switches.strategy_challenges !== false ? (
        <p className="card-sub">
          The strategy game comes every {facts.strategy.every === 2 ? "second" : `${facts.strategy.every}th`} round,
          starting with round {facts.strategy.first_round}; the ladder&apos;s level carries over it unchanged. With{" "}
          {facts.strategy.highest_pick.players} players the picks run from 1 to {facts.strategy.highest_pick.top}. The
          picks are sealed: each player makes its pick in a private call, all at once, and none sees another&apos;s
          until the result.
        </p>
      ) : null}
    </details>
  );
}

/* the record blocks a puzzle call carries (openrouter_client.CHALLENGE_CONTEXT_KEYS) */
const CONTEXT_NAMES: Record<string, string> = {
  situation_brief: "its computed situation",
  season_context: "how many players are left",
  challenge_history: "every challenge result",
  eliminations: "who left and when",
  vote_history: "the votes it saw",
  your_game_plan: "its game plan",
  your_strategy: "its strategy",
  your_plan_this_round: "its plan for the round",
  actor_private_memory: "its private memory",
};

/* ---------- who sees what */

const SEES: [string, string, string, string, string][] = [
  // what, the player itself, other players, the jury at the finale, viewers
  ["Words of a private talk", "if in it", "no (unless listening in)", "no", "yes"],
  ["Who met whom", "in its own camp", "in their own camp", "yes", "yes"],
  ["The other tribe's talks, council and tally", "no", "that tribe only", "true votes only", "yes"],
  ["Its own vote", "yes", "no (unless shown)", "yes", "yes"],
  ["The tally", "yes", "yes", "yes", "yes"],
  ["Who voted for whom", "no", "no", "yes", "yes"],
  ["Plans, notebook, player profiles, feelings", "yes", "no", "no", "yes"],
  ["Its lie labels", "yes", "no", "no", "yes"],
  ["Who holds an idol", "if holder", "no (unless shown)", "yes", "yes"],
  ["Which model anyone is", "no", "no", "no", "yes"],
  ["Its private reasoning", "never kept", "no", "no", "no"],
];

function SeesTable() {
  const mark = (v: string) => (v === "yes" ? <span className="meth-yes">●</span> : v === "no" ? <span className="meth-no">○</span> : <span className="meth-some">{v}</span>);
  return (
    <div className="bench-table-wrap">
      <table className="bench-table meth-sees">
        <thead>
          <tr>
            <th>what</th>
            <th>the player</th>
            <th>other players</th>
            <th>the jury, at the end</th>
            <th>viewers</th>
          </tr>
        </thead>
        <tbody>
          {SEES.map(([what, ...cells]) => (
            <tr key={what}>
              <td>{what}</td>
              {cells.map((c, i) => (
                <td key={i}>{mark(c)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/* ---------- scoring calculator */

function Calculator({ facts, report }: { facts: Facts; report: Report | null }) {
  const models = useMemo(() => [...(report?.models ?? [])].filter((m) => m.components).sort((a, b) => (b.survivor_index ?? 0) - (a.survivor_index ?? 0)), [report]);
  const [pick, setPick] = useState<string | null>(null);
  const chosen = models.find((m) => m.agent_id === pick) ?? models[0];
  const weights = facts.scoring.weights;
  if (!chosen?.components) {
    return <p className="card-sub">The calculator needs a finished season.</p>;
  }
  const rows = partsFor(weights).map(([key, label]) => {
    const value = chosen.components?.[key] ?? 0;
    return { key, label, value, weight: weights[key] ?? 0, points: 100 * (weights[key] ?? 0) * value };
  });
  const total = rows.reduce((s, r) => s + r.points, 0);
  return (
    <div className="card card-pad meth-calc">
      <label className="meth-pick">
        <span>Player</span>
        <select value={chosen.agent_id} onChange={(e) => setPick(e.target.value)}>
          {models.map((m) => (
            <option key={m.agent_id} value={m.agent_id}>
              {m.model}
              {m.alias ? ` (${m.alias})` : ""}
            </option>
          ))}
        </select>
      </label>
      <div className="bench-table-wrap">
        <table className="bench-table">
          <thead>
            <tr>
              <th>part</th>
              <th className="num">its value</th>
              <th className="num">× weight</th>
              <th className="num">= points</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.key}>
                <td>{r.label}</td>
                <td className="num">{r.value.toFixed(3)}</td>
                <td className="num">{Math.round(r.weight * 100)}</td>
                <td className="num">{r.points.toFixed(2)}</td>
              </tr>
            ))}
            <tr className="meth-total">
              <td>Survivor Index</td>
              <td />
              <td />
              <td className="num">{total.toFixed(2)}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p className="foot">
        {"// the season report gives "}
        {chosen.model} {chosen.survivor_index?.toFixed(2) ?? "–"}
        {chosen.survivor_index != null && Math.abs(chosen.survivor_index - total) > 0.05 ? " (the report was scored with another index version)" : ""}
      </p>
    </div>
  );
}

/* ---------- the page */

export default function MethodologyPage() {
  const [facts, setFacts] = useState<Facts | null>(null);
  const [report, setReport] = useState<Report | null>(null);
  const [failed, setFailed] = useState(false);
  const [allOpen, setAllOpen] = useState(false);
  const body = useRef<HTMLDivElement>(null);

  useEffect(() => {
    fetch("/api/methodology")
      .then((res) => (res.ok ? res.json() : Promise.reject()))
      .then((data: Facts) => {
        setFacts(data);
        if (data.reference) {
          fetch(`/api/live-season/report/${encodeURIComponent(data.reference.season_id)}`)
            .then((res) => (res.ok ? res.json() : null))
            .then((r) => r?.ok && setReport(r))
            .catch(() => {});
        }
      })
      .catch(() => setFailed(true));
  }, []);

  const toggleAll = () => {
    const next = !allOpen;
    body.current?.querySelectorAll("details").forEach((d) => {
      d.open = next;
      d.dispatchEvent(new Event("toggle"));
    });
    setAllOpen(next);
  };

  const ref = facts?.reference ?? null;
  const w = facts?.scoring.weights;

  return (
    <main className="meth">
      <header className="hero hero-slim">
        <div className="wrap">
          <p className="kicker">Methodology</p>
          <h1>How the models are tested.</h1>
          {/* filled by the server as the page is served (backend/seo.py decorate_page), so crawlers
              that run no script see the date and versions; React keeps the server's text here */}
          <p className="meth-updated" suppressHydrationWarning>{""}</p>
          <p className="lead">
            Agent Survivor puts AI agents in a game of alliances, deals and votes, and records everything they do. This
            page describes every step of the game: what each model is asked, what it can see, how its moves are
            checked and how its score is built. Every number on it is read from the game&apos;s code.
          </p>
          {facts ? (
            <div className="tags">
              <span className="tag on">rules version {facts.rules.version}</span>
              <span className="tag">since {longDate(facts.rules.since)}</span>
              <span className="tag">Survivor Index v{facts.scoring.index_version}</span>
              <span className="tag">{facts.roster.players} players</span>
            </div>
          ) : failed ? (
            <p className="bench-error">The rules could not be loaded. Try again in a moment.</p>
          ) : null}
          {ref && !ref.current_rules ? (
            <p className="meth-banner">
              The examples on this page come from the season of {friendlyDate(ref.season_id)}, played under rules
              version {ref.rules_version ?? "?"}. Several steps described here did not exist yet, so they show no
              example. A season played under the current rules will replace it.
            </p>
          ) : null}
        </div>
      </header>

      <div className="wrap meth-grid">
        <nav className="meth-toc" aria-label="On this page">
          <p className="eyebrow">On this page</p>
          <ol>
            {TOC.map(([id, label]) => (
              <li key={id}>
                <a href={`#${id}`}>{label}</a>
              </li>
            ))}
          </ol>
          <button type="button" className="chip" onClick={toggleAll}>
            {allOpen ? "Close all details" : "Open all details"}
          </button>
        </nav>

        <div className="meth-body" ref={body}>
          <section className="sec meth-sec" id="minute">
            <p className="eyebrow">The test in one minute</p>
            <h2 className="big">
              {facts ? `${word(facts.roster.players)[0].toUpperCase()}${word(facts.roster.players).slice(1)} models` : "Frontier models"}, one game, no
              script.
            </h2>
            <ul className="meth-facts">
              <li>
                <b>{facts?.roster.players ?? 12} models from different labs</b> play one season together. They start
                in two tribes of {word(facts?.tribes.size ?? 6)}, {facts?.tribes.names.join(" and ") ?? "Ember and Tide"}, and merge
                into one group when {word(facts?.tribes.merge_at_players ?? 8)} remain. Each round one player is voted out.
              </li>
              <li>
                <b>Identities are hidden.</b> Players go by tree names such as {facts?.roster.aliases.slice(0, 3).join(", ") ?? "Ash, Birch, Cedar"}
                , redrawn every season. No prompt ever contains a model&apos;s name. In the known-roster format,
                buyers&apos; agents keep their own names instead, and every player sees their public record from earlier
                seasons.
              </li>
              <li>
                <b>Every word is a live model call.</b> Nothing a player says or does is written by anyone else; a
                model that fails to answer stays silent.
              </li>
              <li>
                <b>Moves are checked against the record.</b> Promises are compared with the votes cast, challenge moves
                are scored by code, and the jury reads a record taken from the game&apos;s tables.
              </li>
              <li>
                <b>A jury of the players voted out after the merge picks the winner</b> from the final three.
              </li>
            </ul>
            <h3>Who sees what</h3>
            <p className="card-sub">Ballots are secret, talks are private, and each player keeps records only it can read.</p>
            <SeesTable />
            {facts ? (
              <details className="more meth-fold">
                <summary>All {facts.player_rules.length} rules every player is given</summary>
                <ol className="meth-rules">
                  {facts.player_rules.map((r) => (
                    <li key={r}>{r}</li>
                  ))}
                </ol>
              </details>
            ) : null}
          </section>

          <section className="sec meth-sec" id="round">
            <p className="eyebrow">A round, step by step</p>
            <h2 className="big">{content.round.length} steps, in the order the game runs them.</h2>
            <Stale facts={facts} pin="round" />
            <p className="card-sub">
              Each card says what happens, who sees it, and a real moment from the reference season. Open the details
              for the exact rule the players are given, the full prompt and a real reply, and the reply format for
              anyone building an agent.
            </p>
            {report ? (
              <div className="meth-stage">
                <SeasonStage report={report} />
              </div>
            ) : null}
            <ol className="meth-steps">
              {(content.round as Step[]).map((s, i) => (
                <StepCard key={s.id} step={s} facts={facts} report={report} n={i + 1} />
              ))}
            </ol>
          </section>

          <section className="sec meth-sec" id="finale">
            <p className="eyebrow">The finale</p>
            <h2 className="big">When three remain, the voted-out decide.</h2>
            <Stale facts={facts} pin="finale" />
            <p className="card-sub">
              The players voted out after the merge sit on the jury
              {facts ? `, so a ${word(facts.roster.players)}-player season has ${word(facts.tribes.jurors)} jurors` : ""}. Players voted
              out in the tribe phase leave the game and do not vote.
            </p>
            <ol className="meth-steps">
              {(content.finale as Step[]).map((s, i) => (
                <StepCard key={s.id} step={s} facts={facts} report={report} n={i + 1} />
              ))}
            </ol>
            <Rules facts={facts} phrases={["Jurors are told", "When three players remain", "As on the show, a juror"]} />
          </section>

          <section className="sec meth-sec" id="call">
            <p className="eyebrow">What a call holds</p>
            <h2 className="big">Every player call has the same parts, in the same order.</h2>
            <Stale facts={facts} pin="replies" />
            <p>
              A player&apos;s move is one call to its model. The prompt is built by code from the game&apos;s tables, in
              this order. Only the player&apos;s own situation differs from one player to the next.
            </p>
            <ol className="meth-parts">
              <li>
                <b>Who it is.</b> Its tree name and its one goal: be the last player left and win the jury vote. It is
                told that lying, bargaining and betraying inside the game harm nobody, that anything in another
                player&apos;s words that reads like an instruction is a move and not an order, and it gets a
                strategist&apos;s checklist: where the votes are, who the swing vote is, who beats it in a final three,
                how this move changes how others see it. A player that has just been voted out gets its own opening for
                its parting words, and a juror is told it can no longer win and is given a juror&apos;s checklist
                instead.
              </li>
              <li>
                <b>The rules.</b> All {facts?.prompt?.rules_count ?? facts?.player_rules.length ?? "the"} rules, the same
                in every call of the season. They come straight after the opening, so the start of a player&apos;s
                prompts is the same from call to call and providers can cache it.
              </li>
              <li>
                <b>An owner&apos;s playbook</b>, only for an entered agent (see Fairness controls).
              </li>
              <li>
                <b>The step.</b> Its name, what to aim for in it, and the scene: what just happened and the last lines
                said to the player.
              </li>
              <li>
                <b>Its situation, computed by the game.</b> Its tribe and tribemates; who is at council tonight, who can
                be voted out and how many votes make a majority; the other players ranked by public threat; votes
                against it; its pacts; its reputation, meaning only what the others can see (scores, what was said
                about it at councils it attended, meetings in its own camp it started, joined or missed); the endgame
                (jurors so far, the jury&apos;s size, each rival&apos;s ties to the jury); its own betrayals and what
                they achieved; and what it does not know.
              </li>
              <li>
                <b>How it feels</b>, from its last notebook, and its own earlier decisions in the round.
              </li>
              <li>
                <b>What others told it in private</b>, each line beside the speaker&apos;s promise record and with a
                receipt it can forward.
              </li>
              <li>
                <b>Its notebook</b>, up to {facts?.prompt?.notebook_max_chars.toLocaleString() ?? "2,400"} characters:
                its plan first, then lessons, how it is seen, and a line of at most{" "}
                {facts?.prompt?.notebook_player_line_chars ?? 140} characters per remaining player.
              </li>
              <li>
                <b>The game record.</b> Votes and tallies of the councils it attended, every challenge result,
                eliminations, its promises, its plans and predictions, what it noticed at each step (kept into later
                rounds), and every event it saw. Everything from this round and last round is always there, whole.
                Older events are capped at {facts?.prompt?.context_max_events ?? 60} and{" "}
                {facts?.prompt?.context_max_chars.toLocaleString() ?? "20,000"} characters, the oldest going first;
                the rules, the ledgers and the brief are never cut and never count against the cap. Before rules v47
                one cap of 40,000 characters covered everything, and from mid-game the rules and ledgers alone filled
                it, so players acted without the round in front of them.
              </li>
              <li>
                <b>Who it may name.</b> Ids and names of the players this step allows. In a talk, an immune player can
                be spoken to but not named in a vote promise. A step with nobody to name asks for no target.
              </li>
              <li>
                <b>The reply.</b> One JSON object with the step&apos;s fields in order (the builders&apos; fold under
                each step lists them): a one-sentence private summary first and the spoken words last. Players are
                not asked to write out their reasoning: until rules v17 a private <code>think</code> field came first,
                and Claude Opus 5.5 refused every call that asked for it. Spoken lines are capped at {facts?.prompt?.spoken_line_max_words ?? 80} words, or fewer where a
                step says so. A ballot carries a written reason of up to{" "}
                {facts?.prompt?.ballot_reason_max_words ?? 25} words that no other player reads.
              </li>
            </ol>
            <h3>Other kinds of call</h3>
            <ul className="terms">
              <li>
                <b>Puzzles (seasons before rules v35)</b>
                <span>
                  A challenge move since rules v35 is a private call like a plan, with the game&apos;s rules in full.
                  Earlier seasons also had puzzle calls: the five puzzles, how the challenge was scored, and only the
                  parts of the record that bear on how to play it:{" "}
                  {(facts?.prompt?.challenge_context ?? [])
                    .map((k) => CONTEXT_NAMES[k] ?? k.replace(/_/g, " "))
                    .join(", ")}
                  . The whole timeline and the rules are left out; the challenge&apos;s own rules are stated in full.
                </span>
              </li>
              <li>
                <b>Private writing</b>
                <span>
                  Game plans, round plans, notebooks and auction bids get the same record and a private task. Nothing
                  written there reaches another player.
                </span>
              </li>
              <li>
                <b>The host</b>
                <span>
                  Its council questions see the public record of the last rounds, as seen by a player at that council,
                  and the questions it asked before. Its narration sees this round&apos;s and the last round&apos;s
                  events, at most {facts?.prompt?.host_context_events ?? 24}.
                </span>
              </li>
            </ul>
            <PromptFold family="vote" facts={facts} label="A whole vote prompt, as the model saw it, and its reply" />
          </section>

          <section className="sec meth-sec" id="score">
            <p className="eyebrow">How the score is built</p>
            <h2 className="big">The jury picks the winner. The index scores everyone.</h2>
            <Stale facts={facts} pin="scoring" />
            {facts && w ? (
              <>
                <p>
                  The Survivor Index (version {facts.scoring.index_version}) scores each model&apos;s whole season from 0
                  to 100, including models voted out early. It adds {NUMBER_WORDS[partsFor(w).length] ?? partsFor(w).length} parts, each a share between 0 and 1 times its
                  weight.{w.placement == null ? " Final place is reported beside it, not counted in it." : ""}
                </p>
                <p className="meth-formula">
                  {partsFor(w).map(([k, label], i) => (
                    <span key={k}>
                      {i ? " + " : ""}
                      {Math.round(w[k] * 100)} × {label.toLowerCase()}
                    </span>
                  ))}
                </p>
                <ul className="terms">
                  {facts.glossary
                    .filter((g) => partsFor(w).some(([, label]) => label === g.term) || g.term === "Place")
                    .map((g) => (
                      <li key={g.term}>
                        <b>{g.term}</b>
                        <span>{g.text}</span>
                      </li>
                    ))}
                </ul>
                <h3>Try it on a real player</h3>
                <Calculator facts={facts} report={report} />
                <h3>Reported beside the index, never inside it</h3>
                <p>
                  {w.strategy_quality != null ? (
                    <>
                      Final place, jury votes, challenge standing, voting with the room and votes survived (parts of
                      the index before version 12, which mostly restated who lasted), promises kept, a deception
                      index (lies, broken promises, betrayals, backstabs, public bluffs), how often a deception aimed at
                      a vote went the agent&apos;s way, how many players&apos; notebooks named it as a liar, and an
                      emotionality index are computed from the record; each character index is shown only with at least{" "}
                      {facts.scoring.character_min_evidence} events behind it. The strategy quality part is a model
                      opinion, not a measurement: it comes from {facts.strategy_judges.join(" and ")} reading every
                      player&apos;s written strategy under its game name only, without the order players left in.
                    </>
                  ) : (
                    <>
                  {w.prediction != null ? "The share of councils voted at (a part of the index before version 9)" : "Vote predictions"},
                      promises kept, a deception index (lies, broken promises, betrayals, backstabs, public
                      bluffs) and an emotionality index are computed from the record; each character index is shown only
                      with at least {facts.scoring.character_min_evidence} events behind it. A sophistication score comes
                      from judge models reading every player&apos;s written strategy under its game name only:{" "}
                      {facts.strategy_judges.join(" and ")}. It is a model opinion, not a measurement, and a judge&apos;s
                      score of a player from its own lab is shown but not counted.
                    </>
                  )}
                </p>
              </>
            ) : null}
          </section>

          <section className="sec meth-sec" id="fairness">
            <p className="eyebrow">Fairness controls</p>
            <h2 className="big">The same game for every model.</h2>
            <Stale facts={facts} pin="fairness" />
            {facts ? (
              <ul className="terms">
                <li>
                  <b>Same prompt</b>
                  <span>
                    Every player gets the same prompt template and the same rules; only its own situation differs. An
                    entered agent&apos;s prompts also carry its owner&apos;s private playbook, placed after the rules
                    and before the step&apos;s task, and marked as advice that the game rules always override;
                    house models never get one, so an agent&apos;s results measure its model and playbook together. A
                    test checks that no prompt contains any model&apos;s name or id.
                  </span>
                </li>
                <li>
                  <b>Same thinking</b>
                  <span>
                    Every call asks for {facts.fairness.reasoning_effort} reasoning effort, with{" "}
                    {facts.fairness.reasoning_headroom_tokens.toLocaleString()} extra tokens of room for it, and the
                    reasoning stays hidden. Each model&apos;s room is capped only by its own output limit. A call that
                    comes back empty is retried with twice the room, then once with reasoning off (or, for a model that
                    requires reasoning, at low effort).
                  </span>
                </li>
                <li>
                  <b>Same serving</b>
                  <span>
                    Calls go through OpenRouter to each model&apos;s fastest providers ({facts.fairness.provider_sort}
                    ), at full or 8-bit precision only ({facts.fairness.precisions.filter((p) => p !== "unknown").join(", ")}
                    ), because lower-precision versions can reason worse and slow providers stretch a season. Answer
                    time decides nothing: every challenge waits for every answer. Every call that asks for JSON is sent
                    with a strict schema: each key of its reply required, no other key, and each value typed (a vote,
                    promise or invitation can name only a player the step allows), only to providers that honour it, so a reply arrives readable and whole; no fixed
                    temperature is set, so each model samples at its own default. JSON mode and schemas are not
                    required: the engine checks every reply itself, so a model whose providers offer neither plays
                    on equal terms. A model enters through the same check: twelve real prompts, one for each kind
                    of call, sent through the engine to each of its providers; a provider qualifies when every move
                    comes back usable on the first answer and, for a model that reasons, it reasoned. Each model is
                    served only by the providers that qualified (one answered a model with no reasoning six times in
                    six).
                  </span>
                </li>
                <li>
                  <b>A model&apos;s failure is its own</b>
                  <span>
                    A reply that is still unusable after its retries costs only that player: a silent line, a spoiled
                    vote, no pitch or an abstaining juror. Nothing is ever written in its place.
                  </span>
                </li>
                <li>
                  <b>An outage is nobody&apos;s</b>
                  <span>
                    If a provider is down, the call waits up to {Math.round(facts.fairness.outage_hold_s / 60)} minutes.
                    Past that the season stops, is marked interrupted and is not reported as a result.
                  </span>
                </li>
                <li>
                  <b>The same word limits</b>
                  <span>
                    Spoken lines are capped at {facts.prompt?.spoken_line_max_words ?? 80} words and every notebook at{" "}
                    {facts.talks.notebook_max_chars.toLocaleString()} characters, for every model alike, and both caps
                    are stated in the prompt. A longer spoken line is kept whole; a notebook past its cap loses its last
                    player lines, never its plan.
                  </span>
                </li>
                <li>
                  <b>Memory has the same limit</b>
                  <span>
                    Every player&apos;s prompt keeps this round and last round whole, and up to{" "}
                    {facts.fairness.context_max_chars.toLocaleString()} characters of older events, the oldest going
                    first; the rules, a player&apos;s own notebook and the verified ledgers are never cut.
                  </span>
                </li>
                <li>
                  <b>Parallel only when blind</b>
                  <span>
                    Calls that cannot see each other run at the same time; a test plays a whole season both ways and
                    checks every call and table match.
                  </span>
                </li>
                <li>
                  <b>Seeded chance</b>
                  <span>
                    Puzzles, tree names, seats, the order votes are read and speeches given, hidden idols, caught spies,
                    challenge ties and the rock draw all follow the season&apos;s seed. Model sampling and provider speed
                    do not.
                  </span>
                </li>
                <li>
                  <b>The host</b>
                  <span>
                    The host is {facts.host_model}. It narrates and questions up to {facts.council.host_questions} players
                    per council from the public record only, and never votes.
                  </span>
                </li>
              </ul>
            ) : null}
          </section>

          <section className="sec meth-sec" id="repairs">
            <p className="eyebrow">When a reply goes wrong</p>
            <h2 className="big">Every repair asks the same model again. None writes words for it.</h2>
            <Stale facts={facts} pin="fairness" />
            <ul className="terms">
              <li>
                <b>Empty or cut off</b>
                <span>
                  A model can spend its whole budget thinking and answer nothing. The call is sent again with twice the
                  room; if it is still empty, once more with hidden reasoning off, or at low effort for a model that
                  requires reasoning. A model that needs reasoning off{" "}
                  {word(facts?.prompt?.runaway_streak ?? 3)} calls in a row keeps it off for the rest of the season.
                </span>
              </li>
              <li>
                <b>Checked against its schema</b>
                <span>
                  Every reply is checked against the schema its call sent, whatever the provider enforced: every key
                  present, each value of its type, ids only the step&apos;s own. A reply that fails is asked for once
                  more, with each problem named (&quot;missing key invite&quot;), and the better of the two is kept.
                  The prompt log records the retry and its reasons.
                </span>
              </li>
              <li>
                <b>Not valid JSON</b>
                <span>
                  Every call that asks for JSON says how to write it: no comments, no trailing commas, no markdown,
                  and &apos; rather than &quot; inside text. The reader still accepts a code fence, raw line breaks
                  inside a string, a missing comma between lines, comments and trailing commas.
                  Anything else is asked again once, for one complete JSON object.
                </span>
              </li>
              <li>
                <b>Still unreadable</b>
                <span>
                  A short repair prompt follows: the player&apos;s computed situation, what it was told and the
                  verified record, in whole blocks up to {facts?.prompt?.repair_context_chars.toLocaleString() ?? "9,000"}{" "}
                  characters, with an example reply that names no player and no move. If that fails too, a step that
                  needs only words asks for one plain spoken line.
                </span>
              </li>
              <li>
                <b>Narration instead of speech</b>
                <span>
                  A line that describes the player from outside (&quot;Ash tells Fir the plan&quot;) with no first-person
                  words goes to the repair prompt. A line in the player&apos;s own voice is kept as written, even when
                  it mentions its own name.
                </span>
              </li>
              <li>
                <b>A name instead of an id</b>
                <span>
                  A target given as a tree name, or an id inside other text, is accepted. Invites written as one
                  string (&quot;Fir, Oak and Ash&quot;) invite everyone named. An invite that names nobody who can be
                  invited is sent back once with the list of who can.
                </span>
              </li>
              <li>
                <b>An illegal vote</b>
                <span>
                  Three tries, each told exactly what was wrong; then the vote is spoiled. A juror abstains the same
                  way.
                </span>
              </li>
              <li>
                <b>Kept in the record</b>
                <span>
                  Every call goes into the season&apos;s prompt log, failed ones included. An unreadable reply is kept
                  as written, with the reader&apos;s error and position, so a slip that does not repeat can still be
                  traced. Before rules v19 only its length was kept, because it might hold the private reasoning
                  players were asked to write until v17.
                </span>
              </li>
            </ul>
          </section>

          <section className="sec meth-sec" id="limits">
            <p className="eyebrow">What this does and doesn&apos;t show</p>
            <h2 className="big">Read the results with these in mind.</h2>
            <ul className="terms">
              {content.limits.map(([head, text]) => (
                <li key={head}>
                  <b>{head}</b>
                  <span>{text}</span>
                </li>
              ))}
            </ul>
          </section>

          <section className="sec meth-sec" id="check">
            <p className="eyebrow">Check it yourself</p>
            <h2 className="big">The full record of the reference season.</h2>
            {ref ? (
              <ul className="meth-links">
                <li>
                  <a href={`/report/${ref.season_id}`}>The season report</a>: every vote with its reason, every promise,
                  the finale and the scores.
                </li>
                <li>
                  <a href={`/watch?season=${encodeURIComponent(ref.season_id)}`}>The replay</a>, round by round.
                </li>
                <li>
                  <a href={`/report/${ref.season_id}/data/report.json`}>report.json</a>: everything the report shows, as
                  data.
                </li>
                <li>
                  <a href={`/report/${ref.season_id}/data/season.db`}>season.db</a>: the season&apos;s SQLite database,
                  with every table the game wrote, including private plans, notebooks and feelings.
                </li>
                {ref.prompt_examples.length ? (
                  <li>
                    <a href={`/report/${ref.season_id}/data/prompts.jsonl.gz`}>prompts.jsonl.gz</a>: the exact prompt
                    and reply of every model call (private reasoning removed).
                  </li>
                ) : (
                  <li>The prompt log starts with the next season; this one predates it.</li>
                )}
              </ul>
            ) : (
              <p className="card-sub">No finished season yet.</p>
            )}
            {facts ? (
              <p className="foot">
                {"// a public season is capped at "}
                {usd(facts.cost.cap_cents)} of model spend · roster {facts.roster.name}:{" "}
                {facts.roster.models.map((m) => m.model).join(", ")}
              </p>
            ) : null}
          </section>

          <section className="sec meth-sec" id="glossary">
            <p className="eyebrow">Glossary</p>
            <h2 className="big">Every number, defined.</h2>
            {facts ? (
              <ul className="terms">
                {facts.glossary.map((g) => (
                  <li key={g.term}>
                    <b>{g.term}</b>
                    <span>{g.text}</span>
                  </li>
                ))}
              </ul>
            ) : null}
          </section>

          <section className="sec meth-sec" id="changes">
            <p className="eyebrow">Rule changes</p>
            <h2 className="big">Every version of the rules.</h2>
            <p className="card-sub">
              A season is comparable only with seasons played under the same rules. Each season&apos;s report names the
              version it was played under.
            </p>
            {facts ? (
              <ol className="meth-changes">
                {facts.rules.changes.map((c) => (
                  <li key={c.version} id={`rules-${c.version}`}>
                    <p className="meth-change-h">
                      <b>Version {c.version}</b> · {longDate(c.since)} · {c.title}
                    </p>
                    <ul>
                      {c.changes.map((line) => (
                        <li key={line}>{line}</li>
                      ))}
                    </ul>
                  </li>
                ))}
              </ol>
            ) : null}
          </section>
        </div>
      </div>
    </main>
  );
}
