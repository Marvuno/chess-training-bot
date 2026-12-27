import React, { useEffect, useMemo, useState, useCallback } from "react";
const BOT = (typeof window !== "undefined" && window.BOT_NAME) || "Castle";

// Puzzles from your own games: find the move you missed.
const pieceSrc = (p) => `/static/pieces/${p === p.toUpperCase() ? "w" : "b"}${p.toUpperCase()}.svg`;
const FILES = "abcdefgh";

function fenBoard(fen) {
  const out = {};
  const rows = (fen || "").split(" ")[0].split("/");
  rows.forEach((row, r) => {
    let f = 0;
    for (const ch of row) {
      if (/\d/.test(ch)) f += parseInt(ch, 10);
      else { out[FILES[f] + (8 - r)] = ch; f += 1; }
    }
  });
  return out;
}

function arrowPolygon(x1, y1, x2, y2, w) {
  const dx = x2 - x1, dy = y2 - y1, L = Math.hypot(dx, dy) || 1;
  const ux = dx / L, uy = dy / L, px = -uy, py = ux;
  const head = Math.min(0.42, L * 0.45), hw = Math.max(w * 2.3, 0.28);
  const sx = x1 + ux * 0.18, sy = y1 + uy * 0.18;
  const bx = x2 - ux * head, by = y2 - uy * head;
  const p = (x, y) => `${x.toFixed(3)},${y.toFixed(3)}`;
  return [p(sx + px * w / 2, sy + py * w / 2), p(bx + px * w / 2, by + py * w / 2), p(bx + px * hw / 2, by + py * hw / 2),
          p(x2, y2), p(bx - px * hw / 2, by - py * hw / 2), p(bx - px * w / 2, by - py * w / 2),
          p(sx - px * w / 2, sy - py * w / 2)].join(" ");
}

// ---- sounds: synthesised (wood-like knocks), no audio files needed ----
let _ctx = null;
function audio() {
  if (!_ctx) {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    _ctx = new AC();
  }
  if (_ctx.state === "suspended") _ctx.resume();
  return _ctx;
}
function knock(delay, freq, gain, dur) {
  const ctx = audio(); if (!ctx) return;
  const t = ctx.currentTime + delay;
  const len = Math.floor(ctx.sampleRate * dur);
  const buf = ctx.createBuffer(1, len, ctx.sampleRate);
  const d = buf.getChannelData(0);
  for (let i = 0; i < len; i++) d[i] = (Math.random() * 2 - 1) * Math.pow(1 - i / len, 4);
  const src = ctx.createBufferSource(); src.buffer = buf;
  const bp = ctx.createBiquadFilter(); bp.type = "bandpass"; bp.frequency.value = freq; bp.Q.value = 3;
  const g = ctx.createGain(); g.gain.setValueAtTime(gain, t); g.gain.exponentialRampToValueAtTime(0.001, t + dur);
  src.connect(bp); bp.connect(g); g.connect(ctx.destination); src.start(t);
}
function tone(delay, freq, gain, dur, type = "sine") {
  const ctx = audio(); if (!ctx) return;
  const t = ctx.currentTime + delay;
  const o = ctx.createOscillator(); o.type = type; o.frequency.value = freq;
  const g = ctx.createGain(); g.gain.setValueAtTime(0.0001, t);
  g.gain.exponentialRampToValueAtTime(gain, t + 0.01); g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
  o.connect(g); g.connect(ctx.destination); o.start(t); o.stop(t + dur + 0.02);
}
const SFX = {
  move: (d = 0) => knock(d, 1100, 1.4, 0.09),
  capture: (d = 0) => { knock(d, 700, 1.8, 0.11); knock(d + 0.035, 1500, 1.0, 0.08); },
  check: (d = 0) => { knock(d, 1100, 1.4, 0.09); tone(d + 0.02, 990, 0.06, 0.18); },
  error: (d = 0) => { tone(d, 196, 0.08, 0.22, "triangle"); tone(d + 0.12, 165, 0.07, 0.25, "triangle"); },
  done: (d = 0) => { tone(d, 660, 0.07, 0.25); tone(d + 0.15, 880, 0.07, 0.35); },
};

function soundFor(san) {
  if (!san) return null;
  if (/[+#]/.test(san)) return SFX.check;
  if (san.includes("x")) return SFX.capture;
  return SFX.move;
}
const soundPref = () => { try { return localStorage.getItem("reviewSound") !== "off"; } catch (e) { return true; } };

async function post(url, body) {
  try {
    const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return await r.json();
  } catch (e) {
    return { error: `Couldn't Reach the App (${e}). Is LAUNCH.bat Running?` };
  }
}

const PHASES = [["", "All"], ["opening", "Opening"], ["middlegame", "Middlegame"], ["endgame", "Endgame"]];
const SOURCES = [["", "All Games"], ["lichess", "Lichess"], ["chesscom", "Chess.com"], ["castle", `Vs ${BOT}`]];

export default function PuzzleBody({ initial }) {
  const [summary, setSummary] = useState(initial.summary || {});
  const [job, setJob] = useState(initial.job || {});
  const [phase, setPhase] = useState("");
  const [source, setSource] = useState("");
  const [tt, setTt] = useState(false);
  const [opening, setOpening] = useState(initial.opening || "");   // from the Report Card's "Puzzles From It"
  const [pz, setPz] = useState(null);           // current puzzle (no answer)
  const [loading, setLoading] = useState(false);
  const [sel, setSel] = useState(null);
  const [tries, setTries] = useState(0);        // wrong tries on this puzzle
  const [result, setResult] = useState(null);   // answer reveal once done
  const [note, setNote] = useState(null);       // feedback line
  const [session, setSession] = useState({ done: 0, first: 0 });
  const [months, setMonths] = useState(6);
  const [jobMsg, setJobMsg] = useState(null);
  const [sound, setSound] = useState(soundPref());
  const toggleSound = (on) => { setSound(on); try { localStorage.setItem("reviewSound", on ? "on" : "off"); } catch (e) { /* ignore */ } };
  const play = (fn, d = 0) => { if (sound && fn) fn(d); };

  const qs = useCallback(() => `phase=${phase}&source=${source}&tt=${tt ? 1 : 0}&opening=${encodeURIComponent(opening)}`, [phase, source, tt, opening]);

  const load = useCallback(async (skip = "") => {
    setLoading(true); setSel(null); setTries(0); setResult(null); setNote(null);
    try {
      const r = await (await fetch(`/api/puzzles/next?${qs()}&skip=${encodeURIComponent(skip)}`)).json();
      setPz(r.puzzle); setSummary(r.summary || {});
      if (r.puzzle && r.puzzle.prev) play(SFX.move);  // the opponent's move that set up the puzzle
    } catch (e) {
      setNote({ bad: true, text: `Couldn't Load a Puzzle (${e}).` });
    }
    setLoading(false);
  }, [qs]);

  useEffect(() => { load(); }, [load]);

  // poll the "find puzzles in older games" job while it runs
  useEffect(() => {
    if (!job.running) return undefined;
    const t = setInterval(async () => {
      try {
        const r = await (await fetch(`/api/puzzles/status?${qs()}`)).json();
        setJob(r.job); setSummary(r.summary);
        if (!r.job.running) { clearInterval(t); if (!pz) load(); }
      } catch (e) { /* keep polling */ }
    }, 2500);
    return () => clearInterval(t);
  }, [job.running, qs, pz, load]);

  const backfill = async () => {
    const r = await post("/api/puzzles/backfill", { months });
    setJobMsg(r.message || r.error);
    setJob({ ...job, running: true, stage: "Starting", done: 0, total: 0, found: 0 });
  };

  const fen = result ? result.fen_after : pz ? pz.fen : "8/8/8/8/8/8/8/8 w";
  const pieces = useMemo(() => fenBoard(fen), [fen]);
  const side = pz ? pz.side : "white";
  const ranks = side === "white" ? [8, 7, 6, 5, 4, 3, 2, 1] : [1, 2, 3, 4, 5, 6, 7, 8];
  const files = side === "white" ? FILES.split("") : FILES.split("").reverse();
  const active = pz && !result && !loading;
  const last = result ? result.last : pz && pz.prev ? [pz.prev.slice(0, 2), pz.prev.slice(2, 4)] : null;

  const answer = async (uci) => {
    setLoading(true);
    const r = await post("/api/puzzles/answer", { id: pz.id, move: uci, first: tries === 0 });
    setLoading(false); setSel(null);
    if (r.error) { setNote({ bad: true, text: r.error }); return; }
    if (r.illegal) { play(SFX.error); setNote({ bad: true, text: "That Move Isn't Legal Here." }); return; }
    if (r.done) {
      play(soundFor(r.move_san)); play(SFX.done, 0.18);
      setResult(r);
      setSession((s) => ({ done: s.done + 1, first: s.first + (tries === 0 ? 1 : 0) }));
      setNote({ good: true, text: tries === 0 ? (r.exact ? "Correct!" : "Correct - Also a Good Move.") : "Got It on the Second Try." });
      return;
    }
    play(SFX.error);
    if (tries === 0) {
      setTries(1);
      setNote({ bad: true, text: r.same_as_game ? "That's What You Played in the Game. Look Again - One More Try." : "Not Quite. One More Try." });
    } else {
      const g = await post("/api/puzzles/answer", { id: pz.id, give_up: true });
      play(soundFor(g.move_san), 0.45);
      setResult(g);
      setSession((s) => ({ done: s.done + 1, first: s.first }));
      setNote({ bad: true, text: "Not This Time - Here's the Move." });
    }
  };

  const giveUp = async () => {
    const g = await post("/api/puzzles/answer", { id: pz.id, give_up: true });
    play(soundFor(g.move_san));
    setResult(g);
    setSession((s) => ({ done: s.done + 1, first: s.first }));
    setNote({ bad: true, text: "Here's the Move. It Comes Back Tomorrow." });
  };

  const retire = async () => {
    await post("/api/puzzles/retire", { id: pz.id });
    load(pz.id);
  };

  const clickSquare = (sq) => {
    if (!active) return;
    const piece = pieces[sq];
    const mine = piece && ((piece === piece.toUpperCase()) === (side === "white"));
    if (sel && sq !== sel) {
      if (mine) { setSel(sq); return; }
      if ((pz.legal[sel] || []).includes(sq)) {
        const p = pieces[sel];
        const promo = p && p.toLowerCase() === "p" && (sq[1] === "8" || sq[1] === "1") ? "q" : "";
        answer(sel + sq + promo);
      } else {
        setSel(null);
      }
      return;
    }
    if (mine) setSel(sq === sel ? null : sq);
  };

  const targets = sel && pz ? (pz.legal[sel] || []) : [];
  const rate = session.done ? Math.round((100 * session.first) / session.done) : null;
  const running = job && job.running;

  return (
    <div className="columns">
      <div className="col">
        <section className="panel">
          <div className="panel-head">
            <h2 className="panel-title">Your Puzzles</h2>
            <span className="panel-note">{summary.total || 0} Puzzles</span>
          </div>
          <div className="pz-stats">
            {[["Due Today", summary.due], ["New", summary.new], ["Learned", summary.learned],
              ["Solve Rate", summary.solve_rate == null ? "\u2014" : `${summary.solve_rate}%`]].map(([k, v]) => (
              <div key={k}><div className="sub-label">{k}</div><div className="pz-num">{v == null ? 0 : v}</div></div>
            ))}
          </div>
          {opening && (
            <div className="field-hint" style={{ marginTop: 12 }}>
              Only Puzzles From the <b>{opening}</b>.{" "}
              <a href="#" onClick={(e) => { e.preventDefault(); setOpening(""); try { history.replaceState(null, "", "/puzzles"); } catch (x) { /* ignore */ } }}>Show All Openings</a>
            </div>
          )}
          <div className="sub-label" style={{ marginTop: 14 }}>Phase</div>
          <div className="sides" style={{ gridTemplateColumns: "repeat(4, 1fr)" }}>
            {PHASES.map(([v, l]) => (
              <label key={v || "all"} className={phase === v ? "side-opt is-on" : "side-opt"}>
                <input type="radio" checked={phase === v} onChange={() => setPhase(v)} />{l}
              </label>
            ))}
          </div>
          <div className="sub-label" style={{ marginTop: 12 }}>From</div>
          <div className="sides" style={{ gridTemplateColumns: "repeat(4, 1fr)" }}>
            {SOURCES.map(([v, l]) => (
              <label key={v || "all"} className={source === v ? "side-opt is-on" : "side-opt"}>
                <input type="radio" checked={source === v} onChange={() => setSource(v)} />{l}
              </label>
            ))}
          </div>
          <label className="checkline" style={{ marginTop: 12 }}>
            <input type="checkbox" checked={tt} onChange={(e) => setTt(e.target.checked)} />
            Include Time-Trouble Mistakes ({summary.time_trouble || 0}) &mdash; Moves Played With Under 15 Seconds
            (or 10% of the Starting Clock) Left. Hidden by Default: Those Are Usually About the Clock, Not the Position.
          </label>
        </section>

        <section className="panel">
          <div className="panel-head">
            <h2 className="panel-title">Find Puzzles in Older Games</h2>
            <span className="panel-note">{initial.imported || 0} Imported Lichess Games</span>
          </div>
          <p className="empty-note" style={{ marginTop: 0 }}>
            New Lichess Imports and Game Reviews Add Puzzles Automatically. For Games Imported Before, Run This Once.
            Each Mistake Is Re-Checked More Deeply by Stockfish and Kept Only if It Really Cost You (12%+ Winning Chances).
            Takes About a Second per Mistake, in the Background.
          </p>
          <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
            <div className="sides" style={{ gridTemplateColumns: "repeat(4, auto)" }}>
              {[[6, "6 Months"], [12, "1 Year"], [24, "2 Years"], [120, "All"]].map(([v, l]) => (
                <label key={v} className={months === v ? "side-opt is-on" : "side-opt"}>
                  <input type="radio" checked={months === v} onChange={() => setMonths(v)} disabled={running} />{l}
                </label>
              ))}
            </div>
            <button className="btn btn-primary" type="button" onClick={backfill} disabled={running}>
              {running ? "Working\u2026" : "Find Puzzles"}
            </button>
          </div>
          {running && (
            <div style={{ marginTop: 12 }}>
              <div className="pz-bar"><i style={{ width: `${job.total ? Math.round((100 * job.done) / job.total) : 3}%` }} /></div>
              <p className="empty-note" style={{ margin: "6px 0 0" }}>
                {job.stage}{job.total ? `: ${job.done} of ${job.total} Games` : ""} &middot; {job.found || 0} Puzzles Found So Far.
                You Can Solve Puzzles While This Runs.
              </p>
            </div>
          )}
          {!running && (job.message || jobMsg) && <p className="empty-note" style={{ marginTop: 10 }}>{job.message || jobMsg}</p>}
        </section>

        <section className="panel">
          <h2 className="panel-title" style={{ marginBottom: 11.2 }}>This Session</h2>
          <div className="pz-stats" style={{ gridTemplateColumns: "repeat(2, 1fr)" }}>
            <div><div className="sub-label">Puzzles Done</div><div className="pz-num">{session.done}</div></div>
            <div><div className="sub-label">First-Try Correct</div><div className="pz-num">{rate == null ? "\u2014" : `${rate}%`}</div></div>
          </div>
          <p className="empty-note" style={{ marginTop: 12 }}>
            Solved First Try: It Comes Back Later (1, 3, 7, 21, Then 60 Days). Missed: It Comes Back Tomorrow.
            You Get Two Tries; Any Move Stockfish Rates as Good as the Best One Counts.
          </p>
        </section>
      </div>

      <div className="col col-side">
        <section className="panel">
          <div className="panel-head">
            <h2 className="panel-title">{pz ? `Find the Best Move for ${side === "white" ? "White" : "Black"}` : "Puzzle"}</h2>
            <span className="panel-note">{pz ? pz.to_move : ""}</span>
          </div>
          {!pz && !loading && (
            <p className="empty-note">
              {summary.total ? "No Puzzles Left for These Filters Today. Change the Filters, or Come Back Tomorrow."
                : "No Puzzles Yet. Press Find Puzzles to Build Them From Your Imported Games."}
            </p>
          )}
          {pz && (
            <>
              <div style={{ position: "relative" }}>
                <div className="board">
                  {ranks.map((r, ri) => files.map((f, fi) => {
                    const sq = f + r;
                    const light = (FILES.indexOf(f) + r) % 2 === 0;  // a1 is dark, h1 light
                    const piece = pieces[sq];
                    const isLast = last && (last[0] === sq || last[1] === sq);
                    const isSel = sel === sq;
                    const cls = ["square", "sq-rel", light ? "light" : "dark", isLast || isSel ? "hit" : ""].filter(Boolean).join(" ");
                    return (
                      <div key={sq} className={cls} onClick={() => clickSquare(sq)}
                           style={{ cursor: active ? "pointer" : "default", outline: isSel ? "2px solid var(--color-accent)" : "none", outlineOffset: -2 }}>
                        {piece && <img className="piece-img" src={pieceSrc(piece)} alt={piece} draggable="false" />}
                        {targets.includes(sq) && <span className={piece ? "move-ring" : "move-dot"} />}
                        {fi === 0 && <span className={"coord coord-rank " + (light ? "on-light" : "on-dark")}>{r}</span>}
                        {ri === 7 && <span className={"coord coord-file " + (light ? "on-light" : "on-dark")}>{f}</span>}
                      </div>
                    );
                  }))}
                </div>
                {result && result.best && (
                  <svg viewBox="0 0 8 8" className="arrow-layer">
                    {(() => {
                      const c = (sq) => [files.indexOf(sq[0]) + 0.5, ranks.indexOf(parseInt(sq[1], 10)) + 0.5];
                      const [x1, y1] = c(result.best.slice(0, 2)), [x2, y2] = c(result.best.slice(2, 4));
                      return <polygon points={arrowPolygon(x1, y1, x2, y2, 0.2)} fill="rgba(21, 120, 27, 0.75)" />;
                    })()}
                  </svg>
                )}
              </div>
              <div className="line-name" style={{ minHeight: 30, color: note ? (note.good ? "var(--sage)" : "var(--ember)") : "var(--color-neutral-300)" }}>
                {note ? note.text : "Click a Piece, Then Its Destination."}
              </div>
              {result && (
                <div className="pz-reveal">
                  <p><b>Best: {result.best_san}</b> &mdash; Winning Chances {result.win_best}%.</p>
                  {result.line && <p className="muted">Line: {result.line}</p>}
                  <p>In the Game You Played <b>{result.played_san}</b> (Winning Chances {result.win_played}%).
                    {result.punish ? <> Then: <span className="muted">{result.punish}</span></> : null}</p>
                </div>
              )}
              <label className="checkline" style={{ marginTop: 6 }}>
                <input type="checkbox" checked={sound} onChange={(e) => toggleSound(e.target.checked)} /> Move Sounds
              </label>
              <div className="pz-meta">
                {pz.opponent ? `Vs ${pz.opponent}` : ""}{pz.date ? ` \u00b7 ${pz.date}` : ""}{pz.opening ? ` \u00b7 ${pz.opening}` : ""}
                {pz.time_trouble ? <span className="pill" style={{ marginLeft: 8 }}>Time Trouble</span> : null}
              </div>
              <div style={{ display: "flex", gap: 10, marginTop: 12, flexWrap: "wrap" }}>
                {result
                  ? <button className="btn btn-primary" type="button" onClick={() => load(pz.id)}>Next Puzzle</button>
                  : <button className="btn btn-ghost" type="button" onClick={giveUp} disabled={loading}>Show Answer</button>}
                {pz.url && <a className="btn btn-ghost" href={pz.url} target="_blank" rel="noreferrer">Open the Game</a>}
                {result && <button className="btn btn-ghost" type="button" onClick={retire}
                                   title="Hide This Puzzle for Good">Bad Puzzle &mdash; Remove</button>}
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
