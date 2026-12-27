import React, { useEffect, useMemo, useState } from "react";
const BOT = (typeof window !== "undefined" && window.BOT_NAME) || "Castle";

// Fresca piece images (see static/pieces/README.txt)
const pieceSrc = (p) => `/static/pieces/${p === p.toUpperCase() ? "w" : "b"}${p.toUpperCase()}.svg`;
const FILES = "abcdefgh";

function fenBoard(fen) {
  // returns { "e4": "P", ... }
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

function arrowPolygon(x1, y1, x2, y2, w) {
  const dx = x2 - x1, dy = y2 - y1, L = Math.hypot(dx, dy) || 1;
  const ux = dx / L, uy = dy / L, px = -uy, py = ux;
  const head = Math.min(0.42, L * 0.45), hw = Math.max(w * 2.3, 0.28);
  const sx = x1 + ux * 0.18, sy = y1 + uy * 0.18;          // start a bit off the centre
  const bx = x2 - ux * head, by = y2 - uy * head;
  const p = (x, y) => `${x.toFixed(3)},${y.toFixed(3)}`;
  return [p(sx + px * w / 2, sy + py * w / 2), p(bx + px * w / 2, by + py * w / 2), p(bx + px * hw / 2, by + py * hw / 2),
          p(x2, y2), p(bx - px * hw / 2, by - py * hw / 2), p(bx - px * w / 2, by - py * w / 2),
          p(sx - px * w / 2, sy - py * w / 2)].join(" ");
}

function numbered(sans) {
  const parts = [];
  sans.forEach((s, i) => {
    if (i % 2 === 0) parts.push(`${i / 2 + 1}. ${s}`);
    else parts[parts.length - 1] += ` ${s}`;
  });
  return parts.join("  ");
}

async function post(url, body) {
  const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  return r.json();
}

export default function DrillBody({ initial }) {
  const ticked = initial.ticked || [];
  const [target, setTarget] = useState(ticked[0] || "");
  const [side, setSide] = useState(initial.side || "white");
  const [plies, setPlies] = useState(20);
  const [st, setSt] = useState(null);           // server state
  const [sel, setSel] = useState(null);         // selected square
  const [hintSq, setHintSq] = useState([]);
  const [busy, setBusy] = useState(false);
  const [stats, setStats] = useState({ reps: 0, positions: 0, firstTry: 0, streak: 0, best: 0 });
  const [missedHere, setMissedHere] = useState(false);
  const [error, setError] = useState(null);
  const [memorize, setMemorize] = useState(false);
  const [sideline, setSideline] = useState(false);
  const offbeat = sideline ? 1 : 0;
  const [source, setSource] = useState("master");
  const [weakFocus, setWeakFocus] = useState(false);   // Opening Practice's weak-spot step
  const [planDone, setPlanDone] = useState(() => {
    try { const v = JSON.parse(localStorage.getItem("practiceDone") || "{}"); return v.day === new Date().toDateString() ? v.done : []; }
    catch (e) { return []; }
  });
  const markDone = (k) => {
    const next = planDone.includes(k) ? planDone : planDone.concat([k]);
    setPlanDone(next);
    try { localStorage.setItem("practiceDone", JSON.stringify({ day: new Date().toDateString(), done: next })); } catch (e) { /* ignore */ }
  };
  const [top3, setTop3] = useState(true);
  const [sound, setSound] = useState(true);

  const playSounds = (list, extra) => {
    if (!sound) return;
    (list || []).forEach((s, i) => (s.capture ? SFX.capture : s.check ? SFX.check : SFX.move)(i * 0.32));
    if (extra) SFX[extra]((list || []).length * 0.32 + 0.05);
  };

  const pieces = useMemo(() => fenBoard(st ? st.fen : "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w"), [st]);
  const myTurn = st && !st.done && (st.fen.split(" ")[1] === (side === "white" ? "w" : "b"));

  const [prep, setPrep] = useState(null);
  const [prepTick, setPrepTick] = useState(0);
  const [prepNote, setPrepNote] = useState("");
  useEffect(() => {
    if (!target) { setPrep(null); return undefined; }
    const t = setTimeout(() => {
      fetch(`/api/drill/prep?target=${encodeURIComponent(target)}&side=${side}`)
        .then((r) => r.json()).then(setPrep)
        .catch((e) => setPrep({ rows: [], message: `Couldn't Load the Prep List (${e}). Restart LAUNCH.bat and Try Again.` }));
    }, 500);
    return () => clearTimeout(t);
  }, [target, side, prepTick]);
  const addMoveData = async () => {
    await fetch("/import", { method: "POST" });
    setPrepNote("Fetching Move Data in the Background (Progress in the Console Window). Press Refresh in a Few Minutes.");
  };

  // start a step of Today's Opening Practice with its own line, colour and focus
  const startStep = async (step, k) => {
    const wf = step.kind === "weak";
    setTarget(step.line); setSide(step.side); setWeakFocus(wf); setMemorize(false);
    setBusy(true); setError(null); setSel(null); setHintSq([]); setMissedHere(false);
    audio();
    const res = await post("/api/drill/start", { target: step.line, side: step.side, plies, memorize: false, offbeat, source, weak: wf, at_end: false });
    setBusy(false);
    if (res.error) { setError(res.error); setSt(null); return; }
    playSounds(res.sounds);
    setSt({ ...res, drillTarget: step.line });
    markDone(k);
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  const begin = async (override) => {
    const tgt = typeof override === "string" ? override : target;
    setBusy(true); setError(null); setSel(null); setHintSq([]); setMissedHere(false);
    audio();  // unlock audio on this click
    const fromPrep = typeof override === "string";
    const res = await post("/api/drill/start", { target: tgt, side, plies, memorize, offbeat, source, weak: weakFocus, at_end: fromPrep });
    setBusy(false);
    if (res.error) { setError(res.error); setSt(null); return; }
    playSounds(res.sounds);
    setSt({ ...res, drillTarget: tgt });
  };

  const send = async (uci) => {
    setBusy(true);
    const res = await post("/api/drill/move", { target: st && st.drillTarget ? st.drillTarget : target, side, plies: (st && st.plies) || plies, moves: st.moves, move: uci, retry: missedHere, memorize, offbeat, top3, source, weak: weakFocus });
    setBusy(false); setSel(null); setHintSq([]);
    if (res.error) { setError(res.error); return; }
    if (res.kind === "illegal") { if (sound) SFX.error(); setSt({ ...st, message: res.message, kind: "illegal" }); return; }
    if (res.kind === "wrong") {
      if (sound) SFX.error();
      if (memorize) { setSt({ ...res }); return; }   // not scored
      if (!missedHere) {
        setStats((s) => ({ ...s, positions: s.positions + 1, streak: 0 }));
      }
      setMissedHere(true);
      setSt({ ...res, drillTarget: st.drillTarget });
      return;
    }
    // correct (or line complete after a correct move)
    playSounds(res.sounds, res.done ? "done" : null);
    if (memorize) { setMissedHere(false); setSt({ ...res, drillTarget: st.drillTarget }); return; }   // not scored
    setStats((s) => {
      const first = !missedHere;
      const streak = first ? s.streak + 1 : 0;
      return {
        reps: s.reps + (res.done ? 1 : 0),
        positions: s.positions + (first ? 1 : 0),
        firstTry: s.firstTry + (first ? 1 : 0),
        streak, best: Math.max(s.best, streak),
      };
    });
    setMissedHere(false);
    setSt({ ...res, drillTarget: st.drillTarget });
  };

  const clickSquare = (sq) => {
    if (!myTurn || busy) return;
    const piece = pieces[sq];
    const mine = piece && ((piece === piece.toUpperCase()) === (side === "white"));
    if (sel && sq !== sel) {
      if (mine) { setSel(sq); return; }   // switch to another of your pieces
      send(sel + sq);
      return;
    }
    if (mine) setSel(sq === sel ? null : sq);
  };

  const askHint = async (reveal) => {
    if (!myTurn) return;
    const res = await post("/api/drill/hint", { target: st.drillTarget || target, side, moves: st.moves, reveal });
    if (reveal && !missedHere) { setStats((s) => ({ ...s, positions: s.positions + 1, streak: 0 })); setMissedHere(true); }
    setHintSq([res.from, res.to].filter(Boolean));
    setSt({ ...st, message: res.message, kind: "hint" });
  };

  const ranks = side === "white" ? [8, 7, 6, 5, 4, 3, 2, 1] : [1, 2, 3, 4, 5, 6, 7, 8];
  const files = side === "white" ? FILES.split("") : FILES.split("").reverse();
  const pct = stats.positions ? Math.round((100 * stats.firstTry) / stats.positions) : null;
  const msgColor = st && (st.kind === "wrong" || st.kind === "illegal") ? "#f1a3a9"
    : st && (st.kind === "correct" || st.kind === "done") ? "#9fe3b8" : "var(--color-neutral-300)";

  return (
    <div className="columns">
      <div className="col">
        {initial.plan && (
          <section className="panel plan-panel">
            <div style={{ display: "flex", alignItems: "baseline", gap: 10, flexWrap: "wrap" }}>
              <h2 className="panel-title" style={{ margin: 0 }}>Today&rsquo;s Opening Practice</h2>
              <span className="muted" style={{ fontSize: 13.5 }}>About {initial.plan.minutes} Minutes</span>
            </div>
            {initial.plan.steps.length === 0 ? (
              <p className="empty-note">Nothing Due Today. Pick Any Line Below, or Import More Games for a Fresh Plan.</p>
            ) : (
              <ol className="plan-steps">
                {initial.plan.steps.map((stp, k) => {
                  const done = planDone.includes(stp.kind);
                  return (
                    <li key={k} className={done ? "is-done" : ""}>
                      <div className="plan-main">
                        <div className="plan-title">{stp.title} <span className="muted">&middot; {stp.minutes} Min</span></div>
                        <div className="plan-detail">{stp.detail}</div>
                      </div>
                      {stp.href
                        ? <a className="btn btn-ghost" href={stp.href} onClick={() => markDone(stp.kind)}>{done ? "Done \u2713" : "Open"}</a>
                        : <button className="btn" type="button" disabled={busy} onClick={() => startStep(stp, stp.kind)}>{done ? "Again" : "Start"}</button>}
                    </li>
                  );
                })}
              </ol>
            )}
            {initial.plan.extras.length > 0 && (
              <div className="plan-extras">
                <span className="muted">If You Have More Time:</span>
                {initial.plan.extras.map((x, k) => <a key={k} href={x.href}>{x.title}</a>)}
              </div>
            )}
            <div className="plan-week muted">
              This Week: {initial.plan.fixed_week} Weak Spot{initial.plan.fixed_week === 1 ? "" : "s"} Fixed &middot; {initial.plan.due} Still Due &middot; {initial.plan.mastered} Fixed in Total
              {weakFocus && <span> &middot; <b style={{ color: "var(--brass-light)" }}>Weak-Spot Focus On</b> <a href="#" onClick={(e) => { e.preventDefault(); setWeakFocus(false); }}>Turn Off</a></span>}
            </div>
          </section>
        )}
        <section className="panel">
          <h2 className="panel-title" style={{ marginBottom: 11.2 }}>Choose a Line</h2>
          <div className="field">
            <label htmlFor="drill-target">Opening (Name or Moves)</label>
            <input className="input" id="drill-target" list="drill-openings" value={target}
                   placeholder="E.g. Ruy Lopez, or e4 e5 Nf3 Nc6 Bb5"
                   onChange={(e) => setTarget(e.target.value)} />
            <datalist id="drill-openings">
              {(initial.openings || []).map((o) => (
                <option key={o.name} value={o.name} label={o.weak ? `\u26A0 Weak: ${o.note}` : undefined} />
              ))}
              {ticked.filter((n) => !(initial.openings || []).some((o) => o.name === n)).map((n) => <option key={"t" + n} value={n} />)}
            </datalist>
          </div>
          {(initial.openings || []).some((o) => o.weak) && (
            <div style={{ marginTop: 10 }}>
              <div className="sub-label">Your Weak Openings</div>
              <div className="chips">
                {(initial.openings || []).filter((o) => o.weak).slice(0, 6).map((o) => (
                  <span key={o.name} className="chip" title={o.note} style={{ cursor: "pointer", borderColor: "#e0666f" }}
                        onClick={() => setTarget(o.name)}>
                    <span className="chip-name">{o.name}</span>
                    <span className="chip-path" style={{ color: "#f1a3a9" }}>{o.note}</span>
                  </span>
                ))}
              </div>
            </div>
          )}
          {ticked.length > 0 && (
            <div className="chips" style={{ marginTop: 8 }}>
              {ticked.map((n) => (
                <span key={n} className="chip" style={{ cursor: "pointer" }} onClick={() => setTarget(n)}>
                  <span className="chip-name">{n}</span>
                </span>
              ))}
            </div>
          )}
          <div style={{ display: "flex", gap: 24, marginTop: 14, flexWrap: "wrap" }}>
            <div>
              <div className="sub-label">You Play As</div>
              <div className="sides">
                {[["white", "White"], ["black", "Black"]].map(([v, l]) => (
                  <label key={v} className={side === v ? "side-opt is-on" : "side-opt"}>
                    <input type="radio" checked={side === v} onChange={() => setSide(v)} />{l}
                  </label>
                ))}
              </div>
            </div>
            <div>
              <div className="sub-label">Opponent Plays</div>
              <div className="sides" style={{ gridTemplateColumns: "repeat(2, minmax(120px, 1fr))" }}>
                {[["master", "Master Moves"], ["club", "Club Moves (1800\u20132500)"]].map(([v, l]) => (
                  <label key={v} className={source === v ? "side-opt is-on" : "side-opt"}>
                    <input type="radio" checked={source === v} onChange={() => setSource(v)} />{l}
                  </label>
                ))}
              </div>
            </div>
            <div>
              <div className="sub-label">Drill Until</div>
              <div className="sides">
                {[12, 16, 20, 24].map((p) => (
                  <label key={p} className={plies === p ? "side-opt is-on" : "side-opt"}>
                    <input type="radio" checked={plies === p} onChange={() => setPlies(p)} />Move {p / 2}
                  </label>
                ))}
              </div>
            </div>
          </div>
          <label className="checkline" style={{ marginTop: 14 }}>
            <input type="checkbox" checked={memorize} onChange={(e) => setMemorize(e.target.checked)} />
            Memorization Mode &mdash; Arrows Show the Top 3 Master Moves (Thicker = More Popular; Green = Your
            Main Line). Not Scored and No Weak Spots Recorded.
          </label>
          <label className="checkline">
            <input type="checkbox" checked={top3} onChange={(e) => setTop3(e.target.checked)} />
            Accept Top 3 Moves &mdash; Any of the 3 Most-Played Master Moves (5%+) Counts as Correct
          </label>
          <label className="checkline">
            <input type="checkbox" checked={sideline} onChange={(e) => setSideline(e.target.checked)} />
            Sideline Mode &mdash; Once Per Rep, After the Opening Is Reached, the Opponent May Play an Unusual
            Move (Common at Club Level or Rare Among Masters). Find the Best Reply.
          </label>
          <label className="checkline">
            <input type="checkbox" checked={sound} onChange={(e) => setSound(e.target.checked)} />
            Move Sounds
          </label>
          <div style={{ display: "flex", gap: 10, marginTop: 16 }}>
            <button className="btn btn-primary" type="button" onClick={() => begin()} disabled={busy || !target}>
              {st ? "Restart" : "Start Drill"}
            </button>
            <button className="btn btn-ghost" type="button" onClick={() => askHint(false)} disabled={!myTurn}>Hint</button>
            <button className="btn btn-ghost" type="button" onClick={() => askHint(true)} disabled={!myTurn}>Show Move</button>
          </div>
          {error && <p className="message" style={{ marginTop: 12 }}>{error}</p>}
        </section>

        <section className="panel">
          <div className="panel-head">
            <h2 className="panel-title">Prep Priorities</h2>
            <span className="panel-note">
              {prep && prep.games ? `${prep.games} Imported Games as ${side === "white" ? "White" : "Black"} \u00b7 ${prep.score_pct}% vs ${prep.expected_pct}% Expected` : ""}
            </span>
          </div>
          {!target && <p className="empty-note">Pick an Opening to See the Replies You Face Most in Your Lichess Games.</p>}
          {prep && prep.message && <p className="empty-note">{prep.message}</p>}
          {prep && prep.need_moves && (
            <div style={{ display: "flex", gap: 10, margin: "6px 0 10px" }}>
              <button className="btn btn-primary" type="button" onClick={addMoveData}>Add Move Data</button>
              <button className="btn btn-ghost" type="button" onClick={() => setPrepTick((x) => x + 1)}>Refresh</button>
            </div>
          )}
          {prepNote && <p className="empty-note">{prepNote}</p>}
          {prep && prep.rows && prep.rows.length > 0 && (
            <table className="prep">
              <thead><tr><th>Opponent Reply</th><th className="num">Games</th><th className="num">Your Score</th><th className="num">vs Expected</th><th></th></tr></thead>
              <tbody>
                {prep.rows.map((r) => (
                  <tr key={r.drill}>
                    <td><b>{r.reply}</b><div className="prep-line">{r.line}</div></td>
                    <td className="num">{r.count}</td>
                    <td className="num">{r.score_pct}%</td>
                    <td className="num" style={{ color: r.lost > 0 ? "#f1a3a9" : "#9fe3b8" }}>{r.lost > 0 ? `\u2212${r.lost}` : `+${-r.lost}`}</td>
                    <td><button className="btn btn-ghost" type="button" style={{ padding: "3px 10px" }}
                                onClick={() => begin(r.drill)} disabled={busy}>Drill This</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <p className="empty-note" style={{ marginTop: 8 }}>
            Ranked by Points Lost vs What Your Ratings Predict. "Drill This" Starts a Drill From That Exact Position.
          </p>
        </section>

        <section className="panel">
          <h2 className="panel-title" style={{ marginBottom: 11.2 }}>This Session</h2>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: 12 }}>
            {memorize && <p className="empty-note" style={{ gridColumn: "1 / -1", margin: 0 }}>Memorization Mode Is On &mdash; Moves Are Not Scored.</p>}
            {[["Reps Completed", stats.reps], ["First-Try Correct", pct === null ? "—" : `${pct}%`],
              ["Current Streak", stats.streak], ["Best Streak", stats.best]].map(([k, v]) => (
              <div key={k}><div className="sub-label">{k}</div><div style={{ fontSize: 24, fontWeight: 500 }}>{v}</div></div>
            ))}
          </div>
          <p className="empty-note" style={{ marginTop: 12 }}>
            Your Moves Are Checked Against the Main Line (the Most-Played Master Move After the Opening Is Reached).
            The Opponent Plays Common Master Replies, or With Club Moves, Replies Weighted by How Often 1800&ndash;2500
            Lichess Players Choose Them (Including Their Odd Choices). Out of the Book, Stockfish Judges Your Reply
            (Within 0.3 of the Best Counts). Mistakes Become Weak Spots and Come Back in Drills and Games vs {BOT}.
          </p>
        </section>
      </div>

      <div className="col col-side">
        <section className="panel">
          <div className="panel-head">
            <h2 className="panel-title">{st ? st.label : "Opening Practice"}</h2>
            <span className="panel-note">
              {st ? (st.done ? (st.final_eval ? <span className="eval-badge">Final: {st.final_eval}</span> : "Line Complete")
                             : myTurn ? "Your Move" : "") : ""}
            </span>
          </div>
          <div style={{ position: "relative" }}>
          <div className="board">
            {ranks.map((r, ri) => files.map((f, fi) => {
              const sq = f + r;
              const light = (FILES.indexOf(f) + r) % 2 === 0;  // a1 is dark, h1 light
              const piece = pieces[sq];
              const isLast = st && st.last && (st.last[0] === sq || st.last[1] === sq);
              const isSel = sel === sq;
              const isHint = hintSq.includes(sq);
              const cls = ["square", "sq-rel", light ? "light" : "dark", isLast || isSel || isHint ? "hit" : ""].filter(Boolean).join(" ");
              const targets = sel && st && st.legal ? (st.legal[sel] || []) : [];
              const isTarget = targets.includes(sq);
              return (
                <div key={sq} className={cls} onClick={() => clickSquare(sq)}
                     style={{ cursor: myTurn ? "pointer" : "default", outline: isSel ? "2px solid var(--color-accent)" : isHint ? "2px dashed var(--color-accent-300)" : "none", outlineOffset: -2 }}>
                  {piece && <img className="piece-img" src={pieceSrc(piece)} alt={piece} draggable="false" />}
                  {isTarget && <span className={piece ? "move-ring" : "move-dot"} />}
                  {fi === 0 && <span className={"coord coord-rank " + (light ? "on-light" : "on-dark")}>{r}</span>}
                  {ri === 7 && <span className={"coord coord-file " + (light ? "on-light" : "on-dark")}>{f}</span>}
                </div>
              );
            }))}
          </div>
          {memorize && myTurn && st && st.arrows && st.arrows.length > 0 && (
            <svg viewBox="0 0 8 8" className="arrow-layer">
              {[...st.arrows].reverse().map((a, i) => {
                const c = (sq) => [files.indexOf(sq[0]) + 0.5, ranks.indexOf(parseInt(sq[1], 10)) + 0.5];
                const [x1, y1] = c(a.from), [x2, y2] = c(a.to);
                const w = 0.05 + 0.22 * Math.min(1, a.weight != null ? a.weight : 0.5);   // most popular / best = thickest
                return <polygon key={i} points={arrowPolygon(x1, y1, x2, y2, w)}
                                fill={a.main ? "rgba(21, 120, 27, 0.82)" : "rgba(0, 48, 136, 0.55)"} />;
              })}
            </svg>
          )}
          </div>
          {memorize && myTurn && st && st.arrows && st.arrows.length > 0 && (
            <div className="arrow-legend">
              {st.arrows.map((a) => (
                <span key={a.from + a.to} className={a.main ? "leg main" : "leg"}>
                  {a.san} {a.share != null ? `${a.share}%` : a.eval || ""}{a.main ? (a.share != null ? " (Main Line)" : " (Best)") : ""}
                </span>
              ))}
            </div>
          )}
          <div className="line-name" style={{ color: msgColor, minHeight: 40 }}>
            {st ? st.message : "Pick an Opening and a Side, Then Press Start Drill. Click a Piece, Then Its Destination."}
          </div>
          <div className="line-moves">{st ? numbered(st.sans) : ""}</div>
        </section>
      </div>
    </div>
  );
}
