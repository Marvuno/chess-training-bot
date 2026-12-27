import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

// Fresca piece images (see static/pieces/README.txt)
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

// ---- move labels (one quality label per move; Time Trouble and Slow Slide can stack on it) ----
const LABELS = {
  brilliant:  { name: "Brilliant",  color: "#26b8a0", glyph: "!!" },
  great:      { name: "Great",      color: "#5b8fc7", glyph: "!" },
  best:       { name: "Best",       color: "#81b64c", glyph: "star" },
  book:       { name: "Book",       color: "#a88865", glyph: "book" },
  inaccuracy: { name: "Inaccuracy", color: "#e8b84a", glyph: "?!" },
  mistake:    { name: "Mistake",    color: "#e5862d", glyph: "?" },
  miss:       { name: "Miss",       color: "#ee6b55", glyph: "x" },
  blunder:    { name: "Blunder",    color: "#d23b36", glyph: "??" },
  time:       { name: "Time Trouble", color: "#8e8e96", glyph: "clock" },
  slide:      { name: "Slow Slide", color: "#9a8cc4", glyph: "slide" },
};
const SUMMARY_ORDER = ["brilliant", "great", "best", "book", "inaccuracy", "mistake", "miss", "blunder"];
const BAD = new Set(["inaccuracy", "mistake", "miss", "blunder"]);
const MOMENT_COLOR = { blunder: "#d23b36", mistake: "#e5862d", only_move: "#5b8fc7", opponent_error: "#8aa6c8", drift: "#9a8cc4" };

// A drawn badge: coloured disc with a symbol, sharp at any size.
function Badge({ k, size = 22, title }) {
  const L = LABELS[k];
  if (!L) return null;
  const g = L.glyph;
  let inner;
  if (g === "star") {
    inner = <path d="M12 5.2l2.1 4.3 4.7.7-3.4 3.3.8 4.7-4.2-2.2-4.2 2.2.8-4.7-3.4-3.3 4.7-.7z" fill="#fff" />;
  } else if (g === "x") {
    inner = <path d="M8.2 8.2l7.6 7.6M15.8 8.2l-7.6 7.6" stroke="#fff" strokeWidth="2.6" strokeLinecap="round" />;
  } else if (g === "book") {
    inner = <g fill="none" stroke="#fff" strokeWidth="1.7" strokeLinejoin="round">
      <path d="M6.5 7.5c2-.9 3.8-.9 5.5.4v9c-1.7-1.3-3.5-1.3-5.5-.4z" /><path d="M17.5 7.5c-2-.9-3.8-.9-5.5.4v9c1.7-1.3 3.5-1.3 5.5-.4z" /></g>;
  } else if (g === "clock") {
    inner = <g fill="none" stroke="#fff" strokeWidth="2" strokeLinecap="round"><circle cx="12" cy="12.5" r="5.6" /><path d="M12 9.5v3.2l2.2 1.4" /></g>;
  } else if (g === "slide") {
    inner = <path d="M6.5 8.5l4 4 2.5-2.5 4.5 4.5M17.5 11.2v3.3h-3.3" fill="none" stroke="#fff" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />;
  } else {
    // ? and ! drawn as shapes (not text), so they sit exactly in the centre on every system
    const chars = g.split("");
    const gap = chars.length === 1 ? 0 : 3.4;
    inner = <g>{chars.map((ch, k) => {
      const x = 12 + (k - (chars.length - 1) / 2) * 2 * gap;
      const sc = chars.length === 1 ? 1 : 0.82;
      return (
        <g key={k} transform={`translate(${x} 12) scale(${sc})`}>
          {ch === "?"
            ? <path d="M-2.7 -3.3 a2.9 2.9 0 1 1 4.1 2.6 c-1.1 .5 -1.4 1.1 -1.4 2.2" fill="none" stroke="#fff" strokeWidth="2.3" strokeLinecap="round" strokeLinejoin="round" />
            : <path d="M0 -5.6 V1.4" fill="none" stroke="#fff" strokeWidth="2.5" strokeLinecap="round" />}
          <circle cx="0" cy="4.9" r="1.35" fill="#fff" />
        </g>
      );
    })}</g>;
  }
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} className="badge" role="img" aria-label={title || L.name}>
      <title>{title || L.name}</title>
      <circle cx="12" cy="12" r="11" fill={L.color} stroke="rgba(0,0,0,0.35)" strokeWidth="1" />
      {inner}
    </svg>
  );
}

function badgeKeys(lab) {
  if (!lab) return [];
  return [lab.c, lab.t ? "time" : null, lab.s ? "slide" : null].filter(Boolean);
}

function Board({ fen, flip, arrows = [], last, badges }) {
  const pieces = fenBoard(fen);
  const ranks = flip ? [1, 2, 3, 4, 5, 6, 7, 8] : [8, 7, 6, 5, 4, 3, 2, 1];
  const files = flip ? FILES.split("").reverse() : FILES.split("");
  const c = (sq) => [files.indexOf(sq[0]) + 0.5, ranks.indexOf(parseInt(sq[1], 10)) + 0.5];
  return (
    <div style={{ position: "relative" }}>
      <div className="board">
        {ranks.map((r, ri) => files.map((f, fi) => {
          const sq = f + r;
          const light = (FILES.indexOf(f) + r) % 2 === 0;  // a1 is dark, h1 light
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
            return <polygon key={i} points={arrowPolygon(x1, y1, x2, y2, 0.22)} fill={a.color} />;
          })}
        </svg>
      )}
      {badges && badges.keys.length > 0 && (() => {
        const [cx, cy] = c(badges.sq);
        // top-right corner of the square; extra badges stack to the left
        return (
          <div className="board-badges" style={{ left: `${((cx + 0.5) / 8) * 100}%`, top: `${((cy - 0.5) / 8) * 100}%` }}>
            {badges.keys.slice().reverse().map((k) => <Badge key={k} k={k} size={30} />)}
          </div>
        );
      })()}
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

// Your winning chances over the game; labelled moves marked in their colour.
function EvalGraph({ wp, moments, labels, ply, onPick }) {
  const W = 640, H = 120, n = Math.max(1, wp.length - 1);
  const x = (i) => (i / n) * W;
  const y = (v) => H - (v / 100) * H;
  const pts = wp.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  const ref = useRef(null);
  const click = (e) => {
    const r = ref.current.getBoundingClientRect();
    onPick(Math.max(0, Math.min(n, Math.round(((e.clientX - r.left) / r.width) * n))));
  };
  const marks = (labels || []).map((l, i) => ({ i, c: l.c })).filter((m) => m.c && (BAD.has(m.c) || m.c === "brilliant" || m.c === "great"));
  return (
    <svg ref={ref} viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: H, cursor: "pointer", display: "block" }}
         preserveAspectRatio="none" onClick={click}>
      <rect x="0" y="0" width={W} height={H / 2} fill="rgba(236,226,204,0.04)" />
      <rect x="0" y={H / 2} width={W} height={H / 2} fill="rgba(0,0,0,0.22)" />
      <line x1="0" x2={W} y1={H / 2} y2={H / 2} stroke="rgba(255,255,255,0.25)" strokeDasharray="4 4" />
      {moments.filter((m) => m.kind === "drift").map((m) => (
        <rect key={"d" + m.ply} x={x(m.ply)} y="0" width={Math.max(2, x(m.ply_end + 1) - x(m.ply))} height={H}
              fill="rgba(154,140,196,0.16)" />
      ))}
      <polyline points={pts} fill="none" stroke="#d3bf94" strokeWidth="2" vectorEffect="non-scaling-stroke" />
      <line x1={x(ply)} x2={x(ply)} y1="0" y2={H} stroke="rgba(255,255,255,0.7)" strokeWidth="1" vectorEffect="non-scaling-stroke" />
      {marks.map((m) => (
        <circle key={m.i} cx={x(m.i + 1)} cy={y(wp[m.i + 1])} r="4.5" fill={LABELS[m.c].color}
                stroke="#111" strokeWidth="1" vectorEffect="non-scaling-stroke"><title>{LABELS[m.c].name}</title></circle>
      ))}
    </svg>
  );
}

// Title Case for labels such as position types; squares (d4) and small words stay as they are.
const SMALL = new Set(["a", "an", "and", "as", "at", "by", "for", "in", "of", "on", "or", "the", "to", "vs", "with"]);
function titleCase(text) {
  return (text || "").split(" ").map((w, i) => {
    const m = /^([^A-Za-z]*)([A-Za-z].*)$/.exec(w);
    if (!m || /^[a-h][1-8]\b/.test(m[2]) || (i > 0 && SMALL.has(m[2].toLowerCase()))) return w;
    return m[1] + m[2][0].toUpperCase() + m[2].slice(1);
  }).join(" ");
}

function moveLabel(i, san) {
  return i % 2 === 0 ? `${i / 2 + 1}.${san}` : `${Math.floor(i / 2) + 1}...${san}`;
}

function clockText(sec) {
  if (sec == null) return "";
  const m = Math.floor(sec / 60), s = sec % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

export default function ReviewBody({ initial }) {
  const id = initial.id;
  const [st, setSt] = useState(null);
  const [ply, setPly] = useState(0);
  const [line, setLine] = useState(null);           // {moves:[{san,fen,uci}], idx, base, title}
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState(null);       // {text, busy, ply}
  const [coachBusy, setCoachBusy] = useState(false);
  const [more, setMore] = useState(false);
  const [sound, setSound] = useState(soundPref());
  const toggleSound = (on) => { setSound(on); try { localStorage.setItem("reviewSound", on ? "on" : "off"); } catch (e) { /* ignore */ } };
  const prevPly = useRef(null);
  const prevLineIdx = useRef(null);
  const timer = useRef(null);
  const listRef = useRef(null);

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
  // deep link: /review/<id>#ply=34 opens at that move
  useEffect(() => {
    if (!rv) return;
    const m = /ply=(\d+)/.exec(window.location.hash || "");
    if (m) setPly(Math.min(rv.fens.length - 1, parseInt(m[1], 10)));
  }, [!!rv]);
  const labels = (rv && rv.labels) || [];
  const me = rv && rv.color === "black" ? 1 : 0;          // parity of your moves (0 = White's plies)
  const keyPlies = useMemo(() => {
    if (!rv) return [];
    const s = new Set(rv.moments.map((m) => m.ply + 1));
    labels.forEach((l, i) => { if (l.c && (BAD.has(l.c) || l.c === "brilliant" || l.c === "great")) s.add(i + 1); });
    return [...s].sort((a, b) => a - b);
  }, [rv]);
  const nextKey = () => { const k = keyPlies.find((p) => p > ply); if (k != null) { setLine(null); setPly(k); } };
  const prevKey = () => { const k = [...keyPlies].reverse().find((p) => p < ply); if (k != null) { setLine(null); setPly(k); } };

  useEffect(() => {
    const key = (e) => {
      if (!rv || (e.target && /INPUT|TEXTAREA/.test(e.target.tagName))) return;
      if (line) {
        if (e.key === "ArrowRight") setLine((l) => ({ ...l, idx: Math.min(l.moves.length, l.idx + 1) }));
        if (e.key === "ArrowLeft") setLine((l) => ({ ...l, idx: Math.max(0, l.idx - 1) }));
        if (e.key === "Escape") setLine(null);
        return;
      }
      if (e.key === "ArrowRight") setPly((p) => Math.min(n, p + 1));
      if (e.key === "ArrowLeft") setPly((p) => Math.max(0, p - 1));
      if (e.key === "ArrowDown") { e.preventDefault(); nextKey(); }
      if (e.key === "ArrowUp") { e.preventDefault(); prevKey(); }
      if (e.key === "Home") setPly(0);
      if (e.key === "End") setPly(n);
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [rv, line, n, ply, keyPlies]);

  // move sounds: stepping forward plays the move's sound; going back is silent
  useEffect(() => {
    if (!rv) return;
    if (prevPly.current != null && sound && !line && ply > prevPly.current && ply > 0) {
      const f = soundFor(rv.sans[ply - 1]); if (f) f();
    }
    prevPly.current = ply;
    setMore(false);
    // keep the current move visible inside the move list (without scrolling the page)
    const box = listRef.current, el = box && box.querySelector(".mvc.is-on");
    if (box && el) {
      const top = el.offsetTop;  // .rv-moves is positioned, so this is inside the list
      if (top < box.scrollTop || top > box.scrollTop + box.clientHeight - 30) box.scrollTop = Math.max(0, top - box.clientHeight / 2);
    }
  }, [ply, rv]);
  useEffect(() => {
    if (!line) { prevLineIdx.current = null; return; }
    if (sound && line.idx > 0 && (prevLineIdx.current == null || line.idx > prevLineIdx.current)) {
      const f = soundFor(line.moves[line.idx - 1] && line.moves[line.idx - 1].san); if (f) f();
    }
    prevLineIdx.current = line.idx;
  }, [line && line.idx, line && line.moves]);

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

  if (!st || st.status === "running" || st.status === "none") {
    return (
      <section className="panel" style={{ maxWidth: 560 }}>
        <h2 className="panel-title">Analysing Your Game&hellip;</h2>
        <div className="tree-pop-bar" style={{ height: 8, margin: "14px 0" }}>
          <span style={{ width: `${(st && st.progress) || 2}%` }} />
        </div>
        <p className="empty-note">{(st && st.text) || "Starting"} &mdash; Usually 20&ndash;60 Seconds.</p>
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

  // ---- what the board shows ----
  const flip = rv.color === "black";
  const lab = ply > 0 ? labels[ply - 1] : null;
  const moment = ply > 0 ? rv.moments.find((m) => m.ply === ply - 1) : null;
  const slideMoment = !moment && ply > 0 ? rv.moments.find((m) => m.kind === "drift" && ply - 1 >= m.ply && ply - 1 <= m.ply_end) : null;
  let fen = rv.fens[ply], last = ply > 0 ? rv.ucis[ply - 1] : null, arrows = [], badges = null;
  if (line) {
    fen = line.idx === 0 ? rv.fens[line.base] : line.moves[line.idx - 1].fen;
    last = line.idx === 0 ? null : line.moves[line.idx - 1].uci;
  } else if (ply > 0) {
    const bestUci = (moment && moment.top && moment.top[0] && moment.top[0].uci) || (lab && lab.bu);
    if (bestUci && bestUci !== rv.ucis[ply - 1] && lab && (BAD.has(lab.c) || moment))
      arrows.push({ uci: bestUci, color: "rgba(76,160,74,0.88)" });
    badges = { sq: rv.ucis[ply - 1].slice(2, 4), keys: badgeKeys(lab) };
  }
  const result = rv.score === 1 ? "Win" : rv.score === 0 ? "Loss" : rv.score != null ? "Draw" : "";

  // lines that can be played on the board for this move
  const bestLine = moment && moment.top && moment.top[0] && moment.top[0].uci !== moment.played_uci ? moment.top[0].line : null;
  const playedLine = moment ? moment.played_line : null;
  const singleBest = !bestLine && lab && lab.bf ? [{ san: lab.bs.replace(/^\d+\.+/, ""), fen: lab.bf, uci: lab.bu }] : null;
  const openLine = (moves, title) => setLine({ moves, idx: 1, base: ply - 1, title });

  // per-player counts
  const counts = [{}, {}];   // 0 = you, 1 = them
  labels.forEach((l, i) => {
    const who = (i % 2) === me ? 0 : 1;
    if (l.c) counts[who][l.c] = (counts[who][l.c] || 0) + 1;
    if (l.t) counts[who].time = (counts[who].time || 0) + 1;
    if (l.s) counts[who].slide = (counts[who].slide || 0) + 1;
  });
  const acc = rv.accuracy || {};

  // clocks shown by each player's name: time left after their latest move at this point
  const clockAt = (who) => {
    const cl = rv.clock_left || [];
    if (!cl.length) return null;
    const parity = who === 0 ? me : 1 - me;
    for (let i = Math.min(ply, cl.length) - 1; i >= 0; i--) if (i % 2 === parity) return cl[i];
    return rv.clock_initial;
  };
  const youName = "You", themName = rv.opponent || "Opponent";
  const plate = (who) => (
    <div className="rv-plate">
      <span className={"rv-dot " + ((who === 0) === (rv.color === "white") ? "w" : "b")} />
      <b>{who === 0 ? youName : themName}</b>
      <span className="muted">{who === 0 ? (rv.my_rating ? `(${rv.my_rating})` : "") : (rv.opp_rating ? `(${rv.opp_rating})` : "")}</span>
      {clockAt(who) != null && <span className={"rv-clock" + (clockAt(who) < Math.max(15, 0.1 * (rv.clock_initial || 0)) ? " low" : "")}>{clockText(clockAt(who))}</span>}
    </div>
  );

  const coachFor = moment && llm && llm.moments[String(moment.ply)] && llm.moments[String(moment.ply)].coach;
  const ins = moment && moment.insight;
  const mover = ply > 0 ? (((ply - 1) % 2) === me ? "Your" : "Their") : null;
  const wpMover = (i) => ((ply - 1) % 2 === me ? rv.wp[i] : 100 - rv.wp[i]);

  const stepBack = () => (line ? setLine((l) => ({ ...l, idx: Math.max(0, l.idx - 1) })) : setPly((p) => Math.max(0, p - 1)));
  const stepFwd = () => (line ? setLine((l) => ({ ...l, idx: Math.min(l.moves.length, l.idx + 1) })) : setPly((p) => Math.min(n, p + 1)));
  const shown = SUMMARY_ORDER.concat(["time", "slide"]).filter((k) => counts[0][k] || counts[1][k]);

  return (
    <div className="rv-grid">
      {/* ---------- left column: the game at a glance and the coach ---------- */}
      <div className="rv-left">
        <section className="panel rv-panel">
          <div className="rv-headline">
            <div>
              <div className="rv-title">{rv.opening || "Game"}</div>
              <div className="muted" style={{ fontSize: 13 }}>
                {rv.opponent ? `Vs ${rv.opponent}${rv.engine ? ` (${rv.engine})` : ""}` : ""}{result ? ` · ${result}` : ""}{rv.date ? ` · ${rv.date}` : ""}{" · "}
                <a href={rv.url} target="_blank" rel="noopener">Open on {rv.source === "chesscom" ? "Chess.com" : "Lichess"}</a>
              </div>
            </div>
            <label className="checkline rv-sound" title="Move Sounds">
              <input type="checkbox" checked={sound} onChange={(e) => toggleSound(e.target.checked)} /> Sound
            </label>
          </div>
          {rv.partial && <p className="empty-note" style={{ color: "#e8a24a", margin: "4px 0" }}>Only the Stored Moves (First 30 Half-Moves) Could Be Reviewed.</p>}
          <div className="rv-sumgrid">
            <span /><span className="rv-sh">You</span><span className="rv-sh">{rv.opponent ? rv.opponent.split(" ")[0] : "Them"}</span>
            {(acc.you != null || acc.them != null) && <>
              <span className="rv-acc">Accuracy</span>
              <span className="rv-acc rv-n">{acc.you != null ? acc.you.toFixed(1) : "—"}</span>
              <span className="rv-acc rv-n">{acc.them != null ? acc.them.toFixed(1) : "—"}</span>
            </>}
            {shown.map((k) => (
              <React.Fragment key={k}>
                <span className="rv-lab"><Badge k={k} size={16} /> {LABELS[k].name}</span>
                <span className="rv-n" style={{ color: counts[0][k] ? LABELS[k].color : undefined }}>{counts[0][k] || 0}</span>
                <span className="rv-n" style={{ color: counts[1][k] ? LABELS[k].color : undefined }}>{counts[1][k] || 0}</span>
              </React.Fragment>
            ))}
          </div>
          <EvalGraph wp={rv.wp} moments={rv.moments} labels={labels} ply={line ? line.base : ply}
                     onPick={(p) => { setLine(null); setPly(p); }} />
        </section>

        {/* coach: folded so it doesn't push the rest down */}
        <details className="panel rv-panel rv-coach" open>
          <summary>Coach{llm && llm.lesson ? "'s Summary" : ""} and Ask About This Position</summary>
          {llm && llm.lesson && (
            <div className="coach-box" style={{ marginTop: 8 }}>{llm.lesson}
              <div className="muted" style={{ fontSize: 12.5, marginTop: 4 }}>
                {llm.model ? `Written by ${llm.model} \u00b7 ` : ""}
                <button className="btn btn-ghost" style={{ padding: 0, fontSize: 12.5 }} onClick={recoach} disabled={coachBusy}>
                  {coachBusy ? "Rewriting\u2026" : "Rewrite Coach Text (Uses 1 Request)"}</button>
              </div>
            </div>
          )}
          {!llm && (
            <div className="coach-box muted" style={{ marginTop: 8 }}>
              {rv.llm_error ? `Coach Unavailable: ${rv.llm_error} ` : "Engine Explanations Only. Add GEMINI_API_KEY to .env for Coach Explanations. "}
              <button className="btn btn-ghost" onClick={recoach} disabled={coachBusy}>{coachBusy ? "Writing…" : "Ask the Coach"}</button>
            </div>
          )}
          <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
            <input className="input" value={question} onChange={(e) => setQuestion(e.target.value)}
                   onKeyDown={(e) => { if (e.key === "Enter") ask(); }}
                   placeholder="e.g. Why Not Nf5? What Is the Plan Here?" style={{ flex: 1 }} />
            <button className="btn" onClick={ask} disabled={answer && answer.busy}>{answer && answer.busy ? "Thinking…" : "Ask"}</button>
          </div>
          {answer && !answer.busy && (
            <div className="coach-box" style={{ marginTop: 8 }}>
              <div className="muted" style={{ fontSize: 13 }}>
                About the Position {answer.ply === 0 ? "at the Start" : `After ${moveLabel(answer.ply - 1, rv.sans[answer.ply - 1])}`}
                {answer.note ? ` · ${answer.note}` : ""}
              </div>
              {answer.text}
            </div>
          )}
          <button className="btn btn-ghost" style={{ marginTop: 8 }} onClick={() => start(true)}>Re-Analyse</button>
        </details>
      </div>

      {/* ---------- board column: board and the move buttons, nothing that appears or disappears ---------- */}
      <div className="rv-board-col">
        {plate(1)}
        <div className="rv-board-row">
          {(() => {
            const at = line ? line.base : ply;
            const youPct = rv.wp[at];
            const whitePct = rv.color === "white" ? youPct : 100 - youPct;
            return <EvalBar whitePct={whitePct} label={whiteEval(rv, at).replace("+", "")} flip={flip} dim={!!line} />;
          })()}
          <div className="rv-board"><Board fen={fen} flip={flip} arrows={arrows} last={last} badges={badges} /></div>
        </div>
        {plate(0)}
        <div className="rv-nav">
          <button className="btn btn-ghost" onClick={() => (line ? setLine((l) => ({ ...l, idx: 0 })) : setPly(0))} title="Start (Home)" aria-label="Start">&#9198;</button>
          <button className="btn btn-ghost rv-step" onClick={stepBack} title="Previous Move (Left Arrow)" aria-label="Previous Move">&#9664;</button>
          <button className="btn btn-ghost rv-step" onClick={stepFwd} title="Next Move (Right Arrow)" aria-label="Next Move">&#9654;</button>
          <button className="btn btn-ghost" onClick={() => (line ? setLine((l) => ({ ...l, idx: l.moves.length })) : setPly(n))} title="End (End)" aria-label="End">&#9197;</button>
          <span className="rv-nav-right">
            {line ? (
              <button className="btn" onClick={() => setLine(null)} title="Esc">Back to Game</button>
            ) : (
              <>
                <button className="btn btn-ghost" onClick={prevKey} title="Previous Key Moment (Up Arrow)" aria-label="Previous Key Moment">&#9650;</button>
                <button className="btn" onClick={nextKey} title="Next Key Moment (Down Arrow)">Next Key Moment &#9660;</button>
              </>
            )}
          </span>
        </div>
      </div>

      {/* ---------- right column: the current move and the move list (fills the screen height) ---------- */}
      <div className="rv-side">
        {/* the current move, and any line being played on the board */}
        <section className="panel rv-panel rv-move">
          {line ? (
            <div>
              <div className="rv-movehead"><b>{line.title}</b><span className="muted" style={{ marginLeft: "auto", fontSize: 12.5 }}>&larr; &rarr; to Step &middot; Esc to Return</span></div>
              <div className="rv-linemoves">
                <span className={"mv" + (line.idx === 0 ? " is-on" : "")} onClick={() => setLine((l) => ({ ...l, idx: 0 }))}>Start</span>
                {line.moves.map((m, i) => (
                  <span key={i} onClick={() => setLine((l) => ({ ...l, idx: i + 1 }))}
                        className={"mv" + (line.idx === i + 1 ? " is-on" : "")}>{m.san}</span>
                ))}
              </div>
            </div>
          ) : ply === 0 ? (
            <p className="muted" style={{ margin: 0 }}>Start Position. Press &rarr; or Next Key Moment to Begin.</p>
          ) : (
            <>
              <div className="rv-movehead">
                {lab && lab.c && <Badge k={lab.c} size={24} />}
                <b>{moveLabel(ply - 1, rv.sans[ply - 1])}</b>
                <span>{lab && lab.c ? `Is ${lab.c === "inaccuracy" ? "an" : "a"} ${LABELS[lab.c].name}${lab.c === "best" ? " Move" : ""}` : ""}</span>
                {lab && lab.t ? <Badge k="time" size={16} /> : null}
                {lab && lab.s ? <Badge k="slide" size={16} /> : null}
                <span className="muted rv-wp" title={`${mover} Winning Chances Before → After This Move`}>
                  {Math.round(wpMover(ply - 1))}% &rarr; {Math.round(wpMover(ply))}%</span>
              </div>
              {moment && moment.kind !== "drift" ? (
                <div className="rv-facts">
                  {ins && ins.types && ins.types.length > 0 && (
                    <p><span className="rv-k">Position Type</span><span>{ins.types.map(titleCase).join("; ")}</span></p>
                  )}
                  {moment.plan && <p><span className="rv-k">Engine Plan</span><span>{moment.plan}</span></p>}
                  {bestLine && (
                    <p><span className="rv-k">Better</span>
                      <span><b>{moment.top[0].san}</b>
                      {bestLine.length > 1 && <span className="muted"> &middot; Then {bestLine.slice(1, 7).map((x) => x.san).join(" ")}</span>}</span></p>
                  )}
                  {(coachFor || moment.threat) && (
                    <p className="coach-text">{coachFor ? <><b>Coach:</b> {coachFor}</> : moment.threat}</p>
                  )}
                  {more && <div className="facts">{moment.text.map((t, k) => <p key={k}>{t}</p>)}</div>}
                </div>
              ) : slideMoment || (moment && moment.kind === "drift") ? (
                <div className="rv-facts">
                  {(() => { const sm = moment || slideMoment; return (<>
                    <p style={{ display: "block" }}><b>Slow Slide</b> over {sm.move}: Your Chances Went {Math.round(sm.wp_before)}% &rarr; {Math.round(sm.wp_after)}% Without One Big Mistake.</p>
                    {sm.insight && sm.insight.types && sm.insight.types.length > 0 && <p><span className="rv-k">Position Type</span><span>{sm.insight.types.map(titleCase).join("; ")}</span></p>}
                    {sm.plan && <p><span className="rv-k">Engine Plan</span><span>{sm.plan}</span></p>}
                    {llm && llm.moments[String(sm.ply)] && llm.moments[String(sm.ply)].coach && <p className="coach-text"><b>Coach:</b> {llm.moments[String(sm.ply)].coach}</p>}
                  </>); })()}
                </div>
              ) : lab && lab.bs ? (
                <div className="rv-facts"><p><span className="rv-k">Best Was</span><span><b>{lab.bs}</b></span></p></div>
              ) : null}
              {(bestLine || singleBest || playedLine) && (
                <div className="rv-actions">
                  {bestLine && <button className="btn btn-best" onClick={() => openLine(bestLine, "Best Line")}>&#9654; Show Best Line</button>}
                  {singleBest && <button className="btn btn-best" onClick={() => openLine(singleBest, `Best Was ${lab.bs}`)}>&#9654; Show Best Move</button>}
                  {playedLine && <button className="btn btn-ghost" onClick={() => openLine(playedLine, moment.kind === "drift" ? "What Was Played" : "What Happens After the Move")}>
                    &#9654; {moment.kind === "drift" ? "Moves Played" : "Show What Happens"}</button>}
                  {moment && moment.kind !== "drift" && <a href="#" className="rv-more" onClick={(e) => { e.preventDefault(); setMore(!more); }}>{more ? "Less Detail" : "More Detail"}</a>}
                </div>
              )}
            </>
          )}
        </section>

        {/* move list: takes the remaining height and scrolls inside */}
        <section className="panel rv-panel rv-list">
          <div className="rv-moves" ref={listRef}>
            {Array.from({ length: Math.ceil(rv.sans.length / 2) }).map((_, r) => (
              <div className="rv-mrow" key={r}>
                <span className="rv-mnum">{r + 1}.</span>
                {[0, 1].map((c) => {
                  const i = r * 2 + c;
                  if (i >= rv.sans.length) return <span key={c} />;
                  const l = labels[i] || {};
                  return (
                    <span key={c} className={"mvc" + (ply === i + 1 && !line ? " is-on" : "")} onClick={() => { setLine(null); setPly(i + 1); }}>
                      {l.c && l.c !== "book" && l.c !== "best" ? <Badge k={l.c} size={15} /> : <span className="badge-sp" />}
                      <span style={l.c && BAD.has(l.c) ? { color: LABELS[l.c].color, fontWeight: 600 } : undefined}>{rv.sans[i]}</span>
                      {l.t ? <Badge k="time" size={12} /> : null}
                    </span>
                  );
                })}
              </div>
            ))}
          </div>
        </section>

      </div>
    </div>
  );
}
