// chess_trainer/web/static/ui/src/SetupBody.jsx
// The whole interactive setup body: openings tree (lazy-loaded from /api/openings),
// search, selected lines, board preview of the hovered/last-selected line,
// bot strength slider and opponent fields. Rendered into #react-root inside the
// Flask form, so every input name matches what chess_trainer/web/ui.py reads.
import React, { useState, useEffect, useMemo, useCallback } from "react";
const BOT = (typeof window !== "undefined" && window.BOT_NAME) || "Castle";

const START = [
  "r","n","b","q","k","b","n","r",
  "p","p","p","p","p","p","p","p",
  "","","","","","","","",
  "","","","","","","","",
  "","","","","","","","",
  "","","","","","","","",
  "P","P","P","P","P","P","P","P",
  "R","N","B","Q","K","B","N","R",
];
const GLYPH = { p: "\u265F", n: "\u265E", b: "\u265D", r: "\u265C", q: "\u265B", k: "\u265A" };
const pieceSrc = (p) => `/static/pieces/${p === p.toUpperCase() ? "w" : "b"}${p.toUpperCase()}.svg`;
const sqIndex = (sq) => (8 - parseInt(sq[1], 10)) * 8 + (sq.charCodeAt(0) - 97);
const samePath = (a, b) => a.length === b.length && a.every((m, i) => m === b[i]);

// Replay a list of UCI moves. Enough for opening-book lines: no castling,
// no en passant, promotions fall back to the moved piece.
function play(path) {
  const board = START.slice();
  const sans = [];
  let last = null;
  for (const uci of path) {
    if (!uci || uci.length < 4) continue;
    const from = sqIndex(uci.slice(0, 2));
    const to = sqIndex(uci.slice(2, 4));
    const piece = board[from];
    if (!piece) continue;
    const capture = board[to] !== "";
    const letter = piece.toLowerCase() === "p" ? "" : piece.toUpperCase();
    sans.push(
      letter === ""
        ? (capture ? uci[0] + "x" + uci.slice(2, 4) : uci.slice(2, 4))
        : letter + (capture ? "x" : "") + uci.slice(2, 4)
    );
    board[to] = piece;
    board[from] = "";
    last = [from, to];
  }
  return { board, sans, last };
}

function numbered(sans) {
  return sans
    .map((san, i) => (i % 2 === 0 ? `${i / 2 + 1}. ${san}` : san))
    .join(" ");
}


function compactGames(n) {
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (n >= 1e4) return `${Math.round(n / 1e3)}k`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(1)}k`;
  return String(n);
}

function TreeNode({ info, path, depth, ctx }) {
  const [kids, setKids] = useState(null);
  const [manualOpen, setManualOpen] = useState(undefined);

  const autoOpen = ctx.expandedPaths.some((ep) => samePath(ep, path));
  useEffect(() => {
    if (autoOpen && manualOpen === false) setManualOpen(undefined);
  }, [autoOpen]);

  const isOpen = manualOpen !== undefined ? manualOpen : autoOpen;

  useEffect(() => {
    if (!isOpen || kids !== null) return;
    const query = path.map((p) => `path[]=${encodeURIComponent(p)}`).join("&");
    fetch(`/api/openings?${query}`)
      .then((r) => r.json())
      .then((d) => setKids(d.children || []))
      .catch(() => setKids([]));
  }, [isOpen, kids, path]);

  const name = info.opening_name;
  const isChecked = ctx.selected.some((o) => samePath(o.path, path));
  const isHovered = samePath(ctx.hover, path);
  const san = useMemo(() => {
    const { sans } = play(path);
    return sans[sans.length - 1] || path[path.length - 1];
  }, [path]);

  const rowClass = [
    "tree-row",
    isChecked ? "is-checked" : "",
    isHovered ? "is-hovered" : "",
  ].filter(Boolean).join(" ");

  return (
    <div>
      <div
        className={rowClass}
        style={{ paddingLeft: depth * 18 + 5.6 }}
        onMouseEnter={() => ctx.onHover(path)}
      >
        <span className="tree-caret" onClick={() => setManualOpen(!isOpen)}>
          {isOpen ? "\u25BC" : "\u25B6"}
        </span>
        <label className="tree-label">
          <input
            type="checkbox"
            checked={isChecked}
            onChange={() => ctx.onToggle({ path, name })}
          />
          <span className="tree-move">{ctx.showUci ? path[path.length - 1] : san}</span>
          {name && <span className="tree-name">{name}</span>}
          {info.share != null && (
            <span className="tree-pop" title={`Played in ${info.share}% of master games from the previous position (${info.games.toLocaleString()} games)`}>
              <span className="tree-pop-bar"><span style={{ width: `${Math.min(100, info.share)}%` }} /></span>
              <span className="tree-pop-pct">{info.share >= 10 ? Math.round(info.share) : info.share}%</span>
              <span className="tree-pop-games">{compactGames(info.games)}</span>
            </span>
          )}
        </label>
      </div>

      {isOpen && kids !== null && kids.length === 0 && (
        <div className="tree-empty" style={{ paddingLeft: (depth + 1) * 18 + 5.6 }}>
          No Continuations in the Book
        </div>
      )}
      {isOpen && kids && kids.map((child) => (
        <TreeNode
          key={child.uci}
          info={child}
          path={[...path, child.uci]}
          depth={depth + 1}
          ctx={ctx}
        />
      ))}
    </div>
  );
}

const fmtPct = (x) => { const p = Math.round(x * 100) / 100; return fmtPct0(p); };
const fmtPct0 = (p) => (p >= 10 ? Math.round(p) : p >= 1 ? p.toFixed(1) : p >= 0.1 ? p.toFixed(2) : p > 0 ? "<0.1" : "0") + "%";

// One pickable line: checkbox, name, moves, popularity bar (relative to its siblings).
function LineRow({ item, label, rel, indent = 0, caret, ctx, showMoves = true }) {
  const sel = ctx.selected.some((o) => samePath(o.path, item.path));
  return (
    <div className={["tree-row", sel ? "is-checked" : "", samePath(ctx.hover, item.path) ? "is-hovered" : ""].filter(Boolean).join(" ")}
         style={{ paddingLeft: 8 + indent * 20 }} onMouseEnter={() => ctx.onHover(item.path, item.name)}>
      {caret || <span className="tree-caret" style={{ visibility: "hidden" }}>{"▸"}</span>}
      <label className="tree-label">
        <input type="checkbox" checked={sel} onChange={() => ctx.onToggle({ path: item.path, name: item.name })} />
        <span className="tree-move" title={item.name || ""}
              style={{ whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis", flex: "0 1 auto", minWidth: 0 }}>
          {label || item.name || "Custom Line"}</span>
        {item.weak > 0 && (
          <span className="weak-badge" title={`${item.weak} Weak Spot${item.weak === 1 ? "" : "s"} Not Yet Mastered in This Line`}>
            {item.weak} Weak
          </span>
        )}
        {showMoves && item.moves && <span className="tree-name" style={{ flex: "1 1 0", minWidth: 40 }}>{item.moves}</span>}
        {item.pct != null && (
          <span className="tree-pop" title={`Reached in ${fmtPct(item.pct)} of master games by its main move order`}>
            <span className="tree-pop-bar"><span style={{ width: `${Math.max(3, Math.min(100, 100 * (rel ?? 1)))}%` }} /></span>
            <span className="tree-pop-pct">{fmtPct(item.pct)}</span>
          </span>
        )}
      </label>
    </div>
  );
}

// The 100 most popular specific lines, flat, most popular first.
function TopLines({ top, ctx, filter }) {
  const list = (top && top[filter]) || [];
  const max = Math.max(...list.map((l) => l.pct), 0.0001);
  return (
    <div className="tree" style={{ maxHeight: 520 }}>
      {list.map((l, i) => (
        <LineRow key={l.path.join("-")} item={l} label={`${i + 1}. ${l.name}`} rel={l.pct / max} ctx={ctx} />
      ))}
      {!top && <div className="tree-empty">Loading Openings&hellip;</div>}
      {top && list.length === 0 && <div className="tree-empty">No Lines in the Book Yet.</div>}
    </div>
  );
}

// Saved lines and recently drilled lines, one click to tick.
function MyRepertoire({ pinned, ctx, onRemove }) {
  if (!pinned.length) return null;
  return (
    <div style={{ marginBottom: 12 }}>
      <div className="sub-label" style={{ marginBottom: 4 }}>My Repertoire</div>
      <div className="tree" style={{ maxHeight: 220 }}>
        {pinned.map((o) => (
          <div key={o.path.join("-")} style={{ display: "flex", alignItems: "center" }}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <LineRow item={{ ...o, moves: o.moves || numbered(play(o.path).sans) }}
                       label={o.name || "Custom Line"} ctx={ctx} />
            </div>
            <button type="button" className="chip-x" title="Remove From My Repertoire"
                    aria-label="Remove From My Repertoire" onClick={() => onRemove(o)}>&times;</button>
          </div>
        ))}
      </div>
    </div>
  );
}

export default function SetupBody({ initial }) {
  const [roots, setRoots] = useState([]);
  const saved = (initial.repertoire && initial.repertoire.lines) || [];
  const recent = (initial.repertoire && initial.repertoire.recent) || [];
  const [selected, setSelected] = useState(saved.map((l) => ({ path: l.path, name: l.name || null })));
  const [filter, setFilter] = useState("all");
  const [expandedPaths, setExpandedPaths] = useState([]);
  const [hover, setHover] = useState([]);
  const [search, setSearch] = useState("");
  const [listMode, setListMode] = useState("simple");
  const [top, setTop] = useState(null);
  useEffect(() => {
    fetch("/api/openings/top").then((r) => r.json()).then(setTop).catch(() => setTop({ all: [], white: [], black: [] }));
  }, []);
  const [results, setResults] = useState([]);
  const [username, setUsername] = useState(initial.username ?? "");
  const [color, setColor] = useState(initial.color ?? "random");
  const [drill, setDrill] = useState(!!initial.drill);
  const [sideline, setSideline] = useState(!!initial.sideline);
  const [mainLineOnly, setMainLineOnly] = useState(!!initial.mainLineOnly);
  const [coach, setCoach] = useState(initial.coach !== false);
  const maiaOk = !!initial.maiaAvailable;
  const [opponent, setOpponent] = useState(maiaOk && initial.opponent === "maia" ? "maia" : "stockfish");
  const showUci = false;

  useEffect(() => {
    fetch("/api/openings")
      .then((r) => r.json())
      .then((d) => {
        const children = d.children || [];
        setRoots(children);
        // Expand the first move (King's Pawn) by default so the tree opens
        // with something to look at. Collapsing it still sticks.
        if (children.length) {
          setExpandedPaths((prev) => (prev.length ? prev : [[children[0].uci]]));
        }
      })
      .catch(() => setRoots([]));
  }, []);

  useEffect(() => {
    if (!search) { setResults([]); return; }
    const t = setTimeout(() => {
      fetch(`/api/openings/search?q=${encodeURIComponent(search)}`)
        .then((r) => r.json())
        .then((d) => setResults(d.matches || []))
        .catch(() => setResults([]));
    }, 250);
    return () => clearTimeout(t);
  }, [search]);

  const onToggle = useCallback(({ path, name }) => {
    setSelected((prev) => {
      const existing = prev.find((o) => samePath(o.path, path));
      return existing
        ? prev.filter((o) => o !== existing)
        : [...prev, { path, name: name || null }];
    });
    setHover(path);
  }, []);

  const [hoverLabel, setHoverLabel] = useState(null);
  const onHover = useCallback((path, name) => { setHover(path); setHoverLabel(name || null); }, []);
  const ctx = { selected, expandedPaths, hover, onToggle, onHover, showUci };
  const [removed, setRemoved] = useState([]);
  const removeFromRepertoire = (o) => {
    setRemoved((r) => [...r, o.path]);
    setSelected((sel) => sel.filter((x) => !samePath(x.path, o.path)));
    fetch("/api/repertoire/remove", { method: "POST", headers: { "Content-Type": "application/json" },
                                      body: JSON.stringify({ path: o.path }) }).catch(() => {});
  };
  const pinned = useMemo(() => {
    const out = [];
    const add = (l, isRecent) => {
      if (l && l.path && l.path.length && !out.some((o) => samePath(o.path, l.path))
          && !removed.some((p) => samePath(p, l.path))) out.push({ ...l, recent: isRecent });
    };
    saved.forEach((l) => add(l, false));
    selected.forEach((l) => add(l, false));
    recent.forEach((l) => add(l, true));
    return out;
  }, [selected, removed]);

  const view = useMemo(() => play(hover), [hover]);
  const hoverName = useMemo(() => {
    const inSelected = selected.find((o) => samePath(o.path, hover));
    if (inSelected) return inSelected.name;
    const inResults = results.find((r) => samePath(r.path, hover));
    if (inResults) return inResults.name;
    const inPinned = pinned.find((r) => samePath(r.path, hover));
    return inPinned ? inPinned.name : hoverLabel;
  }, [hover, selected, results, pinned, hoverLabel]);

  return (
    <div className="columns">
      <div className="col">

        <section className="panel">
          <div className="panel-head">
            <h2 className="panel-title">Repertoire</h2>
            <span className="panel-note">
              {selected.length === 0
                ? "No Lines Picked"
                : `${selected.length} ${selected.length === 1 ? "Line" : "Lines"} Picked`}
            </span>
          </div>

          <MyRepertoire pinned={pinned} ctx={ctx} onRemove={removeFromRepertoire} />

          <input
            className="input"
            placeholder="Search by Name or Moves: Najdorf English, Goring, Caro Kann Advance, e4 c5 Nf3 d6"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />

          {search && (
            <div className="tree" style={{ marginTop: 8, maxHeight: 320 }}>
              {results.map((r) => (
                <LineRow key={r.path.join("-")} item={r} label={r.name || "Custom Line (No Name)"}
                         rel={r.pct / Math.max(...results.map((x) => x.pct), 0.0001)} ctx={ctx} />
              ))}
              {results.length === 0 && <div className="tree-empty">No Openings in the Book Match That.</div>}
            </div>
          )}

          <div style={{ display: "flex", gap: 12, flexWrap: "wrap", margin: "14px 0 8px" }}>
            <div className="sides" style={{ flex: "1 1 100%", whiteSpace: "nowrap" }}>
              {[["simple", "Top 100 Lines"], ["tree", "Full Move Tree"]].map(([v, l]) => (
                <label key={v} className={listMode === v ? "side-opt is-on" : "side-opt"}>
                  <input type="radio" checked={listMode === v} onChange={() => setListMode(v)} />{l}
                </label>
              ))}
            </div>
            {listMode === "simple" && (
              <div className="sides" style={{ flex: "1 1 100%", whiteSpace: "nowrap", gridTemplateColumns: "repeat(3, 1fr)" }}>
                {[["all", "All"], ["white", "White's Choice"], ["black", "Black's Choice"]].map(([v, l]) => (
                  <label key={v} className={filter === v ? "side-opt is-on" : "side-opt"}>
                    <input type="radio" checked={filter === v} onChange={() => setFilter(v)} />{l}
                  </label>
                ))}
              </div>
            )}
          </div>
          {listMode === "simple" ? (
            <>
              <p className="empty-note" style={{ margin: "0 0 6px" }}>
                The 100 Most-Played Specific Lines (Variations and Sub-Variations), Most Popular First. Use the Search
                Box for Anything Else. &ldquo;White&rsquo;s Choice&rdquo; = Lines Decided by White&rsquo;s Move (e.g.
                G&ouml;ring Gambit, Alapin); &ldquo;Black&rsquo;s Choice&rdquo; = Lines Decided by Black&rsquo;s Move
                (e.g. Najdorf, Caro-Kann Advance Short).
              </p>
              <TopLines top={top} ctx={ctx} filter={filter} />
            </>
          ) : (
            <div className="tree">
              {roots.map((c) => (
                <TreeNode key={c.uci} info={c} path={[c.uci]} depth={0} ctx={ctx} />
              ))}
            </div>
          )}
        </section>

        <section className="panel">
          <h2 className="panel-title" style={{ marginBottom: 11.2 }}>Selected Lines</h2>
          {selected.length > 0 ? (
            <div className="chips">
              {selected.map((o) => (
                <span
                  key={o.path.join("-")}
                  className="chip"
                  onMouseEnter={() => setHover(o.path)}
                >
                  <span className="chip-name">{o.name || "Custom Line"}</span>
                  <span className="chip-moves">{numbered(play(o.path).sans)}</span>
                  <span className="chip-x" onClick={() => onToggle(o)}>&times;</span>
                </span>
              ))}
            </div>
          ) : (
            <p className="empty-note">
              Nothing Picked Yet. {BOT} Will Pick a Popular Opening at Random Each Game and
              Announce It in Chat &mdash; Tick Lines Above to Choose Your Own (One Is Picked Per Game).
            </p>
          )}

          {/* Hidden inputs so Flask sees the picks: named lines go by ECO name,
              unnamed ("custom") lines go by their move path. */}
          {selected.map((o, i) => (
            <React.Fragment key={i}>
              <input type="hidden" name="line" value={JSON.stringify({ name: o.name || null, path: o.path })} />
              {o.name ? (
                <>
                  <input type="hidden" name="white" value={o.name} />
                  <input type="hidden" name="black" value={o.name} />
                </>
              ) : (
                <>
                  <input type="hidden" name="white_path" value={o.path.join(",")} />
                  <input type="hidden" name="black_path" value={o.path.join(",")} />
                </>
              )}
            </React.Fragment>
          ))}
        </section>

        <section className="panel">
          <h2 className="panel-title" style={{ marginBottom: 11.2 }}>Training Mode</h2>
          <label className="checkline">
            <input type="checkbox" name="coach" value="1" checked={coach}
                   onChange={(e) => setCoach(e.target.checked)} />
            In-Game Coach &mdash; Posts Your Mistakes, Blunders and Opening Slips in the Game Chat
            (Untick for a Quiet Game; Your Stats Are Still Recorded)
          </label>
          <label className="checkline">
            <input type="checkbox" name="drill" value="1" checked={drill}
                   onChange={(e) => setDrill(e.target.checked)} />
            Drill Mode &mdash; Opening Only: {BOT} Ends the Game at Move 12 With a Summary
            (Doesn&rsquo;t Change {BOT}&rsquo;s Rating)
          </label>
          <label className="checkline">
            <input type="checkbox" name="main_line_only" value="1" checked={mainLineOnly}
                   onChange={(e) => setMainLineOnly(e.target.checked)} />
            Main Line Only &mdash; {BOT} Always Plays the Most-Played Master Move, So You Get the Same
            Line Every Game (Best for First Learning; Turns Off Sidelines and Weak-Spot Steering)
          </label>
          <label className="checkline">
            <input type="checkbox" name="sideline" value="1" checked={sideline}
                   onChange={(e) => setSideline(e.target.checked)} />
            Sideline Mode &mdash; Now and Then {BOT} Plays an Offbeat Move Inside Your Opening: Club-Level Moves
            From 1800&ndash;2500 Lichess Games or Rare Master Moves (At Most Once a Game)
          </label>
          <p className="empty-note" style={{ marginTop: 8 }}>
            Weak Spots Are Always On: Positions You Got Wrong Come Back Until You Get Them
            Right 3 Times in a Row. See the Report Card.
          </p>
        </section>

        <section className="panel">
          <h2 className="panel-title" style={{ marginBottom: 11.2 }}>Opponent</h2>
          <div className="opponent-grid">
            <div>
              <div className="field">
                <label htmlFor="username">Your Lichess Username</label>
                <input
                  className="input"
                  id="username"
                  type="text"
                  name="username"
                  placeholder="E.g. DrNykterstein"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                />
              </div>
            </div>
            <div>
              <div className="sub-label">You Play As</div>
              <div className="sides">
                {[
                  ["random", "Random"],
                  ["white", "White"],
                  ["black", "Black"],
                ].map(([value, label]) => (
                  <label
                    key={value}
                    className={color === value ? "side-opt is-on" : "side-opt"}
                  >
                    <input
                      type="radio"
                      name="color"
                      value={value}
                      checked={color === value}
                      onChange={() => setColor(value)}
                    />
                    {label}
                  </label>
                ))}
              </div>
            </div>
            <div>
              <div className="sub-label">{BOT} Plays With</div>
              <div className="sides" style={{ gridTemplateColumns: "repeat(2, 1fr)" }}>
                {[["stockfish", "Stockfish"], ["maia", "Maia"]].map(([value, label]) => {
                  const off = value === "maia" && !maiaOk;
                  return (
                    <label key={value} className={(opponent === value ? "side-opt is-on" : "side-opt") + (off ? " is-disabled" : "")}
                           title={off ? "Maia-3 Is Not Installed - Optional, See README" : undefined}>
                      <input type="radio" name="opponent" value={value} checked={opponent === value}
                             disabled={off} onChange={() => setOpponent(value)} />
                      {label}
                    </label>
                  );
                })}
              </div>
              <div className="field-hint" style={{ marginTop: 6 }}>
                {maiaOk ? "After the Opening: Stockfish Plays Engine Moves; Maia Plays Moves Real Players Choose."
                        : "Maia Is an Optional Install (See README)."}
              </div>
            </div>
          </div>
        </section>

      </div>

      <div className="col col-side">

        <section className="panel">
          <div className="panel-head">
            <h2 className="panel-title">Line Preview</h2>
            <span className="panel-note">
              {hover.length % 2 === 0 ? "White to Move" : "Black to Move"}
            </span>
          </div>

          <div className="board">
            {view.board.map((piece, i) => {
              const light = ((i >> 3) + (i % 8)) % 2 === 0;
              const hit = view.last && (i === view.last[0] || i === view.last[1]);
              const cls = ["square", light ? "light" : "dark", hit ? "hit" : ""]
                .filter(Boolean).join(" ");
              return (
                <div key={i} className={cls}>
                  {piece && <img className="piece-img" src={pieceSrc(piece)} alt={piece} draggable="false" />}
                </div>
              );
            })}
          </div>

          <div className="line-name">
            {hoverName || (hover.length
              ? `Position After ${hover.length} Moves`
              : "Starting Position")}
          </div>
          <div className="line-moves">
            {numbered(view.sans) || "Hover a Line to See It on the Board."}
          </div>
        </section>


      </div>
    </div>
  );
}
