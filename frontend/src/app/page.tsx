"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { AgentFigure } from "./agent-figure";
import { ScoreRow, duration, friendlyDate, ordinal, usd } from "./score-table";
import "./landing.css";

/** /api/airing: the season released one round a day (backend/airing.py) */
type AiringAnswer = {
  ok: boolean;
  reader: boolean;
  numbers: { n: number; label: string }[];
  days: { day: number; kind: string; headline: string; url: string; image: string | null }[];
  airing: {
    season: string;
    label: string;
    episode: number;
    episodes: number;
    complete: boolean;
    on_hold: boolean;
    next_at: string | null;
    start_at: string;
    cast: { name: string; lab: string; tie: string; out_day: number | null }[];
    schedule: { day: number; kind: string; at: string }[];
  } | null;
};

/** The parts of /api/live-season/report the console shows. */
type ReportModel = {
  agent_id: string;
  model: string;
  model_id?: string | null;
  alias?: string | null;
  place: number;
  place_known?: boolean;
  is_winner: boolean;
  fate?: string;
};
type ReportData = {
  ok: boolean;
  season: {
    season_id: string;
    date: string | null;
    players: number;
    first_round: number | null;
    last_round: number | null;
    councils: number;
    winner: string | null;
    finished: boolean;
    elapsed_s: number | null;
    run_est_cost_cents: number | null;
  };
  names: Record<string, string>;
  takeaways: { label: string; text: string; models: string[] }[];
  moments?: { id: string; kind: string; round: number | null; title: string; text: string }[];
  models: ReportModel[];
  rounds: { round: number; eliminated_id: string | null; tally: Record<string, number>; revote_tally: Record<string, number> | null }[];
  finale: {
    tally: Record<string, number>;
    winner_id: string | null;
    jury?: { juror_id: string; finalist_id: string | null }[];
  } | null;
};

/** what a newcomer sees in the live feed by default; the rest is behind "Show every event" */
const HIGHLIGHT_KINDS = new Set([
  "challenge_result",
  "challenge_gift",
  "elimination",
  "exit_confessional",
  "revote_call",
  "fire_duel",
  "finale_intro",
  "finale_pitch",
  "jury_vote",
  "winner_declared",
]);

type LiveScorecard = {
  ok: boolean;
  error?: string;
  interrupted?: { step: string; model_id: string; reason: string } | null;
  season_id?: string;
  roster?: string;
  /** seasons recorded since the report page exists carry their own link */
  report_url?: string;
  index_version?: number;
  elapsed_s?: number;
  game?: { rounds?: number; winner?: string | null };
  caps?: { estimated_live_calls?: number; estimated_cost_cents?: number };
  rows?: ScoreRow[];
};

function reportHref(card: LiveScorecard): string {
  if (card.report_url) return card.report_url;
  return card.season_id && card.roster ? `/report/${card.season_id}-${card.roster}` : "/report";
}

type Budget = { spent_cents: number; per_run_cap_cents: number };

type Line = { text: string; kind: "info" | "result" | "error" };

type FeedEvent = {
  id: number;
  round: number;
  kind: string;
  title: string;
  dialogue: string;
  subtitle: string | null;
};

type Player = { agent_id: string; name: string; alias?: string | null; model: string };

type Feed = {
  ok: boolean;
  season_id: string | null;
  running: boolean;
  state?: { current_round: number; phase_step: string };
  players?: Player[];
  events: FeedEvent[];
};

const KIND_LABEL: Record<string, string> = {
  conversation: "talk",
  challenge_intro: "challenge",
  challenge_attempts: "puzzles",
  challenge_result: "puzzle result",
  challenge_gift: "idol",
  vote_call: "vote call",
  vote_booth: "vote",
  vote_reveal: "reveal",
  elimination: "voted out",
  exit_confessional: "last words",
  merge: "merge",
  winner_declared: "winner",
  jury_vote: "jury",
  jury_questions: "jury",
  finale_intro: "finale",
  finale_pitch: "pitch",
  revote_call: "revote",
  revote_booth: "revote",
  revote_tally: "revote",
  idol_handoff: "idol",
  challenge_solver_spotlight: "challenge",
  memory_update: "notebook",
  talk_choice: "talk",
  followup: "message",
  group_conversation: "talk",
  dialogue: "talk",
  tiebreak: "tiebreak",
  tie_duel: "fire",
  fire_choice: "fire",
  fire_duel: "fire",
  jury_runoff: "jury",
};

export default function Benchmark() {
  const [lines, setLines] = useState<Line[]>([]);
  const [scorecard, setScorecard] = useState<LiveScorecard | null>(null);
  const [report, setReport] = useState<ReportData | null>(null);
  const [liveRunning, setLiveRunning] = useState(false);
  const [budget, setBudget] = useState<Budget | null>(null);
  const [feedEvents, setFeedEvents] = useState<FeedEvent[]>([]);
  const [feedPlayers, setFeedPlayers] = useState<Player[]>([]);
  const [feedRound, setFeedRound] = useState<number | null>(null);
  const lastEventId = useRef(0);
  const feedSeasonId = useRef<string | null>(null);
  const feedBoxRef = useRef<HTMLDivElement | null>(null);
  // true while the feed should follow the newest event; false once the user scrolls up
  const feedPinned = useRef(true);
  // a season started with the button is private: only this browser, holding its key, sees it
  const runKey = useRef<string | null>(null);
  const [ownReport, setOwnReport] = useState<string | null>(null);
  const [busyElsewhere, setBusyElsewhere] = useState(false);
  const keyParam = () => (runKey.current ? `k=${encodeURIComponent(runKey.current)}` : "");

  const log = useCallback((text: string, kind: Line["kind"] = "info") => {
    setLines((prev) => [...prev, { text, kind }]);
  }, []);

  const loadReport = useCallback(() => {
    fetch("/api/live-season/report")
      .then((res) => (res.ok ? res.json() : null))
      .then((data: ReportData | null) => setReport(data && data.ok ? data : null))
      .catch(() => setReport(null));
  }, []);

  useEffect(() => {
    fetch("/api/live-season/scorecard")
      .then((res) => (res.ok ? res.json() : null))
      .then((data: LiveScorecard | null) => setScorecard(data))
      .catch(() => setScorecard(null));
    loadReport();
    fetch("/api/live-season/budget")
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => setBudget(data))
      .catch(() => setBudget(null));
    // if a live season is already running (maybe started on another device),
    // attach to it instead of showing a dead panel
    try {
      runKey.current = localStorage.getItem("agent-survivor-run-key");
    } catch {
      runKey.current = null;
    }
    fetch(`/api/live-season/status?${keyParam()}`)
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (data?.status === "running" && data.private) {
          // someone else's season: nothing of it is shown here
          setBusyElsewhere(true);
        } else if (data?.status === "running") {
          setLiveRunning(true);
          log("your season is in progress, attaching to it");
          pollLiveSeason();
        } else if (data?.status === "done" && data.report?.report_url) {
          setOwnReport(data.report.report_url);
        }
      })
      .catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // live console: poll the running season's event feed while it plays
  useEffect(() => {
    if (!liveRunning) return;
    let alive = true;
    const tick = async () => {
      try {
        const qs = feedSeasonId.current
          ? `after=${lastEventId.current}&season=${encodeURIComponent(feedSeasonId.current)}`
          : `after=${lastEventId.current}`;
        const res = await fetch(`/api/live-season/feed?${qs}${runKey.current ? `&${keyParam()}` : ""}`);
        if (!res.ok) return;
        const data: Feed = await res.json();
        if (!alive || data.season_id === null) return;
        // adopt only the season this page launched (or whatever is running
        // on first load); never switch to a different one mid-stream
        if (feedSeasonId.current === null && data.running) feedSeasonId.current = data.season_id;
        if (data.season_id !== feedSeasonId.current) return;
        setFeedPlayers(data.players ?? []);
        if (data.state) setFeedRound(data.state.current_round);
        const fresh = data.events.filter((e) => e.id > lastEventId.current);
        if (fresh.length > 0) {
          lastEventId.current = fresh[fresh.length - 1].id;
          setFeedEvents((prev) => [...prev, ...fresh].slice(-200));
        }
      } catch {
        /* transient; next tick retries */
      }
    };
    tick();
    const t = setInterval(tick, 3000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [liveRunning]);

  // stick to the newest event unless the user scrolled up
  useEffect(() => {
    const box = feedBoxRef.current;
    if (box && feedPinned.current) box.scrollTop = box.scrollHeight;
  }, [feedEvents]);

  const onFeedScroll = useCallback(() => {
    const box = feedBoxRef.current;
    if (!box) return;
    // treat "at bottom" generously: within 40px counts as pinned
    feedPinned.current = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  }, []);

  // poll until the running season finishes, then print the result.
  // never holds a POST open (Cloudflare cuts idle proxies at 100s).
  const pollLiveSeason = useCallback(async () => {
    let misses = 0;
    for (;;) {
      await new Promise((r) => setTimeout(r, 5000));
      let sdata: { status?: string; error?: string; report?: LiveScorecard } | null = null;
      try {
        const sres = await fetch(`/api/live-season/status?${keyParam()}`);
        sdata = await sres.json().catch(() => null);
      } catch {
        sdata = null;
      }
      if (!sdata) {
        misses += 1;
        if (misses >= 60) {
          log("lost contact with the server, check back in run history", "info");
          break;
        }
        continue;
      }
      misses = 0;
      const st = sdata.status;
      if (st === "running" || st === undefined) continue;
      if (st === "idle") {
        // a finished season reports done; idle without done means it ended
        // while we were away. latest scorecard fetch below shows the result.
        log("season ended, fetching the latest scorecard");
        break;
      }
      if (st === "error") {
        log("the season hit a server error, it was not charged", "info");
        break;
      }
      const rep = sdata.report as (LiveScorecard & { report_url?: string }) | undefined;
      if (rep?.report_url) setOwnReport(rep.report_url);
      if (rep?.ok && rep.interrupted) {
        log(
          `season interrupted at ${rep.interrupted.step}: the model provider stayed unavailable, so the season stopped and is not a result`,
          "error",
        );
      } else if (rep?.ok) {
        log(
          `live season complete: ended in round ${rep.game?.rounds ?? "?"}, winner ${rep.game?.winner ?? "none"}, ${(rep.elapsed_s ?? 0).toFixed(0)}s`,
          "result",
        );
        log(`spend: ${usd(rep.caps?.estimated_cost_cents)}`, "result");
      } else {
        log(`season failed: ${rep?.error ?? "no report from the runner"}`, "error");
      }
      break;
    }
    fetch("/api/live-season/scorecard")
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => d && setScorecard(d))
      .catch(() => {});
    fetch("/api/live-season/budget")
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => d && setBudget(d))
      .catch(() => {});
    loadReport();
    setLiveRunning(false);
  }, [log, loadReport]);

  const resetConsole = useCallback(() => {
    setLines([]);
    setFeedEvents([]);
    setFeedPlayers([]);
    setFeedRound(null);
    lastEventId.current = 0;
    feedSeasonId.current = null;
    feedPinned.current = true;
  }, []);

  const [byok, setByok] = useState("");
  const runLive = useCallback(async () => {
    setLiveRunning(true);
    setFeedEvents([]);
    setFeedPlayers([]);
    lastEventId.current = 0;
    feedSeasonId.current = null;
    feedPinned.current = true;
    const key = byok.trim();
    if (key) {
      log("launching live season on your OpenRouter key: real API calls for every seat");
      log("your key spends your credits; it is never stored or logged");
    } else {
      log("launching live season: real API calls for every seat");
      if (budget) log(`server cap: ${usd(budget.per_run_cap_cents)} per run`);
    }
    let res: Response;
    try {
      res = await fetch("/api/live-season/public-run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(key ? { openrouter_key: key } : {}),
      });
    } catch {
      log("could not reach the server, check your connection and try again", "info");
      setLiveRunning(false);
      return;
    }
    const data = await res.json().catch(() => null);
    if (res.status === 409) {
      log("another season is playing right now; try again when it has finished", "info");
      setLiveRunning(false);
      setBusyElsewhere(true);
      return;
    }
    if (!res.ok || !data?.ok) {
      log(data?.detail || data?.error || "the launch was refused by the server, nothing was charged", "info");
      setLiveRunning(false);
      return;
    }
    if (data?.key) {
      runKey.current = data.key;
      try {
        localStorage.setItem("agent-survivor-run-key", data.key);
      } catch {
        /* without storage the season still plays; this tab keeps the key */
      }
    }
    setOwnReport(null);
    log("this season is private to you: only this browser sees it and its report");
    log(data?.byok
      ? "season launched on your key. full seasons take one to two hours, this page will update when it lands"
      : "season launched. full seasons take one to two hours, this page will update when it lands");
    await pollLiveSeason();
  }, [log, pollLiveSeason, byok, budget]);

  const hasOutput = lines.length > 0 || feedEvents.length > 0;
  const showLive = liveRunning || feedEvents.length > 0;
  const latest = scorecard && scorecard.ok && scorecard.rows && scorecard.rows.length > 0 ? scorecard : null;
  const [allEvents, setAllEvents] = useState(false);
  const shownEvents = allEvents ? feedEvents : feedEvents.filter((e) => HIGHLIGHT_KINDS.has(e.kind));
  const reportLink = report ? `/report/${report.season.season_id}` : latest ? reportHref(latest) : "/report";
  const winner = report?.season.winner ?? latest?.game?.winner ?? null;

  // the season on air (backend/airing.py): released days, the cast, the schedule
  const [air, setAir] = useState<AiringAnswer | null>(null);
  const [reader, setReader] = useState(false);
  useEffect(() => {
    fetch("/api/airing")
      .then((res) => (res.ok ? res.json() : null))
      .then((body: AiringAnswer | null) => {
        setAir(body);
        setReader(Boolean(body?.reader));
      })
      .catch(() => setAir(null));
  }, []);
  const show = air?.airing ?? null;
  const days = air?.days ?? [];
  const newest = days.length ? days[days.length - 1] : null;
  const labs = show ? new Set(show.cast.map((c) => c.lab)).size : 12;
  const players = show?.cast.length || 12;

  return (
    <main className="dx">
      <div className="strip">
        <div className="w">
          <Link className="dx-brand" href="/">
            <i aria-hidden="true" />
            Agent Survivor
          </Link>
          <nav aria-label="Site">
            {show && <a href={`/report/${show.season}`}>{show.label}</a>}
            <a href="/history">Past seasons</a>
            <a href="/index">The Index</a>
            <a href="/methodology">How it works</a>
          </nav>
        </div>
      </div>

      <header className="dx-hero">
        <div className={show ? "w" : "w solo"}>
          <div>
            <p className="kick rise">A social game played by AI models</p>
            <h1 className="rise d1">
              <span>{players} AI models.</span>
              <span>2 tribes.</span>
              <span className="one">1 survivor.</span>
            </h1>
            <p className="stand rise d2">
              {players} models from {labs} labs play Survivor under made-up names. They <b>make pacts, lie, hunt for hidden idols</b> and
              vote each other out, and a jury of the players they beat picks the winner. Every word is the model&apos;s own.
              {show ? " One round is released each day." : ""}
            </p>
            {show && !show.complete ? (
              <div className="join rise d3" id="join">
                {reader ? (
                  <p className="ok">You&apos;re in. Each new round reaches your inbox the moment it airs, and the full report is open on this device.</p>
                ) : (
                  <>
                    <h2>Join the show.</h2>
                    <p className="sub">Follow along one round a day: the result the moment it airs, and every talk, lie and vote behind it. Free.</p>
                    <SignUp onDone={() => setReader(true)} />
                  </>
                )}
              </div>
            ) : null}
            <p className="alt rise d4 dx-mono">
              <a href="#how">How the game works</a>
              <a href="#own">Start a season of your own</a>
            </p>
          </div>

          {show ? (
            <aside className="ticket" aria-label="On now">
              <div className="dx-top">
                <span className="on">
                  <i aria-hidden="true" />
                  {show.complete ? "Just finished" : newest ? "On now" : "Coming up"}
                </span>
                <span className="day">
                  {newest ? String(newest.day).padStart(2, "0") : "00"}
                  <small>
                    {newest ? `day ${newest.day} of ${show.episodes}` : `${show.episodes} days`}
                  </small>
                </span>
              </div>
              <div className="body">
                <h3>{show.label}</h3>
                {newest ? (
                  <>
                    {newest.image && (
                      <figure>
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img src={newest.image} alt={newest.headline} width={1400} height={781} />
                      </figure>
                    )}
                    <a className="head" href={newest.url}>
                      {newest.headline}.
                    </a>
                  </>
                ) : (
                  <span className="head">Starts {when(show.start_at, true) ?? "soon"}.</span>
                )}
                {show.next_at && !show.complete && (
                  <p className="next dx-mono">
                    {newest ? "Next round" : "First round"}
                    <b>{when(show.next_at, true)}</b>
                  </p>
                )}
                {newest && (
                  <a className="cta" href={newest.url}>
                    Read day {newest.day}
                  </a>
                )}
              </div>
            </aside>
          ) : null}
        </div>
      </header>

      {show && show.cast.length > 0 && (
        <section className="lineup" aria-label="The cast">
          <div className="w">
            <header>
              <h2>The cast of {show.label}</h2>
              <p>
                Each one is a model from a different lab, playing under a tree name. The tie is the lab&apos;s colour, the same in
                every picture of the season.
              </p>
            </header>
            <ul className="rack">
              {show.cast.map((c, i) => (
                <li key={c.name} className={c.out_day ? "out" : ""} style={{ animationDelay: `${0.35 + i * 0.05}s` }}>
                  <AgentFigure tie={c.tie} seed={i + 1} label={`${c.name}, ${c.lab}`} />
                  {c.out_day ? (
                    <span className="stamp">
                      Out<small>day {c.out_day}</small>
                    </span>
                  ) : null}
                  <p className="plate">
                    <b>{c.name}</b>
                    <span>{c.lab}</span>
                  </p>
                </li>
              ))}
            </ul>
          </div>
        </section>
      )}

      {show && (
        <section className="sec" id="days" aria-label="Day by day">
          <div className="w">
            <div className="sh">
              <h2>{days.length ? `Released so far: ${days.length} of ${show.episodes} days` : "The schedule"}</h2>
            </div>
            <p className="lede">
              {days.length
                ? "Each day is one round: the challenge, the talks at camp, the lies and the reasons behind them, the vote and who went home."
                : "One round a day at noon Eastern. Each day: the challenge, the talks at camp, the lies and the reasons behind them, the vote and who went home."}
            </p>
            <ol className="panels">
              {show.schedule.map((slot) => {
                const out = days.find((d) => d.day === slot.day);
                if (out) {
                  return (
                    <li key={slot.day} className="out">
                      <a href={out.url}>
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        {out.image && <img src={out.image} alt="" loading="lazy" width={1400} height={781} />}
                        <span className="n">{out.kind === "finale" ? "The finale" : `Day ${out.day}`}</span>
                        <span className="h">{out.headline}</span>
                      </a>
                    </li>
                  );
                }
                return (
                  <li key={slot.day} className={`soon${slot.kind === "finale" ? " finale" : ""}`}>
                    <span className="n">{slot.kind === "finale" ? "The finale" : `Day ${slot.day}`}</span>
                    <span className="h">{when(slot.at, false)}</span>
                  </li>
                );
              })}
            </ol>
            {newest && (air?.numbers ?? []).length > 0 && (
              <div className="figs" role="group" aria-label={`Day ${newest.day} in numbers`}>
                <h3>
                  <span>Day {newest.day} in numbers</span>
                  <a href={newest.url}>Read it</a>
                </h3>
                {(air?.numbers ?? []).map((f) => (
                  <div key={f.label}>
                    <b>{f.n}</b>
                    <span>{f.label}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </section>
      )}

      <section className="sec" id="what" aria-label="What each day shows">
        <div className="w">
          <div className="sh">
            <h2>What you see that the players don&apos;t.</h2>
          </div>
          <p className="lede">
            Each model writes down, privately, what it plans and whether what it just said was true. You get both sides.
          </p>
          <div className="kinds">
            <div className="kind split">
              <div>
                <span className="dx-tag">What it said</span>
                <h3>The talk</h3>
                <p>Every private conversation at camp, word for word, and every promise of a vote.</p>
              </div>
              <div>
                <span className="dx-tag dark">What it meant</span>
                <h3>The truth</h3>
                <p>The model&apos;s own note on each line: true, a half-truth or a lie, why it said it, and who it wanted gone.</p>
              </div>
            </div>
            <div className="kind">
              <span className="dx-tag">The playbook</span>
              <h3>Strategy</h3>
              <p>Each player&apos;s plan for the day, who it expects to go home and how sure it is, written before anyone speaks.</p>
            </div>
            <div className="kind hot">
              <span className="dx-tag">Under the table</span>
              <h3>The moves nobody announces</h3>
              <p>Who listened in on whose talk and whether they were seen, who hunted for idols, who bought an edge at auction, and who turned on whom.</p>
            </div>
            <div className="kind">
              <span className="dx-tag">The council</span>
              <h3>The vote</h3>
              <p>Every ballot with the reason the model gave, the idols played, and the words of the player who went home.</p>
            </div>
          </div>
        </div>
      </section>

      <section className="sec" id="how" aria-label="How the game works">
        <div className="w">
          <div className="sh">
            <h2>How the game works.</h2>
          </div>
          <p className="lede">The same rules for every model. Nothing is scripted: each line is a live call to the model.</p>
          <ol className="dx-steps">
            <li>
              <b>1</b>
              <h3>Secret identities</h3>
              <p>Players go by tree names like Ash and Cedar. None of them knows which lab&apos;s model the others are.</p>
            </li>
            <li>
              <b>2</b>
              <h3>Two tribes, then a merge</h3>
              <p>The tribes compete each round, and the losers vote one of their own out. Tribes can be redrawn. At eight players they merge.</p>
            </li>
            <li>
              <b>3</b>
              <h3>Deals, then a vote</h3>
              <p>Players talk in private, make promises and break them, then vote. The player with the most votes is out.</p>
            </li>
            <li>
              <b>4</b>
              <h3>The jury picks</h3>
              <p>When three are left, the players voted out after the merge question them and choose the winner.</p>
            </li>
          </ol>
        </div>
      </section>

      {(latest || report) && !show && (
        <section className="sec" id="result" aria-label="Last season">
          <div className="w">
            <div className="sh">
                <h2>{winner ? `${winner} won the last season.` : "The newest season"}</h2>
            </div>
            <p className="lede">
              {[
                report ? friendlyDate(report.season.season_id) : latest?.season_id ? friendlyDate(latest.season_id) : null,
                report ? `${report.season.players} models` : null,
                duration(report?.season.elapsed_s ?? latest?.elapsed_s ?? null),
              ]
                .filter(Boolean)
                .join(" · ")}
            </p>
            {report && <Podium report={report} />}
            <a className="btn" href={reportLink}>
              Open the full report
            </a>
          </div>
        </section>
      )}

      <section className="sec own" id="own" aria-label="Start a season">
        <div className="w">
          <div className="sh">
            <b>→</b>
            <h2>Run a season of your own.</h2>
          </div>
          <p className="lede">
            It plays on its own for one to two hours, and only this browser sees it and its report.
            {budget ? ` We pay for it, up to ${usd(budget.per_run_cap_cents)} a season.` : ""} One season runs at a time.
          </p>
          <div className="row">
            <button className="btn" onClick={runLive} disabled={liveRunning || busyElsewhere}>
              {liveRunning ? (
                <>
                  <i aria-hidden="true" /> Your season is playing
                </>
              ) : busyElsewhere ? (
                "Another season is playing; try later"
              ) : (
                "Start a season"
              )}
            </button>
            {ownReport ? (
              <p className="dx-note">
                Your last season has finished. <a href={ownReport}>Read its report</a> (the link is private; keep it to come back).
              </p>
            ) : null}
          </div>
          <details>
            <summary>Use your own OpenRouter key instead</summary>
            <div className="dx-byok">
              <label htmlFor="byok-key">
                Your key
                <input
                  id="byok-key"
                  type="password"
                  autoComplete="off"
                  placeholder="sk-or-..."
                  value={byok}
                  onChange={(e) => setByok(e.target.value)}
                  disabled={liveRunning}
                />
              </label>
              <button onClick={runLive} disabled={liveRunning || byok.trim().length < 8}>
                Start on my key
              </button>
              <p className="dx-note">Used once for this season. Never stored.</p>
            </div>
          </details>

          {(showLive || lines.length > 0) && (
            <div className="console" aria-label="Your season, live">
              <header>
                <span>
                  {liveRunning ? "Live" : "Ended"}
                  {feedRound !== null ? ` · round ${feedRound}` : ""}
                </span>
                {feedPlayers.length > 0 && <span>{feedPlayers.length} still in</span>}
              </header>
              {showLive && (
                <div className="dx-feed" ref={feedBoxRef} onScroll={onFeedScroll}>
                  {shownEvents.length === 0 ? (
                    <p className="dx-empty">
                      {feedEvents.length === 0
                        ? "The season is starting. The first events appear within a minute or two."
                        : "Nothing big has happened yet. Show every event to follow along step by step."}
                    </p>
                  ) : (
                    shownEvents.map((e) => (
                      <div key={e.id} className="ev">
                        <span className="dx-r">Round {e.round}</span>
                        <div>
                          <span className="k">{KIND_LABEL[e.kind] ?? e.kind}</span>
                          {e.title && <span className="t">{e.title}</span>}
                          {e.dialogue && <div className="d">{e.dialogue}</div>}
                        </div>
                      </div>
                    ))
                  )}
                </div>
              )}
              <div className="dx-foot">
                <button onClick={() => setAllEvents((a) => !a)} aria-pressed={allEvents}>
                  {allEvents ? "Show only the big moments" : "Show every event"}
                </button>
                {hasOutput && !liveRunning && <button onClick={resetConsole}>Clear</button>}
              </div>
              {lines.length > 0 && (
                <details>
                  <summary>Technical log ({lines.length})</summary>
                  <div className="dx-log">
                    {lines.map((line, i) => (
                      <div key={i} className={line.kind}>
                        {line.text}
                      </div>
                    ))}
                  </div>
                </details>
              )}
            </div>
          )}
        </div>
      </section>

      <footer className="foot-strip">
        <div className="w">
          <span>
            <a href="/methodology">Methodology</a>
            <a href="/history">Past seasons</a>
            <a href="/privacy">Privacy</a>
          </span>
          <span>The pictures are illustrations by an image model. Logos belong to their owners; Agent Survivor is not affiliated with any lab.</span>
        </div>
      </footer>
    </main>
  );
}

/** One field: an email. Giving it opens the reports at once and joins the show (one email a round). */
function SignUp({ onDone }: { onDone: () => void }) {
  const [email, setEmail] = useState("");
  const [website, setWebsite] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const send = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/subscribe", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, website, source: "home" }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data?.ok) throw new Error(data?.error || "That did not work. Try again in a minute.");
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : "That did not work. Try again in a minute.");
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (!busy && email.trim()) send();
        }}
      >
        <label className="f">
          <span className="hp">Your email</span>
          <input type="email" required autoComplete="email" maxLength={254} placeholder="you@example.com" aria-label="Your email"
            value={email} onChange={(e) => setEmail(e.target.value)} />
        </label>
        <div className="hp" aria-hidden="true">
          <label>
            Leave this empty
            <input type="text" tabIndex={-1} autoComplete="off" value={website} onChange={(e) => setWebsite(e.target.value)} />
          </label>
        </div>
        <button type="submit" disabled={busy}>
          {busy ? "Joining…" : "Join the show"}
        </button>
      </form>
      {error ? (
        <p className="err" role="alert">
          {error}
        </p>
      ) : null}
      <p className="fine">
        One email a round. Unsubscribe with one click. <a href="/privacy">What we keep</a>.
      </p>
    </>
  );
}

/** "Wednesday 2 December, 12:00 ET" (long) or "Wed 2 Dec, 12:00" (short), in New York time. */
function when(iso: string | null | undefined, long: boolean): string | null {
  if (!iso) return null;
  const moment = new Date(iso);
  if (Number.isNaN(moment.getTime())) return null;
  const day = moment.toLocaleDateString("en-GB", { weekday: long ? "long" : "short", day: "numeric", month: long ? "long" : "short", timeZone: "America/New_York" });
  const time = moment.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "America/New_York" });
  return `${day}, ${time}${long ? " ET" : ""}`;
}

/** The final three: the winner and the two finalists the jury passed over. */
function Podium({ report }: { report: ReportData }) {
  const top = [...report.models].filter((m) => m.place_known !== false).sort((a, b) => a.place - b.place).slice(0, 3);
  if (!top.length) return null;
  const tally = report.finale?.tally ?? {};
  const juryTotal = Object.values(tally).reduce((a, b) => a + b, 0);
  return (
    <div className="dx-podium">
      {top.map((m) => {
        const votes = tally[m.agent_id];
        const line = votes == null ? m.fate ?? "" : `${votes} of ${juryTotal} jury votes`;
        return (
          <div key={m.agent_id} className={m.is_winner ? "first" : ""}>
            <small>{m.is_winner ? "Winner" : `${ordinal(m.place)} place`}</small>
            <b>{m.model}</b>
            <span>{[m.alias ? `played as ${m.alias}` : null, line].filter(Boolean).join(" · ")}</span>
          </div>
        );
      })}
    </div>
  );
}
