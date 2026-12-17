import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { commands } from "vitest/browser";
import { Viewer } from "./Viewer";
import { DRAW_CALLS, brightness, changed, countCalls, frames, outline, pixelsOf, plateGlb } from "../testing";

let canvas: HTMLCanvasElement;
let viewer: Viewer;
let plate: ArrayBuffer;

beforeEach(async () => {
  // Keeps what was drawn, so that a test can read it at any time.
  const getContext = HTMLCanvasElement.prototype.getContext as Function;
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(function (
    this: HTMLCanvasElement,
    type: string,
    options?: object,
  ) {
    return getContext.call(this, type, { ...options, preserveDrawingBuffer: true });
  } as any);
  // OrbitControls asks for this, but only real mice have it.
  vi.spyOn(Element.prototype, "setPointerCapture").mockImplementation(() => {});
  vi.spyOn(Element.prototype, "releasePointerCapture").mockImplementation(() => {});

  await commands.setTheme("light");
  canvas = document.createElement("canvas");
  canvas.style.cssText = "display: block; width: 800px; height: 600px";
  document.body.append(canvas);
  viewer = new Viewer(canvas);
  plate = await plateGlb();
  await frames(3); // the empty view has been drawn
});

afterEach(() => {
  viewer.dispose();
  canvas.remove();
  vi.restoreAllMocks();
});

/** The plate's outline on screen: its edges are the only dark lines in the light theme. */
const edges = () => outline(pixelsOf(canvas), (rgb) => brightness(rgb) < 80);

async function drag(button: number, dx: number, dy: number) {
  const send = (type: string, x: number, y: number) =>
    canvas.dispatchEvent(
      new PointerEvent(type, {
        bubbles: true,
        pointerId: 1,
        pointerType: "mouse",
        button,
        buttons: type === "pointerup" ? 0 : button === 2 ? 2 : 1,
        clientX: 400 + x,
        clientY: 300 + y,
      }),
    );
  send("pointerdown", 0, 0);
  for (let i = 1; i <= 5; i++) send("pointermove", (dx * i) / 5, (dy * i) / 5);
  send("pointerup", dx, dy);
  await frames(2);
}

const sizeOf = (box: THREE.Box3) => box.getSize(new THREE.Vector3()).toArray();

test("load gives the size in mm with Z up", async () => {
  const box = await viewer.load(plate);
  [60, 40, 6].forEach((mm, i) => expect(sizeOf(box)[i]).toBeCloseTo(mm, 3));
  [0, 0, 0].forEach((mm, i) => expect(box.getCenter(new THREE.Vector3()).toArray()[i]).toBeCloseTo(mm, 3));
});

test("the plate fills a good part of the view after the first load", async () => {
  await viewer.load(plate);
  await frames(2);
  const box = edges();
  expect(box.width).toBeGreaterThan(560);
  expect(box.width).toBeLessThan(780);
  expect(box.height).toBeLessThan(580);
  expect(Math.abs(box.x - 400)).toBeLessThan(20);
  expect(Math.abs(box.y - 300)).toBeLessThan(40);
});

test("loading twice leaves one model", async () => {
  const draws = countCalls([...DRAW_CALLS]);
  await viewer.load(plate);
  await frames(2);
  const [image, perFrame] = [canvas.toDataURL(), draws.count];
  expect(perFrame).toBeGreaterThan(0);
  draws.count = 0;
  await viewer.load(plate);
  await frames(2);
  expect(draws.count).toBe(perFrame);
  expect(canvas.toDataURL()).toBe(image);
});

test("of two loads at once, the last one is shown", async () => {
  const large = changed(plate, (gltf) => (gltf.nodes[0].scale = [2, 2, 2]));
  await viewer.load(plate);
  await frames(2);
  const image = canvas.toDataURL();
  // The first file takes longer to read.
  const read = GLTFLoader.prototype.parseAsync;
  vi.spyOn(GLTFLoader.prototype, "parseAsync").mockImplementationOnce(async function (this: GLTFLoader, ...file) {
    await frames(5);
    return read.apply(this, file);
  });
  const [first, last] = await Promise.all([viewer.load(large), viewer.load(plate)]);
  expect(sizeOf(first)[0]).toBeCloseTo(120, 2);
  expect(sizeOf(last)[0]).toBeCloseTo(60, 2);
  await frames(2);
  expect(canvas.toDataURL()).toBe(image);
});

test("a new version keeps the camera, and fit shows all of it", async () => {
  await viewer.load(plate);
  await drag(0, 120, 60);
  const before = edges();
  const large = changed(plate, (gltf) => (gltf.nodes[0].scale = [1.5, 1.5, 1.5]));
  await viewer.load(large);
  await frames(2);
  expect(edges().width / before.width).toBeGreaterThan(1.2);
  viewer.fit();
  await frames(2);
  expect(edges().width).toBeLessThan(780);
  expect(edges().height).toBeLessThan(580);
});

test("a broken model is refused and the old one stays", async () => {
  await viewer.load(plate);
  await frames(2);
  const image = canvas.toDataURL();
  await expect(viewer.load(new TextEncoder().encode("not a model").buffer)).rejects.toThrow();
  const empty = changed(plate, (gltf) => (gltf.scenes[0].nodes = []));
  await expect(viewer.load(empty)).rejects.toThrow();
  await frames(2);
  expect(canvas.toDataURL()).toBe(image);
});

test("a model can't load anything from elsewhere", async () => {
  const fetched = vi.spyOn(window, "fetch");
  const outside = changed(plate, (gltf) => {
    gltf.buffers.push({ uri: "http://127.0.0.1:9/secret.bin", byteLength: gltf.buffers[0].byteLength });
    for (const view of gltf.bufferViews) view.buffer = 1;
  });
  await expect(viewer.load(outside)).rejects.toThrow();
  expect(fetched).not.toHaveBeenCalled();
});

test("the left button turns, the right one moves, the wheel zooms", async () => {
  await viewer.load(plate);
  await frames(2);
  const start = edges();

  await drag(2, 60, 40);
  const moved = edges();
  expect(Math.abs(moved.x - start.x - 60)).toBeLessThan(12);
  expect(Math.abs(moved.y - start.y - 40)).toBeLessThan(12);
  await drag(2, -60, -40);

  await drag(0, 0, 400); // up to the top view, where the plate shows its 40 mm side
  const turned = edges();
  expect(turned.height / turned.width).toBeGreaterThan(start.height / start.width + 0.05);

  canvas.dispatchEvent(new WheelEvent("wheel", { deltaY: 300, clientX: 400, clientY: 300, cancelable: true }));
  await frames(2);
  expect(edges().width).toBeLessThan(turned.width * 0.95);
});

test("the keyboard turns, moves and zooms", async () => {
  await viewer.load(plate);
  await frames(2);
  for (const init of [
    { code: "ArrowLeft", shiftKey: true },
    { code: "ArrowLeft" },
    { code: "Equal", key: "+" },
    { code: "Minus", key: "-" },
  ]) {
    const before = canvas.toDataURL();
    canvas.dispatchEvent(new KeyboardEvent("keydown", { ...init, bubbles: true, cancelable: true }));
    await frames(2);
    expect(canvas.toDataURL(), init.code).not.toBe(before);
  }
});

test("nothing is drawn while nothing changes", async () => {
  await viewer.load(plate);
  await frames(3);
  const draws = countCalls([...DRAW_CALLS]);
  canvas.dispatchEvent(new PointerEvent("pointermove", { bubbles: true, clientX: 300, clientY: 200 }));
  await frames(30);
  expect(draws.count).toBe(0);
  viewer.fit();
  viewer.fit();
  await frames(5);
  const once = draws.count;
  expect(once).toBeGreaterThan(0);
  canvas.style.width = "700px";
  await frames(5);
  expect(draws.count).toBe(2 * once);
  expect(canvas.width).toBe(Math.round(700 * devicePixelRatio));
});

test("it follows the system's light and dark theme", async () => {
  await viewer.load(plate);
  await frames(2);
  const background = () => brightness(pixelsOf(canvas).at(2, 2));
  expect(background()).toBeGreaterThan(200);
  await commands.setTheme("dark");
  await frames(3);
  expect(background()).toBeLessThan(60);
  // All three visible sides of the plate stand out from the dark background.
  const bright = outline(pixelsOf(canvas), (rgb) => brightness(rgb) > 90);
  expect(bright.width).toBeGreaterThan(500);
});

test("parts keep their colours, and black ones can still be told from a dark background", async () => {
  const painted = (colour: number[]) =>
    changed(plate, (gltf) => {
      gltf.materials = [{ pbrMetallicRoughness: { baseColorFactor: [...colour, 1] } }];
      for (const primitive of gltf.meshes[0].primitives) primitive.material = 0;
    });
  await viewer.load(painted([1, 0.2, 0]));
  await frames(2);
  const [red, green, blue] = pixelsOf(canvas).at(400, 300);
  expect(red).toBeGreaterThan(green + 60);
  expect(green).toBeGreaterThan(blue + 60);

  await commands.setTheme("dark");
  await viewer.load(painted([0, 0, 0]));
  await frames(3);
  const pixels = pixelsOf(canvas);
  const [background, top, front] = [pixels.at(2, 2), pixels.at(400, 300), pixels.at(300, 390)].map(brightness);
  expect(top - background).toBeGreaterThan(25);
  expect(front - background).toBeGreaterThan(12);
  expect(top - front).toBeGreaterThan(8);
});

test("a lost graphics context is reported and comes back", async () => {
  const lost: boolean[] = [];
  viewer.onLost = (isLost) => lost.push(isLost);
  await viewer.load(plate);
  await frames(2);
  const image = canvas.toDataURL();
  const context = canvas.getContext("webgl2")!.getExtension("WEBGL_lose_context")!;
  context.loseContext();
  await vi.waitFor(() => expect(lost).toEqual([true]));
  context.restoreContext();
  await vi.waitFor(() => expect(lost).toEqual([true, false]));
  await frames(2);
  expect(canvas.toDataURL()).toBe(image);
});

test("replaced models are freed", async () => {
  await viewer.load(plate);
  await frames(2);
  const made = countCalls(["createBuffer"]);
  const freed = countCalls(["deleteBuffer"]);
  for (let i = 0; i < 3; i++) {
    await viewer.load(plate);
    await frames(2);
  }
  expect(made.count).toBeGreaterThan(0);
  expect(freed.count).toBe(made.count);
});

test("dispose frees everything and stops drawing", async () => {
  await viewer.load(plate);
  const lost = vi.fn();
  viewer.onLost = lost;
  const late = viewer.load(plate);
  viewer.fit();
  viewer.dispose();
  const draws = countCalls([...DRAW_CALLS]);
  await late;
  await drag(0, 50, 50);
  canvas.style.width = "600px";
  await commands.setTheme("dark");
  await frames(5);
  expect(draws.count).toBe(0);
  expect(canvas.getContext("webgl2")!.isContextLost()).toBe(true);
  expect(lost).not.toHaveBeenCalled();
});
