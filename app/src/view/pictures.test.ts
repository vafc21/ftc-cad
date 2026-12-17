import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { commands } from "vitest/browser";
import { Viewer } from "./Viewer";
import { takePictures } from "./pictures";
import {
  BROKEN,
  type Pixels,
  TOO_BIG,
  brightness,
  changed,
  copies,
  farApart,
  outline,
  pixelsOf,
  plateGlb,
} from "../testing";

beforeEach(() => commands.setTheme("light"));
afterEach(() => void vi.restoreAllMocks());

async function look(png: string): Promise<Pixels> {
  const image = new Image();
  image.src = `data:image/png;base64,${png}`;
  await image.decode();
  return pixelsOf(image);
}

/** Width and height of the part in a picture, in pixels. */
function part(pixels: Pixels) {
  const background = brightness(pixels.at(0, 0));
  return outline(pixels, (rgb) => Math.abs(brightness(rgb) - background) > 12);
}

async function pictures(glb: ArrayBuffer) {
  const taken = await takePictures(glb);
  const looked = await Promise.all(taken.map(async ({ view, png_base64 }) => [view, await look(png_base64)]));
  return Object.fromEntries(looked) as Record<"iso" | "front" | "top" | "right", Pixels>;
}

test("four different pictures of 768 x 768", async () => {
  const taken = await takePictures(await plateGlb());
  expect(taken.map((picture) => picture.view)).toEqual(["iso", "front", "top", "right"]);
  expect(new Set(taken.map((picture) => picture.png_base64)).size).toBe(4);
  for (const { png_base64 } of taken) {
    const { width, height } = await look(png_base64);
    expect([width, height]).toEqual([768, 768]);
  }
});

test("pictures that would be large files are taken smaller, so that slow Wi-Fi can send them", async () => {
  vi.spyOn(HTMLCanvasElement.prototype, "toDataURL").mockImplementation(function (this: HTMLCanvasElement) {
    return `data:image/png;base64,${"A".repeat(this.width * this.height)}`; // nothing but noise
  });
  const taken = await takePictures(await plateGlb());
  expect(taken.map((picture) => picture.view)).toEqual(["iso", "front", "top", "right"]);
  expect(taken.map((picture) => picture.png_base64.length)).toEqual(Array(4).fill(384 * 384));
});

test("front, top and right show the plate's outlines, as large as they fit", async () => {
  const { front, top, right, iso } = await pictures(await plateGlb());
  for (const [picture, across, up] of [
    [front, 60, 6],
    [top, 60, 40],
    [right, 40, 6],
  ] as const) {
    const { x, y, width, height } = part(picture);
    expect(width).toBeGreaterThan(768 * 0.8);
    expect(width).toBeLessThan(768);
    const mm = width / across;
    expect(Math.abs(height / mm - up)).toBeLessThan(0.3); // the edges have a width too
    expect(Math.abs(x - 384)).toBeLessThan(2);
    expect(Math.abs(y - 384)).toBeLessThan(2);
  }
  const seen = part(iso);
  expect(Math.max(seen.width, seen.height)).toBeGreaterThan(768 * 0.8);
  expect(Math.max(seen.width, seen.height)).toBeLessThan(768);
});

test("the views look from the sides they are named after", async () => {
  // A second, small plate to the right, behind and above the first one: +60 mm in x, y and z.
  // It must be at the top right of each picture, or the picture is mirrored or turned.
  const glb = changed(await plateGlb(), (gltf) => {
    gltf.nodes.push({ mesh: 0, name: "mark", translation: [0.06, 0.06, 0.06], scale: [0.2, 0.2, 0.2] });
    gltf.nodes[0].children.push(gltf.nodes.length - 1);
  });
  const { front, top, right } = await pictures(glb);
  const marked = (pixels: Pixels, side: "left" | "right") => {
    const background = brightness(pixels.at(0, 0));
    const x0 = side === "left" ? 0 : pixels.width * 0.8;
    for (let y = 0; y < pixels.height / 2; y++) {
      for (let x = Math.ceil(x0); x < x0 + pixels.width * 0.2; x++) {
        if (Math.abs(brightness(pixels.at(x, y)) - background) > 12) return true;
      }
    }
    return false;
  };
  for (const picture of [front, top, right]) {
    expect(marked(picture, "right")).toBe(true);
    expect(marked(picture, "left")).toBe(false);
  }
});

test("holes can be seen", async () => {
  const { top } = await pictures(await plateGlb());
  const mm = part(top).width / 60;
  const at = (x: number, y: number) =>
    brightness(top.at(Math.round(384 + x * mm), Math.round(384 - y * mm)));
  const background = brightness(top.at(0, 0));
  for (const x of [-20, 20]) {
    expect(at(x, 0)).toBe(background); // through the hole
    expect(at(x, 8)).toBeLessThan(background - 12); // the face next to it
    const rim = Array.from({ length: 21 }, (_, i) => at(x + 2 + i * 0.05, 0));
    expect(Math.min(...rim)).toBeLessThan(90); // a dark line around it
  }
});

test("the background is light in the dark theme too", async () => {
  await commands.setTheme("dark");
  const { iso, front } = await pictures(await plateGlb());
  for (const picture of [iso, front]) expect(brightness(picture.at(0, 0))).toBeGreaterThan(230);
});

test("the visible view is not disturbed, and the pictures' drawing is freed", async () => {
  const canvas = document.createElement("canvas");
  canvas.style.cssText = "width: 400px; height: 300px";
  document.body.append(canvas);
  const viewer = new Viewer(canvas);
  const lost = vi.fn();
  viewer.onLost = lost;
  const glb = await plateGlb();
  await viewer.load(glb);
  const drawings = vi.spyOn(HTMLCanvasElement.prototype, "getContext");
  await takePictures(glb);
  const contexts = drawings.mock.results.map((result) => result.value).filter(Boolean);
  expect(contexts.length).toBeGreaterThan(0);
  // Only a few can exist at once. One too many would end the oldest, which is the visible view.
  for (const context of contexts) expect(context.isContextLost()).toBe(true);
  expect(canvas.getContext("webgl2")!.isContextLost()).toBe(false);
  expect(lost).not.toHaveBeenCalled();
  viewer.dispose();
  canvas.remove();
});

test("a broken model and one that is too big are refused in plain words", async () => {
  vi.spyOn(console, "error").mockReturnValue();
  await expect(takePictures(new ArrayBuffer(8))).rejects.toEqual(BROKEN);
  const start = performance.now();
  await expect(takePictures(copies(await plateGlb(), 10_000, farApart))).rejects.toEqual(TOO_BIG);
  expect(performance.now() - start).toBeLessThan(2000);
});
