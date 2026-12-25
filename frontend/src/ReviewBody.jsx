import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

// Cburnett piece images (see static/pieces/README.txt)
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

function arrowPolygon(x1, y1, x2, y2, w) {
  const dx = x2 - x1, dy = y2 - y1, L = Math.hypot(dx, dy) || 1;
  const ux = dx / L, uy = dy / L, px = -uy, py = ux;
  const head = Math.min(0.6, L * 0.5), hw = Math.max(w * 2.6, 0.5);
  const sx = x1 + ux * 0.18, sy = y1 + uy * 0.18;
  const bx = x2 - ux * head, by = y2 - uy * head;
  const p = (x, y) => `${x.toFixed(3)},${y.toFixed(3)}`;
  return [p(sx + px * w / 2, sy + py * w / 2), p(bx + px * w / 2, by + py * w / 2), p(bx + px * hw / 2, by + py * hw / 2),
          p(x2, y2), p(bx - px * hw / 2, by - py * hw / 2), p(bx - px * w / 2, by - py * w / 2),
          p(sx - px * w / 2, sy - py * w / 2)].join(" ");
}

const KIND_COLOR = {
  blunder: "#cf8173", mistake: "#d2a45f", only_move: "#8db39a", opponent_error: "#8aa6c8", drift: "#a99cc9",
};

function Board({ fen, flip, arrows = [], last }) {
  const pieces = fenBoard(fen);
  const ranks = flip ? [1, 2, 3, 4, 5, 6, 7, 8] : [8, 7, 6, 5, 4, 3, 2, 1];
  const files = flip ? FILES.split("").reverse() : FILES.split("");
  const c = (sq) => [files.indexOf(sq[0]) + 0.5, ranks.indexOf(parseInt(sq[1], 10)) + 0.5];
  return (
    <div style={{ position: "relative" }}>
      <div className="board">
        {ranks.map((r, ri) => files.map((f, fi) => {
          const sq = f + r;
          const light = (FILES.indexOf(f) + r) % 2 === 1;
          const hit = last && (last.slice(0, 2) === sq || last.slice(2, 4) === sq);
          return (
            <div key={sq} className={["square", "sq-rel", light ? "light" : "dark", hit ? "hit" : ""].join(" ")}>
              {pieces[sq] && <img className="piece-img" src={pieceSrc(pieces[sq])} alt={pieces[sq]} draggable="false" />}
              {fi === 0 && <span className={"coord coord-rank " + (light ? "on-light" : "on-dark")}>{r}</span>}
              {ri === 7 && <span className={"coord coord-file " + (light ? "on-light" : "on-dark")}>{f}</span>}
            </div>
          );
        }))}
      </div>
      {arrows.length > 0 && (
        <svg viewBox="0 0 8 8" className="arrow-layer">
          {arrows.map((a, i) => {
            const [x1, y1] = c(a.uci.slice(0, 2)), [x2, y2] = c(a.uci.slice(2, 4));
            return <polygon key={i} points={arrowPolygon(x1, y1, x2, y2, 0.26)} fill={a.color} />;
          })}
        </svg>
      )}
    </div>
  );
}

// Eval at a ply, White's view. Older saved reviews stored it from your view.
function whiteEval(rv, at) {
  let e = rv.evals[at];
  const flipSign = rv.evals_pov !== "white" && rv.color === "black";
  if (e === "Mate" || e === "Getting Mated") {
    const whiteMates = (e === "Mate") !== flipSign;
    return whiteMates ? "M" : "-M";
  }
  if (flipSign) e = e.startsWith("-") ? "+" + e.slice(1) : "-" + e.replace("+", "");
  return e;
}

// chess.com-style eval bar: white's share fills from White's side of the board.
function EvalBar({ whitePct, label, flip, dim }) {
  const w = Math.max(2, Math.min(98, whitePct));
  const whiteAhead = whitePct >= 50;
  return (
    <div className="eval-bar" style={{ opacity: dim ? 0.55 : 1 }} title="Evaluation (White's View)">
      <div className="eval-fill" style={{ height: `${w}%`, [flip ? "top" : "bottom"]: 0 }} />
      <span className="eval-label" style={{ [whiteAhead !== flip ? "bottom" : "top"]: 4,
                                            color: whiteAhead ? "#222" : "#eee" }}>{label}</span>
    </div>
  );
}

// Your winning chances over the game, with the moments marked.
function EvalGraph({ wp, moments, ply, onPick }) {
  const W = 640, H = 150, n = Math.max(1, wp.length - 1);
  const x = (i) => (i / n) * W;
  const y = (v) => H - (v / 100) * H;
  const pts = wp.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  const ref = useRef(null);
  const click = (e) => {
    const r = ref.current.getBoundingClientRect();
    onPick(Math.max(0, Math.min(n, Math.round(((e.clientX - r.left) / r.width) * n))));
  };
  return (
    <svg ref={ref} viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: 150, cursor: "pointer", display: "block" }}
         preserveAspectRatio="none" onClick={click}>
      <rect x="0" y="0" width={W} height={H / 2} fill="rgba(236,226,204,0.04)" />
      <rect x="0" y={H / 2} width={W} height={H / 2} fill="rgba(0,0,0,0.22)" />
      <line x1="0" x2={W} y1={H / 2} y2={H / 2} stroke="rgba(255,255,255,0.25)" strokeDasharray="4 4" />
      <defs>
        <linearGradient id="wpFill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#d3bf94" stopOpacity="0.30" />
          <stop offset="0.5" stopColor="#d4a951" stopOpacity="0.06" />
          <stop offset="1" stopColor="#cf8173" stopOpacity="0.22" />
        </linearGradient>
      </defs>
      <polygon points={`0,${H / 2} ${pts} ${W},${H / 2}`} fill="url(#wpFill)" />
      <polyline points={pts} fill="none" stroke="#d3bf94" strokeWidth="2" vectorEffect="non-scaling-stroke" />
      {moments.filter((m) => m.kind === "drift").map((m) => (
        <rect key={"d" + m.ply} x={x(m.ply)} y="0" width={Math.max(2, x(m.ply_end + 1) - x(m.ply))} height={H}
              fill="rgba(169,156,201,0.14)" />
      ))}
      <line x1={x(ply)} x2={x(ply)} y1="0" y2={H} stroke="rgba(255,255,255,0.6)" strokeWidth="1" vectorEffect="non-scaling-stroke" />
      {moments.map((m) => (
        <circle key={m.ply} cx={x(m.ply + 1)} cy={y(wp[m.ply + 1])} r="5" fill={KIND_COLOR[m.kind] || "#fff"}
                stroke="#111" strokeWidth="1" vectorEffect="non-scaling-stroke" />
      ))}
    </svg>
  );
}

function moveLabel(i, san) {
  return i % 2 === 0 ? `${i / 2 + 1}.${san}` : `${Math.floor(i / 2) + 1}...${san}`;
}

export default function ReviewBody({ initial }) {
  const id = initial.id;
  const [st, setSt] = useState(null);
  const [ply, setPly] = useState(0);
  const [sel, setSel] = useState(null);             // selected moment index
  const [line, setLine] = useState(null);           // {moves:[{san,fen,uci}], idx, title}
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState(null);       // {text, busy, ply}
  const [coachBusy, setCoachBusy] = useState(false);
  const [sound, setSound] = useState(soundPref());
  const toggleSound = (on) => { setSound(on); try { localStorage.setItem("reviewSound", on ? "on" : "off"); } catch (e) { /* ignore */ } };
  const prevPly = useRef(null);
  const prevLineIdx = useRef(null);
  const timer = useRef(null);

  const poll = useCallback(() => {
    fetch(`/api/review/${id}`).then((r) => r.json()).then((d) => {
      setSt(d);
      if (d.status === "running") timer.current = setTimeout(poll, 1000);
    }).catch(() => setSt({ status: "error", error: "Could Not Reach the App." }));
  }, [id]);

  const start = (force) => {
    fetch(`/api/review/${id}`, { method: "POST", headers: { "Content-Type": "application/json" },
                                 body: JSON.stringify({ force: !!force }) })
      .then(() => { clearTimeout(timer.current); setSt({ status: "running", progress: 0 }); setTimeout(poll, 500); });
  };

  useEffect(() => {
    fetch(`/api/review/${id}`).then((r) => r.json()).then((d) => {
      if (d.status === "none") start(false); else { setSt(d); if (d.status === "running") timer.current = setTimeout(poll, 1000); }
    });
    return () => clearTimeout(timer.current);
  }, [id]);

  const rv = st && st.review;
  const n = rv ? rv.fens.length - 1 : 0;

  useEffect(() => {
    const key = (e) => {
      if (!rv) return;
      if (line) {
        if (e.key === "ArrowRight") setLine((l) => ({ ...l, idx: Math.min(l.moves.length, l.idx + 1) }));
        if (e.key === "ArrowLeft") setLine((l) => ({ ...l, idx: Math.max(0, l.idx - 1) }));
        if (e.key === "Escape") setLine(null);
        return;
      }
      if (e.key === "ArrowRight") setPly((p) => Math.min(n, p + 1));
      if (e.key === "ArrowLeft") setPly((p) => Math.max(0, p - 1));
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [rv, line, n]);

  // move sounds: stepping forward plays the move's sound; going back is silent
  useEffect(() => {
    if (!rv) return;
    if (prevPly.current != null && sound && !line && ply > prevPly.current && ply > 0) {
      const f = soundFor(rv.sans[ply - 1]); if (f) f();
    }
    prevPly.current = ply;
  }, [ply, rv]);
  useEffect(() => {
    if (!line) { prevLineIdx.current = null; return; }
    if (sound && line.idx > 0 && (prevLineIdx.current == null || line.idx > prevLineIdx.current)) {
      const f = soundFor(line.moves[line.idx - 1] && line.moves[line.idx - 1].san); if (f) f();
    }
    prevLineIdx.current = line.idx;
  }, [line && line.idx, line && line.moves]);

  const moment = rv && sel != null ? rv.moments[sel] : null;
  const llm = rv && rv.llm ? rv.llm : null;
  const ask = () => {
    if (!question.trim()) return;
    const at = line ? line.base : ply;
    setAnswer({ busy: true, ply: at });
    fetch(`/api/review/${id}/ask`, { method: "POST", headers: { "Content-Type": "application/json" },
                                     body: JSON.stringify({ ply: at, question }) })
      .then((r) => r.json())
      .then((d) => setAnswer({ ply: at, text: d.answer || d.error, note: d.engine_only ? "Engine Facts Only (No Gemini Key)" : d.error ? `Coach Unavailable: ${d.error}` : null }))
      .catch(() => setAnswer({ ply: at, text: "Could Not Reach the App." }));
  };
  const recoach = () => {
    setCoachBusy(true);
    fetch(`/api/review/${id}/coach`, { method: "POST" }).then((r) => r.json())
      .then((d) => { setCoachBusy(false); if (d.review) setSt({ status: "done", review: d.review }); });
  };
  const pickMoment = (i) => { setSel(i); setLine(null); setPly(rv.moments[i].ply); };

  if (!st || st.status === "running" || st.status === "none") {
    return (
      <section className="panel" style={{ maxWidth: 560 }}>
        <h2 className="panel-title">Analysing Your Game&hellip;</h2>
        <div className="tree-pop-bar" style={{ height: 8, margin: "14px 0" }}>
          <span style={{ width: `${(st && st.progress) || 2}%` }} />
        </div>
        <p className="empty-note">{(st && st.text) || "Starting"} &mdash; Usually 10&ndash;30 Seconds.</p>
      </section>
    );
  }
  if (st.status === "error") {
    return (
      <section className="panel" style={{ maxWidth: 560 }}>
        <h2 className="panel-title">Review Failed</h2>
        <p className="empty-note">{st.error}</p>
        <button className="btn" onClick={() => start(true)}>Try Again</button>
      </section>
    );
  }

  // what the board shows
  let fen = rv.fens[ply], last = ply > 0 ? rv.ucis[ply - 1] : null, arrows = [];
  if (line) {
    fen = line.idx === 0 ? rv.fens[line.base] : line.moves[line.idx - 1].fen;
    last = line.idx === 0 ? null : line.moves[line.idx - 1].uci;
  } else if (moment && ply === moment.ply) {
    const best = moment.top[0];
    if (best && best.uci !== moment.played_uci) arrows.push({ uci: best.uci, color: "rgba(21,140,60,0.85)" });
    arrows.push({ uci: moment.played_uci, color: moment.yours ? "rgba(214,70,82,0.75)" : "rgba(90,120,230,0.75)" });
  }
  const flip = rv.color === "black";
  const s = rv.summary;
  const result = rv.score === 1 ? "Win" : rv.score === 0 ? "Loss" : rv.score != null ? "Draw" : "";

  return (
    <div className="columns">
      <div>
        <section className="panel">
          <div className="panel-head">
            <h2 className="panel-title">{rv.opening || "Game"}</h2>
            <span className="panel-note">
              {rv.opponent ? `Vs ${rv.opponent}${rv.engine ? ` (${rv.engine})` : ""}` : ""}{result ? ` · ${result}` : ""}{" · "}
              <a href={rv.url} target="_blank" rel="noopener">Open on {rv.source === "chesscom" ? "Chess.com" : "Lichess"}</a>
            </span>
          </div>
          {rv.partial && (
            <p className="empty-note" style={{ color: "#e8a24a" }}>
              Lichess Could Not Be Reached, So Only the Stored Moves (First 30 Half-Moves) Were Reviewed.
            </p>
          )}
          <div className="kpi-row" style={{ display: "flex", gap: 18, flexWrap: "wrap", margin: "4px 0 10px" }}>
            <span><b style={{ color: KIND_COLOR.blunder }}>{s.blunders}</b> Blunders</span>
            <span><b style={{ color: KIND_COLOR.mistake }}>{s.mistakes}</b> Mistakes</span>
            <span><b>{s.missed_wins}</b> Missed Wins</span>
            <span><b style={{ color: KIND_COLOR.only_move }}>{s.only_found}</b> Only Moves Found</span>
            <span><b>{s.time_trouble}</b> In Time Trouble</span>
            <span><b style={{ color: KIND_COLOR.opponent_error }}>{s.opponent_errors}</b> Opponent Errors</span>
            {s.drifts > 0 && <span><b style={{ color: KIND_COLOR.drift }}>{s.drifts}</b> Slow Slide{s.drifts === 1 ? "" : "s"}</span>}
          </div>
          {llm && llm.lesson && (
            <div className="coach-box"><b>Coach&rsquo;s Summary:</b> {llm.lesson}
              <div className="muted" style={{ fontSize: 13, marginTop: 4 }}>
                {llm.model ? `Written by ${llm.model} \u00b7 ` : ""}
                <button className="btn btn-ghost" style={{ padding: 0, fontSize: 13 }} onClick={recoach} disabled={coachBusy}>
                  {coachBusy ? "Rewriting\u2026" : "Rewrite Coach Text (Uses 1 Request)"}
                </button>
              </div>
            </div>
          )}
          {!llm && rv.llm_error && (
            <div className="coach-box muted">
              Coach Explanations Unavailable: {rv.llm_error}{" "}
              <button className="btn btn-ghost" onClick={recoach} disabled={coachBusy}>{coachBusy ? "Writing…" : "Retry Coach"}</button>
            </div>
          )}
          {!llm && !rv.llm_error && rv.moments.length > 0 && (
            <div className="coach-box muted">
              Engine Explanations Only. Add GEMINI_API_KEY to .env for Coach Explanations, Then{" "}
              <button className="btn btn-ghost" onClick={recoach} disabled={coachBusy}>{coachBusy ? "Writing…" : "Ask the Coach"}</button>
            </div>
          )}
          <div className="sub-label">Your Winning Chances &mdash; Click to Jump</div>
          <EvalGraph wp={rv.wp} moments={rv.moments} ply={line ? line.base : ply} onPick={(p) => { setLine(null); setPly(p); }} />
        </section>

        <section className="panel" style={{ marginTop: 16 }}>
          <div className="panel-head">
            <h2 className="panel-title">Key Moments</h2>
            <span className="panel-note">{rv.moments.length} Found</span>
          </div>
          {rv.moments.length === 0 && <p className="empty-note">A Clean Game &mdash; No Big Swings Found.</p>}
          {rv.moments.map((m, i) => (
            <div key={m.ply} onClick={() => pickMoment(i)}
                 className={"moment" + (sel === i ? " is-on" : "")}
                 style={{ borderLeft: `4px solid ${KIND_COLOR[m.kind] || "#888"}` }}>
              <div className="moment-head">
                <b>{m.move}</b> <span>{m.title}</span>
                <span className="muted" style={{ marginLeft: "auto" }}
                      title="Your Winning Chances Before → After This Move (From Stockfish's Evaluation; a Draw Counts as Half)">
                  {Math.round(m.wp_before)}% &rarr; {Math.round(m.wp_after)}%
                </span>
              </div>
              {sel === i && (
                <div className="moment-body">
                  {m.insight && m.insight.types && m.insight.types.length > 0 && (
                    <div className="pos-types">
                      {m.insight.types.map((t) => <span key={t} className="pill pos-type">{t}</span>)}
                    </div>
                  )}
                  <div className="facts">{m.text.map((t, k) => <p key={k}>{t}</p>)}</div>
                  {llm && llm.moments[String(m.ply)] && llm.moments[String(m.ply)].coach && (
                    <p className="coach-text"><b>Coach:</b> {llm.moments[String(m.ply)].coach}</p>
                  )}
                  <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 8 }}>
                    {m.top[0] && m.top[0].uci !== m.played_uci && (
                      <button className="btn btn-ghost" onClick={(e) => { e.stopPropagation(); setLine({ moves: m.top[0].line, idx: 1, base: m.ply, title: "Best Line" }); }}>
                        Show Best Line
                      </button>
                    )}
                    <button className="btn btn-ghost" onClick={(e) => { e.stopPropagation(); setLine({ moves: m.played_line, idx: 1, base: m.ply, title: m.kind === "drift" ? "What Was Played" : m.yours ? "Your Move's Line" : "Their Move's Line" }); }}>
                      {m.kind === "drift" ? "Show the Moves Played" : m.yours ? "Show What Happens After Your Move" : "Show Their Line"}
                    </button>
                  </div>
                  {m.top.length > 1 && (
                    <div className="muted" style={{ marginTop: 8, fontSize: 14.5 }}>
                      Top Moves: {m.top.map((t) => `${t.san} (${t.eval})`).join(" · ")}
                    </div>
                  )}
                </div>
              )}
            </div>
          ))}
        </section>
      </div>

      <section className="panel">
        <div className="panel-head">
          <h2 className="panel-title" style={{ textTransform: "none" }}>
            {line ? line.title : moment && ply === moment.ply ? `Before ${moment.move}`
              : ply === 0 ? "Start" : `After ${moveLabel(ply - 1, rv.sans[ply - 1])}`}
          </h2>
          <span className="panel-note">
            {line ? "← → to Step · Esc to Return" : `Eval ${whiteEval(rv, ply)} · ${Math.round(rv.wp[ply])}% for You`}
          </span>
        </div>
        <div style={{ display: "flex", gap: 8, alignItems: "stretch" }}>
          {(() => {
            const at = line ? line.base : ply;
            const youPct = rv.wp[at];
            const whitePct = rv.color === "white" ? youPct : 100 - youPct;
            const lab = whiteEval(rv, at).replace("+", "");
            return <EvalBar whitePct={whitePct} label={lab} flip={flip} dim={!!line} />;
          })()}
          <div style={{ flex: 1 }}><Board fen={fen} flip={flip} arrows={arrows} last={last} /></div>
        </div>
        <div style={{ display: "flex", gap: 8, justifyContent: "center", margin: "10px 0" }}>
          {line ? (
            <>
              <button className="btn btn-ghost" onClick={() => setLine((l) => ({ ...l, idx: Math.max(0, l.idx - 1) }))}>&larr;</button>
              <button className="btn btn-ghost" onClick={() => setLine((l) => ({ ...l, idx: Math.min(l.moves.length, l.idx + 1) }))}>&rarr;</button>
              <button className="btn" onClick={() => setLine(null)}>Back to Game</button>
            </>
          ) : (
            <>
              <button className="btn btn-ghost" onClick={() => setPly(0)}>&laquo;</button>
              <button className="btn btn-ghost" onClick={() => setPly((p) => Math.max(0, p - 1))}>&larr;</button>
              <button className="btn btn-ghost" onClick={() => setPly((p) => Math.min(n, p + 1))}>&rarr;</button>
              <button className="btn btn-ghost" onClick={() => setPly(n)}>&raquo;</button>
            </>
          )}
        </div>
        {line ? (
          <div className="line-moves">
            {line.moves.map((m, i) => (
              <span key={i} onClick={() => setLine((l) => ({ ...l, idx: i + 1 }))}
                    className={"mv" + (line.idx === i + 1 ? " is-on" : "")}>{m.san} </span>
            ))}
          </div>
        ) : (
          <div className="line-moves" style={{ maxHeight: 220, overflowY: "auto" }}>
            {rv.sans.map((san, i) => {
              const mm = rv.moments.find((m) => m.ply === i);
              return (
                <span key={i} onClick={() => setPly(i + 1)} className={"mv" + (ply === i + 1 ? " is-on" : "")}
                      style={mm ? { color: KIND_COLOR[mm.kind], fontWeight: 600 } : undefined}>
                  {i % 2 === 0 ? `${i / 2 + 1}.` : ""}{san}{" "}
                </span>
              );
            })}
          </div>
        )}
        <p className="empty-note" style={{ marginTop: 8 }}>
          Green Arrow = Best Move &middot; Red = Your Move &middot; Blue = Their Move. Use &larr; &rarr; Keys to Step Through.
        </p>
        <label className="checkline" style={{ marginTop: 4 }}>
          <input type="checkbox" checked={sound} onChange={(e) => toggleSound(e.target.checked)} /> Move Sounds
        </label>
        <div className="sub-label" style={{ marginTop: 12 }}>Ask the Coach About This Position</div>
        <div style={{ display: "flex", gap: 8 }}>
          <input className="input" value={question} onChange={(e) => setQuestion(e.target.value)}
                 onKeyDown={(e) => { if (e.key === "Enter") ask(); }}
                 placeholder="e.g. Why Not Nf5? What Is the Plan Here?" style={{ flex: 1 }} />
          <button className="btn" onClick={ask} disabled={answer && answer.busy}>{answer && answer.busy ? "Thinking…" : "Ask"}</button>
        </div>
        {answer && !answer.busy && (
          <div className="coach-box" style={{ marginTop: 8 }}>
            <div className="muted" style={{ fontSize: 13.5 }}>
              About the Position {answer.ply === 0 ? "at the Start" : `After ${moveLabel(answer.ply - 1, rv.sans[answer.ply - 1])}`}
              {answer.note ? ` · ${answer.note}` : ""}
            </div>
            {answer.text}
          </div>
        )}
        <button className="btn btn-ghost" style={{ marginTop: 6 }} onClick={() => start(true)}>Re-Analyse</button>
      </section>
    </div>
  );
}
