/* Lettering: speech / thought / caption / sound-effect objects drawn over a page.
 * Coordinates are in a fixed 600×800 page space (the 3:4 page), so the on-screen SVG
 * and the exported canvas are the same picture at any size. */
import type { Letter, LetterKind } from "./types";

export const PAGE_W = 600;
export const PAGE_H = 800;
export const DIALOGUE_FONT = '"Comic Neue", "Comic Sans MS", "Chalkboard SE", sans-serif';
export const SFX_FONT = 'Bangers, Impact, "Arial Black", sans-serif';

let measureCtx: CanvasRenderingContext2D | null = null;
function ctx2d(): CanvasRenderingContext2D {
  if (!measureCtx) measureCtx = document.createElement("canvas").getContext("2d")!;
  return measureCtx;
}

export function uid() {
  return Math.random().toString(36).slice(2, 10);
}

export function defaultLetter(kind: LetterKind, slot = 0): Letter {
  const col = slot % 2;
  const y = 40 + (slot % 5) * 135;
  if (kind === "caption") return { id: uid(), kind, text: "Meanwhile…", x: 24, y: 14 + (slot % 3) * 76, w: 420, h: 62, size: 26 };
  if (kind === "sfx") return { id: uid(), kind, text: "BOOM!", x: 170, y: 330, w: 260, h: 110, size: 90 };
  return {
    id: uid(),
    kind,
    text: kind === "thought" ? "Hmm…" : "Say something!",
    x: col ? 320 : 40,
    y,
    w: 240,
    h: 110,
    size: 26,
    tx: (col ? 320 : 40) + 70,
    ty: y + 190,
  };
}

export type Shape = {
  kind: LetterKind;
  ellipse?: { cx: number; cy: number; rx: number; ry: number };
  rect?: { x: number; y: number; w: number; h: number };
  tail?: [number, number][]; // polygon points (speech)
  cover?: [number, number][]; // white polygon hiding the bubble outline under the tail
  dots?: { cx: number; cy: number; r: number }[]; // thought trail
  lines: string[];
  fontSize: number;
  lineH: number;
  font: string;
  textX: number;
  textY: number; // y of the first line's middle
  fill: string;
  stroke: string;
  strokeW: number;
  upper: boolean;
};

function wrap(ctx: CanvasRenderingContext2D, text: string, maxW: number): string[] {
  const out: string[] = [];
  for (const para of text.split("\n")) {
    let line = "";
    for (const word of para.split(/\s+/).filter(Boolean)) {
      const test = line ? `${line} ${word}` : word;
      if (ctx.measureText(test).width <= maxW || !line) line = test;
      else {
        out.push(line);
        line = word;
      }
    }
    out.push(line);
  }
  return out.length ? out : [""];
}

function fit(l: Letter, innerW: number, innerH: number, family: string, weight: string, upper: boolean) {
  const ctx = ctx2d();
  const text = upper ? l.text.toUpperCase() : l.text;
  let size = Math.max(10, l.size);
  for (;;) {
    ctx.font = `${weight} ${size}px ${family}`;
    const lines = wrap(ctx, text, innerW);
    const lineH = size * 1.18;
    const widest = Math.max(...lines.map((ln) => ctx.measureText(ln).width));
    if ((lines.length * lineH <= innerH && widest <= innerW + 1) || size <= 10) return { lines, size, lineH };
    size -= 1;
  }
}

export function shapeOf(l: Letter): Shape {
  const cx = l.x + l.w / 2;
  const cy = l.y + l.h / 2;
  if (l.kind === "sfx") {
    const f = fit(l, l.w * 0.96, l.h * 0.96, SFX_FONT, "400", true);
    return {
      kind: l.kind, lines: f.lines, fontSize: f.size, lineH: f.lineH, font: SFX_FONT,
      textX: cx, textY: cy - ((f.lines.length - 1) * f.lineH) / 2,
      fill: "#ffffff", stroke: "#111111", strokeW: Math.max(3, f.size / 7), upper: true,
    };
  }
  if (l.kind === "caption") {
    const f = fit(l, l.w - 20, l.h - 12, DIALOGUE_FONT, "700", false);
    return {
      kind: l.kind, rect: { x: l.x, y: l.y, w: l.w, h: l.h }, lines: f.lines, fontSize: f.size, lineH: f.lineH, font: DIALOGUE_FONT,
      textX: cx, textY: cy - ((f.lines.length - 1) * f.lineH) / 2,
      fill: "#f6f2e6", stroke: "#111111", strokeW: 3, upper: false,
    };
  }
  const rx = l.w / 2;
  const ry = l.h / 2;
  const f = fit(l, rx * 1.5, ry * 1.4, DIALOGUE_FONT, "700", false);
  const shape: Shape = {
    kind: l.kind, ellipse: { cx, cy, rx, ry }, lines: f.lines, fontSize: f.size, lineH: f.lineH, font: DIALOGUE_FONT,
    textX: cx, textY: cy - ((f.lines.length - 1) * f.lineH) / 2,
    fill: "#ffffff", stroke: "#111111", strokeW: 3, upper: false,
  };
  if (l.tx != null && l.ty != null) {
    const t = Math.atan2((l.ty - cy) / ry, (l.tx - cx) / rx);
    if (l.kind === "speech") {
      const a = t - 0.24;
      const b = t + 0.24;
      const p1: [number, number] = [cx + rx * Math.cos(a), cy + ry * Math.sin(a)];
      const p2: [number, number] = [cx + rx * Math.cos(b), cy + ry * Math.sin(b)];
      shape.tail = [p1, [l.tx, l.ty], p2];
      const pull = (p: [number, number]): [number, number] => [p[0] + (cx - p[0]) * 0.07, p[1] + (cy - p[1]) * 0.07];
      const tip: [number, number] = [l.tx + (cx - l.tx) * 0.015, l.ty + (cy - l.ty) * 0.015];
      shape.cover = [pull(p1), tip, pull(p2)];
    } else {
      const sx = cx + rx * Math.cos(t);
      const sy = cy + ry * Math.sin(t);
      shape.dots = [0.3, 0.62, 0.9].map((k, i) => ({ cx: sx + (l.tx! - sx) * k, cy: sy + (l.ty! - sy) * k, r: 11 - i * 3 }));
    }
  }
  return shape;
}

/** Paint letters onto a canvas that is already scaled to the 600×800 page space. */
export function drawLetters(ctx: CanvasRenderingContext2D, letters: Letter[]) {
  ctx.lineJoin = "round";
  ctx.lineCap = "round";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  for (const l of letters) {
    const s = shapeOf(l);
    ctx.lineWidth = s.strokeW;
    ctx.strokeStyle = s.stroke;
    ctx.fillStyle = s.fill;
    if (s.tail) {
      ctx.beginPath();
      s.tail.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
    }
    if (s.ellipse) {
      ctx.beginPath();
      ctx.ellipse(s.ellipse.cx, s.ellipse.cy, s.ellipse.rx, s.ellipse.ry, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    }
    if (s.rect) {
      ctx.beginPath();
      ctx.rect(s.rect.x, s.rect.y, s.rect.w, s.rect.h);
      ctx.fill();
      ctx.stroke();
    }
    if (s.cover) {
      ctx.fillStyle = s.fill;
      ctx.beginPath();
      s.cover.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
      ctx.closePath();
      ctx.fill();
    }
    for (const d of s.dots || []) {
      ctx.fillStyle = s.fill;
      ctx.beginPath();
      ctx.arc(d.cx, d.cy, d.r, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    }
    ctx.font = `${s.kind === "sfx" ? "400" : "700"} ${s.fontSize}px ${s.font}`;
    s.lines.forEach((line, i) => {
      const y = s.textY + i * s.lineH;
      if (s.kind === "sfx") {
        ctx.lineWidth = s.strokeW;
        ctx.strokeStyle = s.stroke;
        ctx.strokeText(line, s.textX, y);
        ctx.fillStyle = s.fill;
        ctx.fillText(line, s.textX, y);
      } else {
        ctx.fillStyle = "#111111";
        ctx.fillText(line, s.textX, y);
      }
    });
  }
}

type Rect = { x: number; y: number; w: number; h: number };
const hits = (a: Rect, b: Rect) => a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y;

/** The space a piece of lettering needs, including its tail. */
function footprint(l: Letter): Rect {
  if (l.tx == null || l.ty == null) return { x: l.x, y: l.y, w: l.w, h: l.h };
  const x0 = Math.min(l.x, l.tx - 24);
  const y0 = Math.min(l.y, l.ty - 24);
  const x1 = Math.max(l.x + l.w, l.tx + 24);
  const y1 = Math.max(l.y + l.h, l.ty + 24);
  return { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
}

/** Starting positions for AI-written lines: captions on top, balloons staggered down the page
 *  in reading order, sound effects in free space. Nothing overlaps; the user can still drag. */
export function layoutBatch(items: { kind: LetterKind; text: string }[]): Letter[] {
  const out: Letter[] = [];
  const placed: Rect[] = [];
  let balloons = 0;
  let lastBalloonY = 60;
  const tryPlace = (l: Letter, spots: [number, number][]): Letter => {
    for (const [x, y] of spots) {
      const dx = x - l.x;
      const dy = y - l.y;
      const cand: Letter = { ...l, x, y, tx: l.tx != null ? l.tx + dx : undefined, ty: l.ty != null ? l.ty + dy : undefined };
      const fp = footprint(cand);
      if (fp.x < 0 || fp.y < 0 || fp.x + fp.w > PAGE_W || fp.y + fp.h > PAGE_H) continue;
      if (placed.some((r) => hits(r, fp))) continue;
      placed.push(fp);
      return cand;
    }
    const fallback = { ...l };
    placed.push(footprint(fallback));
    return fallback;
  };
  for (const it of items.slice(0, 6)) {
    let l = { ...defaultLetter(it.kind, 0), text: it.text };
    if (it.kind === "caption") {
      l = tryPlace(l, [[24, 14], [24, 90], [150, 726], [24, 726]]);
    } else if (it.kind === "sfx") {
      const spots: [number, number][] = [];
      for (let y = 690; y >= 110; y -= 30) for (const x of [320, 30, 175]) spots.push([x, y]);
      l = tryPlace(l, spots);
    } else {
      const pref = balloons % 2 === 0 ? [30, 330, 180] : [330, 30, 180];
      const spots: [number, number][] = [];
      for (let y = Math.max(96, lastBalloonY + 70); y <= 690; y += 25) for (const x of pref) spots.push([x, y]);
      // if nothing fits below the last balloon, scan the whole page
      for (let y = 96; y <= 690; y += 25) for (const x of pref) spots.push([x, y]);
      l = tryPlace(l, spots);
      lastBalloonY = l.y;
      balloons++;
    }
    out.push(l);
  }
  return out;
}
