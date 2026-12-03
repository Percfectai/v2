import { useRef } from "react";
import { defaultLetter, PAGE_H, PAGE_W, shapeOf } from "@/lib/comics/lettering";
import type { Letter, LetterKind } from "@/lib/comics/types";

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));

/** Lettering drawn over a page. Read-only in the reader; draggable in the editor. */
export function LetterLayer({
  letters,
  selectedId,
  editable,
  onSelect,
  onChange,
}: {
  letters: Letter[];
  selectedId?: string | null;
  editable?: boolean;
  onSelect?: (id: string | null) => void;
  onChange?: (l: Letter) => void;
}) {
  const ref = useRef<SVGSVGElement>(null);
  if (!letters.length && !editable) return null;

  function toPage(e: { clientX: number; clientY: number }) {
    const m = ref.current?.getScreenCTM();
    if (!m) return { x: 0, y: 0 };
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(m.inverse());
    return { x: p.x, y: p.y };
  }

  function drag(e: React.PointerEvent, l: Letter, mode: "move" | "size" | "tail") {
    if (!editable) return;
    e.stopPropagation();
    e.preventDefault();
    onSelect?.(l.id);
    const start = toPage(e);
    const base = { ...l };
    const move = (ev: PointerEvent) => {
      const p = toPage(ev);
      const dx = p.x - start.x;
      const dy = p.y - start.y;
      if (mode === "move") {
        onChange?.({
          ...base,
          x: clamp(base.x + dx, -base.w * 0.4, PAGE_W - base.w * 0.6),
          y: clamp(base.y + dy, -base.h * 0.4, PAGE_H - base.h * 0.6),
          tx: base.tx != null ? base.tx + dx : undefined,
          ty: base.ty != null ? base.ty + dy : undefined,
        });
      } else if (mode === "size") {
        onChange?.({ ...base, w: clamp(base.w + dx, 70, PAGE_W), h: clamp(base.h + dy, 44, PAGE_H) });
      } else {
        onChange?.({ ...base, tx: clamp((base.tx ?? base.x + base.w / 2) + dx, 0, PAGE_W), ty: clamp((base.ty ?? base.y + base.h + 40) + dy, 0, PAGE_H) });
      }
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  }

  return (
    <svg
      ref={ref}
      className="letterlayer"
      viewBox={`0 0 ${PAGE_W} ${PAGE_H}`}
      preserveAspectRatio="none"
      style={{ pointerEvents: editable ? "auto" : "none" }}
      onPointerDown={() => editable && onSelect?.(null)}
    >
      {letters.map((l) => {
        const s = shapeOf(l);
        const sel = editable && l.id === selectedId;
        return (
          <g key={l.id} style={{ cursor: editable ? "move" : "default" }} onPointerDown={(e) => drag(e, l, "move")}>
            {s.tail && <polygon points={s.tail.map((p) => p.join(",")).join(" ")} fill={s.fill} stroke={s.stroke} strokeWidth={s.strokeW} strokeLinejoin="round" />}
            {s.ellipse && <ellipse cx={s.ellipse.cx} cy={s.ellipse.cy} rx={s.ellipse.rx} ry={s.ellipse.ry} fill={s.fill} stroke={s.stroke} strokeWidth={s.strokeW} />}
            {s.rect && <rect x={s.rect.x} y={s.rect.y} width={s.rect.w} height={s.rect.h} fill={s.fill} stroke={s.stroke} strokeWidth={s.strokeW} />}
            {s.cover && <polygon points={s.cover.map((p) => p.join(",")).join(" ")} fill={s.fill} />}
            {(s.dots || []).map((d, i) => (
              <circle key={i} cx={d.cx} cy={d.cy} r={d.r} fill={s.fill} stroke={s.stroke} strokeWidth={s.strokeW} />
            ))}
            {s.lines.map((line, i) => (
              <text
                key={i}
                x={s.textX}
                y={s.textY + i * s.lineH}
                textAnchor="middle"
                dominantBaseline="central"
                fontFamily={s.font}
                fontSize={s.fontSize}
                fontWeight={s.kind === "sfx" ? 400 : 700}
                fill={s.kind === "sfx" ? s.fill : "#111111"}
                stroke={s.kind === "sfx" ? s.stroke : undefined}
                strokeWidth={s.kind === "sfx" ? s.strokeW : undefined}
                paintOrder="stroke"
                strokeLinejoin="round"
              >
                {line}
              </text>
            ))}
            {sel && (
              <>
                <rect x={l.x} y={l.y} width={l.w} height={l.h} fill="none" stroke="#39c0e6" strokeWidth={2} strokeDasharray="6 5" pointerEvents="none" />
                <circle cx={l.x + l.w} cy={l.y + l.h} r={10} fill="#39c0e6" stroke="#fff" strokeWidth={2} style={{ cursor: "nwse-resize" }} onPointerDown={(e) => drag(e, l, "size")} />
                {l.tx != null && l.ty != null && (
                  <circle cx={l.tx} cy={l.ty} r={10} fill="#ff4d8d" stroke="#fff" strokeWidth={2} style={{ cursor: "crosshair" }} onPointerDown={(e) => drag(e, l, "tail")} />
                )}
              </>
            )}
          </g>
        );
      })}
    </svg>
  );
}

const KINDS: { kind: LetterKind; label: string }[] = [
  { kind: "speech", label: "💬 Speech" },
  { kind: "thought", label: "💭 Thought" },
  { kind: "caption", label: "▭ Caption" },
  { kind: "sfx", label: "💥 Sound effect" },
];

/** Toolbar + text box for the selected piece of lettering. */
export function LetteringTools({
  letters,
  selectedId,
  busy,
  onSelect,
  onLetters,
  onWrite,
  onDone,
}: {
  letters: Letter[];
  selectedId: string | null;
  busy: boolean;
  onSelect: (id: string | null) => void;
  onLetters: (next: Letter[]) => void;
  onWrite: () => void;
  onDone: () => void;
}) {
  const sel = letters.find((l) => l.id === selectedId) || null;
  const patch = (fields: Partial<Letter>) => sel && onLetters(letters.map((l) => (l.id === sel.id ? { ...l, ...fields } : l)));
  return (
    <div className="lettertools">
      <div className="label">Lettering</div>
      <div className="chips">
        {KINDS.map((k) => (
          <button
            key={k.kind}
            className="chip"
            type="button"
            onClick={() => {
              const next = defaultLetter(k.kind, letters.length);
              onLetters([...letters, next]);
              onSelect(next.id);
            }}
          >
            {k.label}
          </button>
        ))}
      </div>
      <button className="btn-sm primary" type="button" disabled={busy} onClick={onWrite}>
        {busy ? "Writing…" : "✨ Write the dialogue for me"}
      </button>
      {sel ? (
        <div className="letteredit">
          <textarea className="inp" rows={3} value={sel.text} onChange={(e) => patch({ text: e.target.value })} placeholder="What do they say?" />
          <label className="help">
            Size {Math.round(sel.size)}
            <input type="range" min={12} max={sel.kind === "sfx" ? 160 : 60} value={sel.size} onChange={(e) => patch({ size: Number(e.target.value) })} />
          </label>
          <div className="rowbtns">
            {(sel.kind === "speech" || sel.kind === "thought") && (
              <button
                className="btn-sm"
                type="button"
                onClick={() => (sel.tx != null ? patch({ tx: undefined, ty: undefined }) : patch({ tx: sel.x + sel.w / 2, ty: sel.y + sel.h + 70 }))}
              >
                {sel.tx != null ? "Remove tail" : "Add tail"}
              </button>
            )}
            <button className="btn-sm" type="button" onClick={() => { onLetters(letters.filter((l) => l.id !== sel.id)); onSelect(null); }}>
              Delete
            </button>
          </div>
          <p className="help">Drag it on the page. Blue dot resizes. Pink dot aims the tail.</p>
        </div>
      ) : (
        <p className="help">{letters.length ? "Tap a balloon on the page to edit it." : "Add a balloon, or let the AI write the dialogue."}</p>
      )}
      <div className="rowbtns">
        {letters.length > 0 && (
          <button className="btn-sm" type="button" onClick={() => { if (window.confirm("Remove all lettering from this page?")) { onLetters([]); onSelect(null); } }}>
            Clear page
          </button>
        )}
        <button className="btn-sm primary" type="button" onClick={onDone}>Done</button>
      </div>
    </div>
  );
}
