/* Export a finished book: every page (art + lettering) to PNG, or all pages into one PDF.
 * Runs in the browser; nothing is uploaded. */
import { drawLetters, PAGE_H, PAGE_W } from "./lettering";
import type { Letter } from "./types";

function loadImage(url: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("Could not load a page image"));
    img.src = url;
  });
}

export async function renderPage(url: string, letters: Letter[] = []): Promise<HTMLCanvasElement> {
  try {
    await Promise.all([document.fonts.load('700 26px "Comic Neue"'), document.fonts.load("90px Bangers")]);
  } catch {
    /* fonts are optional; fall back to the system stack */
  }
  const img = await loadImage(url);
  const w = Math.max(img.naturalWidth, 600);
  const h = Math.round((w * PAGE_H) / PAGE_W);
  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext("2d")!;
  ctx.drawImage(img, 0, 0, w, h);
  ctx.save();
  ctx.scale(w / PAGE_W, h / PAGE_H);
  drawLetters(ctx, letters);
  ctx.restore();
  return canvas;
}

function toBlob(c: HTMLCanvasElement, type: string, q?: number): Promise<Blob> {
  return new Promise((resolve, reject) =>
    c.toBlob((b) => (b ? resolve(b) : reject(new Error("Export blocked: the image host does not allow downloads."))), type, q),
  );
}

export function saveBlob(blob: Blob, name: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 4000);
}

export async function pagePng(url: string, letters: Letter[], name: string) {
  saveBlob(await toBlob(await renderPage(url, letters), "image/png"), name);
}

const enc = new TextEncoder();

/** A small PDF writer: one JPEG per page, full-bleed. */
export async function buildPdf(pages: { url: string; letters: Letter[] }[], title: string): Promise<Blob> {
  const PW = 612;
  const PH = Math.round((PW * PAGE_H) / PAGE_W);
  const chunks: Uint8Array[] = [];
  const offsets: number[] = [];
  let length = 0;
  const push = (b: Uint8Array) => {
    chunks.push(b);
    length += b.length;
  };
  const text = (s: string) => push(enc.encode(s));
  const obj = (id: number) => {
    offsets[id] = length;
    text(`${id} 0 obj\n`);
  };

  text("%PDF-1.4\n%\xE2\xE3\xCF\xD3\n");
  const n = pages.length;
  // ids: 1 catalog, 2 pages, 3 info, then per page: page, contents, image
  const pageId = (i: number) => 4 + i * 3;
  obj(1);
  text("<< /Type /Catalog /Pages 2 0 R >>\nendobj\n");
  obj(2);
  text(`<< /Type /Pages /Count ${n} /Kids [${pages.map((_, i) => `${pageId(i)} 0 R`).join(" ")}] >>\nendobj\n`);
  obj(3);
  text(`<< /Title (${title.replace(/[()\\]/g, "").slice(0, 80)}) /Producer (Percfect Comics) >>\nendobj\n`);

  for (let i = 0; i < n; i++) {
    const canvas = await renderPage(pages[i].url, pages[i].letters);
    const jpeg = new Uint8Array(await (await toBlob(canvas, "image/jpeg", 0.92)).arrayBuffer());
    const pid = pageId(i);
    obj(pid);
    text(`<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${PW} ${PH}] /Resources << /XObject << /Im0 ${pid + 2} 0 R >> >> /Contents ${pid + 1} 0 R >>\nendobj\n`);
    const content = `q ${PW} 0 0 ${PH} 0 0 cm /Im0 Do Q`;
    obj(pid + 1);
    text(`<< /Length ${content.length} >>\nstream\n${content}\nendstream\nendobj\n`);
    obj(pid + 2);
    text(`<< /Type /XObject /Subtype /Image /Width ${canvas.width} /Height ${canvas.height} /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ${jpeg.length} >>\nstream\n`);
    push(jpeg);
    text("\nendstream\nendobj\n");
  }

  const total = 4 + n * 3;
  const xref = length;
  text(`xref\n0 ${total}\n0000000000 65535 f \n`);
  for (let id = 1; id < total; id++) text(`${String(offsets[id]).padStart(10, "0")} 00000 n \n`);
  text(`trailer\n<< /Size ${total} /Root 1 0 R /Info 3 0 R >>\nstartxref\n${xref}\n%%EOF\n`);
  return new Blob(chunks as BlobPart[], { type: "application/pdf" });
}
