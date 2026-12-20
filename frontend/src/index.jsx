import React from "react";
import { createRoot } from "react-dom/client";
import SetupBody from "./SetupBody";
import DrillBody from "./DrillBody";
import ReviewBody from "./ReviewBody";
import PuzzleBody from "./PuzzleBody";

function readState() {
  const tag = document.getElementById("initial-state");
  try {
    return tag ? JSON.parse(tag.textContent) : {};
  } catch (e) {
    console.warn("Could not read initial state", e);
    return {};
  }
}

const setupEl = document.getElementById("react-root");
if (setupEl) {
  const initial = { challenge: 0, username: "", color: "random", ...readState() };
  createRoot(setupEl).render(<SetupBody initial={initial} />);
}
const drillEl = document.getElementById("drill-root");
if (drillEl) {
  createRoot(drillEl).render(<DrillBody initial={readState()} />);
}
const reviewEl = document.getElementById("review-root");
if (reviewEl) {
  let st = {};
  try { st = JSON.parse(document.getElementById("review-state").textContent); } catch (e) { st = {}; }
  createRoot(reviewEl).render(<ReviewBody initial={st} />);
}
const puzzleEl = document.getElementById("puzzle-root");
if (puzzleEl) {
  let st = {};
  try { st = JSON.parse(document.getElementById("puzzle-state").textContent); } catch (e) { st = {}; }
  createRoot(puzzleEl).render(<PuzzleBody initial={st} />);
}
