import * as THREE from "three";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { commands } from "vitest/browser";
import threePartsUrl from "./fixtures/three-parts.glb?url";
import { type ViewItem, Viewer } from "./Viewer";
import {
  BROKEN,
  DRAW_CALLS,
  TOO_BIG,
  brightness,
  changed,
  copies,
  countCalls,
  farApart,
  frames,
  inRows,
  outline,
  pixelsOf,
  plateGlb,
} from "../testing";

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
  const [first, last] = await Promise.all([viewer.load(large), viewer.load(plate)]);
  expect(sizeOf(first)[0]).toBeCloseTo(120, 2);
  expect(sizeOf(last)[0]).toBeCloseTo(60, 2);
  await frames(2);
  expect(canvas.toDataURL()).toBe(image);
});

test.for([6, 1 / 6])("a model that is %f times as large is fitted again, from the same side", async (scale) => {
  await viewer.load(changed(plate, (gltf) => (gltf.nodes[0].scale = [1 / scale, 1 / scale, 1 / scale])));
  await drag(0, 120, 60);
  viewer.fit();
  await frames(2);
  const before = edges();
  await viewer.load(plate);
  await frames(2);
  const after = edges();
  expect(after.width / before.width).toBeCloseTo(1, 1);
  expect(after.height / before.height).toBeCloseTo(1, 1);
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
  const details = vi.spyOn(console, "error").mockReturnValue();
  const broken = {
    "not a model": new TextEncoder().encode("not a model").buffer,
    "a file that ends early": plate.slice(0, -100),
    "a part that does not exist": changed(plate, (gltf) => (gltf.nodes[1].mesh = 7)),
    "a node inside itself": changed(plate, (gltf) => (gltf.nodes[1].children = [0])),
    "more corners than the file has": changed(plate, (gltf) => (gltf.accessors[0].count = 500_000)),
    "fewer corners than none": changed(plate, (gltf) => (gltf.accessors[0].count = -4)),
    "no size": changed(plate, (gltf) => (gltf.nodes[0].scale = [0, 0, 0])),
    "almost no size": changed(plate, (gltf) => (gltf.nodes[0].scale = [1e-9, 1e-9, 1e-9])),
    "faces without corners": changed(plate, ({ accessors }) => accessors.forEach((list: any) => (list.count = 0))),
    "endless size": changed(plate, (gltf) => (gltf.nodes[0].scale = [1e38, 1e38, 1e38])),
  };
  for (const [name, glb] of Object.entries(broken)) await expect(viewer.load(glb), name).rejects.toEqual(BROKEN);
  expect(details).toHaveBeenCalledTimes(Object.keys(broken).length);
  await frames(2);
  expect(canvas.toDataURL()).toBe(image);
});

/** Small files that ask for a lot of work. */
const ATTACKS: Record<string, (plate: ArrayBuffer) => ArrayBuffer> = {
  "copies in rows": (plate) => copies(plate, 30_000, inRows),
  "copies far apart": (plate) => copies(plate, 10_000, farApart),
  "one face many times in a part": (plate) =>
    changed(plate, ({ meshes: [{ primitives }] }) => {
      for (let i = 0; i < 20_000; i++) primitives.push(primitives[2]);
    }),
  "many parts of few triangles": (plate) =>
    changed(copies(plate, 30_000, inRows), ({ meshes: [mesh] }) => (mesh.primitives = [0, 1, 3, 5].map((i) => mesh.primitives[i]))),
  "many nodes without a part": (plate) =>
    changed(plate, ({ nodes }) => {
      for (let i = 0; i < 200_000; i++) nodes[0].children.push(nodes.push({}) - 1);
    }),
};

test("a good model shows after one without a size", async () => {
  vi.spyOn(console, "error").mockReturnValue();
  await viewer.load(changed(plate, (gltf) => (gltf.nodes[0].scale = [0, 0, 0]))).catch(() => {});
  await viewer.load(plate);
  await frames(2);
  expect(edges().width).toBeGreaterThan(560);
  expect(edges().width).toBeLessThan(780);
});

test("a flat model is shown", async () => {
  await viewer.load(changed(plate, (gltf) => (gltf.nodes[1].scale = [1, 1, 0])));
  await frames(2);
  expect(edges().width).toBeGreaterThan(560);
});

test.for(Object.entries(ATTACKS))("a small file can't ask for endless work: %s", { timeout: 60_000 }, async ([, make]) => {
  await viewer.load(plate);
  const glb = make(plate);
  expect(glb.byteLength).toBeLessThan(4_000_000);
  const start = performance.now();
  const outcome = await viewer.load(glb).catch((error: unknown) => error);
  expect(performance.now() - start).toBeLessThan(2000);
  expect(outcome).toEqual(TOO_BIG);
});

test("a count below zero can't hide the work for other faces", async () => {
  vi.spyOn(console, "error").mockReturnValue();
  const lie = changed(plate, ({ accessors, meshes: [{ primitives }] }) => {
    for (let i = 0; i < 60_000; i++) primitives.push(primitives[2]);
    const below = accessors.push({ ...accessors[0], count: -1e9 }) - 1;
    primitives.push({ attributes: { POSITION: below }, indices: below });
  });
  const read = vi.spyOn(ArrayBuffer.prototype, "slice");
  await expect(viewer.load(lie)).rejects.toEqual(BROKEN);
  expect(read).not.toHaveBeenCalled(); // refused before any face was read
});

test("a long name costs nothing, however many faces the part has", async () => {
  const named = changed(plate, ({ meshes: [mesh] }) => {
    mesh.name = "x".repeat(1_000_000);
    for (let i = 0; i < 20_000; i++) mesh.primitives.push(mesh.primitives[0]);
  });
  const start = performance.now();
  await viewer.load(named);
  expect(performance.now() - start).toBeLessThan(2000);
});

test("large but honest designs are shown", { timeout: 60_000 }, async () => {
  // As much work as a design with 1,500 socket head screws: 534,000 triangles in 12,000 faces.
  const screws = copies(plate, 1500, inRows);
  expect(sizeOf(await viewer.load(screws))[0]).toBeGreaterThan(6000);
  // As much as one plate with 1,600 holes: 278,000 triangles in one part.
  const holes = changed(plate, ({ meshes: [{ primitives }] }) => {
    const [face, wall] = [primitives[2], primitives[6]];
    for (let i = 0; i < 1600; i++) primitives.push(face, wall);
  });
  expect(sizeOf(await viewer.load(holes))[0]).toBeCloseTo(60, 3);
});

test("a model can't load anything from elsewhere", async () => {
  const fetched = vi.spyOn(window, "fetch");
  const outside = changed(plate, (gltf) => {
    gltf.buffers.push({ uri: "http://127.0.0.1:9/secret.bin", byteLength: gltf.buffers[0].byteLength });
    for (const view of gltf.bufferViews) view.buffer = 1;
  });
  vi.spyOn(console, "error").mockReturnValue();
  await expect(viewer.load(outside)).rejects.toEqual(BROKEN);
  expect(fetched).not.toHaveBeenCalled();
});

test("Fit turns back to the first view, from the front right above", async () => {
  await viewer.load(plate);
  await frames(2);
  const start = edges();
  await drag(0, 150, -300); // from below
  await drag(2, 80, 0);
  expect(edges()).not.toEqual(start);
  viewer.fit();
  await frames(2);
  const back = edges();
  for (const side of ["x", "y", "width", "height"] as const) expect(Math.abs(back[side] - start[side]), side).toBeLessThan(3);
});

test("a double click beside the model turns back too, and one on it does nothing", async () => {
  await viewer.load(plate);
  await frames(2);
  const start = edges();
  await drag(0, 150, 100);
  const turned = edges();
  const { left, top } = canvas.getBoundingClientRect();
  const click = (x: number, y: number) =>
    canvas.dispatchEvent(new MouseEvent("dblclick", { bubbles: true, clientX: left + x, clientY: top + y }));
  click(turned.x, turned.y); // its middle
  await frames(2);
  expect(edges()).toEqual(turned);
  click(10, 10);
  await frames(2);
  expect(Math.abs(edges().width - start.width)).toBeLessThan(3);
});

test("it tells once the user has turned the view, but not for moving or zooming", async () => {
  const turned = vi.fn();
  viewer.onTurned = turned;
  await viewer.load(plate);
  await frames(2);
  await drag(2, 60, 40);
  canvas.dispatchEvent(new WheelEvent("wheel", { deltaY: 300, clientX: 400, clientY: 300, cancelable: true }));
  await frames(2);
  expect(turned).not.toHaveBeenCalled();
  await drag(0, 60, 0);
  expect(turned).toHaveBeenCalled();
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

// ---- several models at their places, as a robot shows its items ----

const item = (key: string, glb: ArrayBuffer, place: Partial<ViewItem> = {}): ViewItem => ({
  key,
  glb,
  isFile: false,
  at: [0, 0, 0],
  turn: [0, 0, 0],
  ...place,
});
const near = (box: THREE.Box3, min: number[], max: number[]) => {
  box.min.toArray().forEach((mm, i) => expect(mm, `min ${box.min.toArray()}`).toBeCloseTo(min[i], 2));
  box.max.toArray().forEach((mm, i) => expect(mm, `max ${box.max.toArray()}`).toBeCloseTo(max[i], 2));
};

test("show places each item and returns the whole box", async () => {
  const { box, boxes, refused } = await viewer.show([
    item("plate", plate, { at: [100, 0, 0], turn: [0, 0, 90] }),
    item("other", plate, { at: [0, 0, 50] }),
  ]);
  // The plate is 60 x 40 x 6 around the origin: turned a quarter about Z it is 40 x 60.
  near(boxes.plate, [80, -30, -3], [120, 30, 3]);
  near(boxes.other, [-30, -20, 47], [30, 20, 53]);
  near(box!, [-30, -30, -3], [120, 30, 53]);
  expect(refused).toEqual({});
  await frames(2);
  const seen = edges();
  expect(seen.width).toBeGreaterThan(400); // fitted to both
  expect(seen.width).toBeLessThan(780);
});

test("show with no items shows nothing and has no box", async () => {
  await viewer.show([item("plate", plate)]);
  await frames(2);
  expect((await viewer.show([])).box).toBeNull();
  await frames(2);
  expect(edges().width).toBe(-Infinity); // no dark pixel left
});

test("moving an item reuses its model", async () => {
  await viewer.show([item("plate", plate)]);
  await frames(2);
  const before = edges();
  const read = vi.spyOn(ArrayBuffer.prototype, "slice"); // readGlb copies each face's numbers out of the file
  const { boxes } = await viewer.show([item("plate", plate, { at: [10, 0, 0] })]);
  expect(read).not.toHaveBeenCalled();
  near(boxes.plate, [-20, -20, -3], [40, 20, 3]);
  await frames(2);
  expect(edges().x).toBeGreaterThan(before.x + 20); // moved right, and the camera stayed
});

test("a model that is no longer shown is freed", async () => {
  const other = changed(plate, (gltf) => (gltf.nodes[0].scale = [1.2, 1.2, 1.2]));
  await viewer.show([item("a", plate), item("b", other)]);
  await frames(2);
  const freed = countCalls(["deleteBuffer"]);
  await viewer.show([item("a", plate)]);
  await frames(2);
  expect(freed.count).toBeGreaterThan(0);
  const draws = countCalls([...DRAW_CALLS]);
  await viewer.show([item("a", plate), item("a2", plate, { at: [80, 0, 0] })]); // one model, drawn twice
  await frames(2);
  expect(draws.count).toBeGreaterThan(0);
});

test("load after show shows only the loaded model, and show after load only the items", async () => {
  await viewer.show([item("a", plate, { at: [500, 0, 0] })]);
  expect(sizeOf(await viewer.load(plate))[0]).toBeCloseTo(60, 3);
  viewer.fit();
  await frames(2);
  const alone = edges();
  expect(Math.abs(alone.x - 400)).toBeLessThan(20);
  const { box } = await viewer.show([item("b", plate, { at: [0, 100, 0] })]);
  near(box!, [-30, 80, -3], [30, 120, 3]);
});

test("a model the view can't show is left out and named, the others are shown", async () => {
  vi.spyOn(console, "error").mockReturnValue();
  const broken = new TextEncoder().encode("not a model").buffer;
  const { box, boxes, refused } = await viewer.show([item("bad", broken), item("good", plate)]);
  expect(refused).toEqual({ bad: BROKEN });
  expect(Object.keys(boxes)).toEqual(["good"]);
  near(box!, [-30, -20, -3], [30, 20, 3]);
});

test("a file model above the design limits is shown with file limits", { timeout: 120_000 }, async () => {
  // About 1,210,000 triangles: more than a design may have, far less than an imported robot can.
  const big = copies(plate, 3400, inRows);
  expect((await viewer.show([item("design", big)])).refused).toEqual({ design: TOO_BIG });
  const { refused, boxes } = await viewer.show([item("file", big, { isFile: true })]);
  expect(refused).toEqual({});
  expect(sizeOf(boxes.file)[0]).toBeGreaterThan(6000);
});

test("three-parts.glb, an imported assembly, shows 120 x 60 x 22.5", async () => {
  const assembly = await (await fetch(threePartsUrl)).arrayBuffer();
  const { box } = await viewer.show([item("robot", assembly, { isFile: true })]);
  [120, 60, 22.5].forEach((mm, i) => expect(sizeOf(box!)[i]).toBeCloseTo(mm, 1));
});

test("a new model waits for a frame, so the page can say so before the long read", async () => {
  let drawnFirst = false;
  requestAnimationFrame(() => (drawnFirst = true));
  const read = vi.spyOn(ArrayBuffer.prototype, "slice").mockImplementation(function (this: ArrayBuffer, ...args) {
    expect(drawnFirst).toBe(true);
    read.mockRestore();
    return this.slice(...args);
  });
  await viewer.show([item("plate", plate)]);
  expect(drawnFirst).toBe(true);
});

test("of two shows at once, only the last one changes the view, and both tell what it shows", async () => {
  const other = changed(plate, (gltf) => (gltf.nodes[0].scale = [2, 2, 2]));
  const [first, last] = await Promise.all([
    viewer.show([item("big", other)]),
    viewer.show([item("plate", plate, { at: [0, 0, 100] })]),
  ]);
  expect(Object.keys(first.boxes)).toEqual(["plate"]);
  expect(first).toEqual(last);
  near(last.box!, [-30, -20, 97], [30, 20, 103]);
  // A show that waits while load comes changes nothing: the loaded model stays.
  const late = viewer.show([item("bigger", changed(plate, (gltf) => (gltf.nodes[0].scale = [3, 3, 3])))]);
  await viewer.load(plate);
  const { box, boxes } = await late;
  expect(boxes).toEqual({});
  near(box!, [-30, -20, -3], [30, 20, 3]);
});

test("a model the view refused is not read again", async () => {
  const details = vi.spyOn(console, "error").mockReturnValue();
  const broken = new TextEncoder().encode("not a model").buffer;
  for (const at of [0, 10, 20]) {
    const { refused } = await viewer.show([item("bad", broken, { at: [at, 0, 0] }), item("good", plate)]);
    expect(refused).toEqual({ bad: BROKEN });
  }
  expect(details).toHaveBeenCalledTimes(1);
});

// ---- a part that was just added ----

test("reveal moves back, looking the same way, only when the item isn't wholly in view", async () => {
  await viewer.show([item("robot", plate)]);
  await frames(2);
  await drag(0, 120, 40); // the user turned it
  const alone = edges();
  // Beside it and in view: the camera stays.
  await viewer.show([item("robot", plate), item("near", plate, { at: [0, 0, 8] })]);
  await frames(2);
  const before = edges();
  viewer.reveal("near");
  await frames(2);
  expect(edges()).toEqual(before);

  // Less than twice as large in all, so show alone doesn't fit it again, and part of it is outside.
  await viewer.show([item("robot", plate), item("beside", plate, { at: [58, 0, 0] })]);
  await frames(2);
  const cut = edges();
  expect(Math.max(cut.x + cut.width / 2, 800 - (cut.x - cut.width / 2))).toBeGreaterThan(796); // up to an edge of the view
  viewer.reveal("beside");
  await frames(2);
  const seen = edges();
  expect(seen.x - seen.width / 2).toBeGreaterThan(5);
  expect(seen.x + seen.width / 2).toBeLessThan(795);
  expect(seen.width).toBeGreaterThan(400);
  // From the same side: the robot alone still has the shape it had.
  await viewer.show([item("robot", plate)]);
  await frames(2);
  const again = edges();
  expect(again.width / again.height).toBeCloseTo(alone.width / alone.height, 1);
  viewer.reveal("gone"); // not there: nothing happens
});
