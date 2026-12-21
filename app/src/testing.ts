/** Helpers for tests. */
import { onTestFinished, vi } from "vitest";
import plateUrl from "./view/fixtures/plate.glb?url";

declare module "vitest/browser" {
  interface BrowserCommands {
    setTheme: (theme: "light" | "dark") => Promise<void>;
  }
}

/**
 * Draws every word of the page, for this test only, in a font wider than the Mac's: Verdana (Mac and Windows) or
 * DejaVu Sans (Linux, as on GitHub). Both are wider than Segoe UI Variable, so a screen that fits in it fits on
 * Windows too.
 */
export function inWideFont(): void {
  const style = document.createElement("style");
  style.textContent = '*, ::before, ::after { font-family: Verdana, "DejaVu Sans", sans-serif !important; }';
  document.head.append(style);
  onTestFinished(() => style.remove());
}

/** What src-tauri/src/engine.rs answers: the length of the report, the report, the model file. */
export function answer(report: string, glb: ArrayBuffer): ArrayBuffer {
  const text = new TextEncoder().encode(report);
  const bytes = new Uint8Array(4 + text.length + glb.byteLength);
  new DataView(bytes.buffer).setUint32(0, text.length, true);
  bytes.set(text, 4);
  bytes.set(new Uint8Array(glb), 4 + text.length);
  return bytes.buffer;
}

export async function plateGlb(): Promise<ArrayBuffer> {
  return (await fetch(plateUrl)).arrayBuffer();
}

/** The same model file with changes to the JSON that describes it, and with more numbers at its end. */
export function changed(
  glb: ArrayBuffer,
  change: (gltf: any) => void,
  { more = new Uint8Array() } = {},
): ArrayBuffer {
  const length = new DataView(glb).getUint32(12, true);
  const gltf = JSON.parse(new TextDecoder().decode(new Uint8Array(glb, 20, length)));
  change(gltf);
  let text = JSON.stringify(gltf);
  text = text.padEnd(Math.ceil(text.length / 4) * 4);
  const rest = new Uint8Array(glb, 20 + length);
  const result = new Uint8Array(20 + text.length + rest.length + more.byteLength);
  result.set(new Uint8Array(glb, 0, 20));
  result.set(new TextEncoder().encode(text), 20);
  result.set(rest, 20 + text.length);
  result.set(more, 20 + text.length + rest.length);
  new DataView(result.buffer).setUint32(8, result.length, true);
  new DataView(result.buffer).setUint32(12, text.length, true);
  return result.buffer;
}

/** The same model file with more uses of its first mesh, which cost only a few bytes each. */
export function copies(glb: ArrayBuffer, count: number, place: (i: number) => number[]): ArrayBuffer {
  return changed(glb, ({ nodes }) => {
    for (let i = 0; i < count; i++) {
      nodes[0].children.push(nodes.length);
      nodes.push({ mesh: 0, translation: place(i) }); // in metres
    }
  });
}

/** Side by side, 100 in a row. */
export const inRows = (i: number) => [(i % 100) * 0.07, Math.floor(i / 100) * 0.05, 0];
/** One metre apart, for kilometres. */
export const farApart = (i: number) => [i, 0, 0];

export const TOO_BIG = { kind: "too_big", message: "This model is too big to show.", line: null };
export const BROKEN = { kind: "view", message: "The 3D view can't show this model.", line: null };

export async function frames(count: number): Promise<void> {
  for (let i = 0; i < count; i++) await new Promise(requestAnimationFrame);
}

/** Counts calls of these WebGL functions from now on, on this canvas or on all. */
export function countCalls(names: (keyof WebGL2RenderingContext)[], canvas?: HTMLCanvasElement) {
  const counter = { count: 0 };
  for (const name of names) {
    const original = WebGL2RenderingContext.prototype[name] as (...args: unknown[]) => unknown;
    vi.spyOn(WebGL2RenderingContext.prototype as any, name).mockImplementation(function (
      this: WebGL2RenderingContext,
      ...args: unknown[]
    ) {
      if (!canvas || this.canvas === canvas) counter.count++;
      return original.apply(this, args);
    } as any);
  }
  return counter;
}

export const DRAW_CALLS = [
  "drawElements",
  "drawArrays",
  "drawElementsInstanced",
  "drawArraysInstanced",
] as const;

export interface Pixels {
  width: number;
  height: number;
  /** Red, green and blue, 0 to 255. */
  at(x: number, y: number): [number, number, number];
}

export function pixelsOf(image: HTMLCanvasElement | HTMLImageElement): Pixels {
  const { width, height } = image;
  const copy = new OffscreenCanvas(width, height).getContext("2d")!;
  copy.drawImage(image, 0, 0);
  const { data } = copy.getImageData(0, 0, width, height);
  return {
    width,
    height,
    at: (x, y) => {
      const i = 4 * (y * width + x);
      return [data[i], data[i + 1], data[i + 2]];
    },
  };
}

export const brightness = ([r, g, b]: [number, number, number]) => (r + g + b) / 3;

/** The box around all pixels for which `test` holds. */
export function outline(pixels: Pixels, test: (rgb: [number, number, number]) => boolean) {
  let [left, top, right, bottom] = [Infinity, Infinity, -Infinity, -Infinity];
  for (let y = 0; y < pixels.height; y++) {
    for (let x = 0; x < pixels.width; x++) {
      if (!test(pixels.at(x, y))) continue;
      left = Math.min(left, x);
      right = Math.max(right, x + 1);
      top = Math.min(top, y);
      bottom = Math.max(bottom, y + 1);
    }
  }
  return { x: (left + right) / 2, y: (top + bottom) / 2, width: right - left, height: bottom - top };
}
