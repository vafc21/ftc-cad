import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import type { EngineError } from "../lib/engine";
import type { Vec3 } from "../lib/robot";
import { DESIGN_LIMITS, FILE_LIMITS } from "./glb";
import { placement } from "./placement";
import { type Model, addLights, readModel } from "./scene";

const THEMES = {
  light: { background: "#edf1f6", grid: "#8698b1" },
  dark: { background: "#171c25", grid: "#607895" },
};
/** Looks from the front right above. */
const FIRST_DIRECTION = new THREE.Vector3(0.55, -1, 0.8).normalize();
const FIELD_OF_VIEW = 30;
const MARGIN = 1.12;
/** A new model that is this many times larger or smaller than the one before is fitted to the view. */
const OTHER_SIZE = 2;
const GRID_CELLS = 24;

/** One model at its place, as a robot shows its items. */
export interface ViewItem {
  /** Stays the same while the item is moved. */
  key: string;
  glb: ArrayBuffer;
  /** An imported STEP file's model, which may be far larger than a design's. */
  isFile: boolean;
  /** In mm. */
  at: Vec3;
  /** In degrees, see `placement`. */
  turn: Vec3;
}

export interface Shown {
  /** Of all items, in mm with Z up. `null` if none is shown. */
  box: THREE.Box3 | null;
  /** Of each item that is shown, at its place. */
  boxes: Record<string, THREE.Box3>;
  /** Why the view can't show an item, by its key. Such an item is left out; the others are shown. */
  refused: Record<string, EngineError>;
}

/** An item's object in the scene, which shares its model's geometry. */
interface Placed {
  glb: ArrayBuffer;
  object: THREE.Object3D;
  /** The `at` and `turn` that `object` and `box` are for. */
  place: string;
  box: THREE.Box3;
}

/**
 * Shows one model, or several at their places, on a canvas: the left button turns, the right one (or
 * Shift and the left one) moves, the wheel zooms. A double click beside the model turns back to the first view. Draws only
 * when something changed.
 */
export class Viewer {
  /** Is told when the graphics card lost the drawing (true) and when it is back (false). */
  onLost: (isLost: boolean) => void = () => {};
  /** Is told each time the user has turned the view. */
  onTurned: () => void = () => {};

  #canvas: HTMLCanvasElement;
  #renderer: THREE.WebGLRenderer;
  #scene = new THREE.Scene();
  #camera = new THREE.PerspectiveCamera(FIELD_OF_VIEW);
  #controls: OrbitControls;
  #darkTheme = matchMedia("(prefers-color-scheme: dark)");
  #size: ResizeObserver;
  /** All that is shown: the loaded model, or the placed items. */
  #content = new THREE.Group();
  /** Of what is shown. */
  #box: THREE.Box3 | null = null;
  /** The model of `load`. */
  #model: Model | null = null;
  /** The models of `show`, by their file, so moving an item reads nothing again. */
  #models = new Map<ArrayBuffer, Model>();
  /** The items of `show`, by key. */
  #placed = new Map<string, Placed>();
  /** Why a file can't be shown with a design's or a file's limits, so it is neither read nor told about again. */
  #refused = { design: new WeakMap<ArrayBuffer, EngineError>(), file: new WeakMap<ArrayBuffer, EngineError>() };
  /** Counts `load`, `show` and `dispose`: a `show` that waited for a frame gives way to any that came after it. */
  #changes = 0;
  /** The newest `show`, which a `show` that gave way to it answers with. */
  #lastShow: Promise<Shown> | null = null;
  #grid: THREE.LineSegments<THREE.BufferGeometry, THREE.LineBasicMaterial> | null = null;
  #frame = 0;
  #listeners = new AbortController();
  /** Where the camera looked from when the user began to move it. */
  #before = new THREE.Vector3();

  /** Throws if this computer can't draw in 3D. */
  constructor(canvas: HTMLCanvasElement) {
    this.#canvas = canvas;
    this.#renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
    this.#camera.up.set(0, 0, 1); // before the controls, which read it only once
    this.#camera.position.copy(FIRST_DIRECTION);
    addLights(this.#scene, this.#camera);
    this.#scene.add(this.#content);

    this.#controls = new OrbitControls(this.#camera, canvas);
    this.#controls.zoomToCursor = true;
    this.#controls.keyRotateSpeed = 12;
    this.#controls.keyPanSpeed = 20;
    this.#controls.listenToKeyEvents(canvas);
    this.#controls.addEventListener("change", this.#redraw);
    this.#controls.addEventListener("start", this.#startMoving);
    this.#controls.addEventListener("end", this.#endMoving);

    const { signal } = this.#listeners;
    canvas.addEventListener("dblclick", this.#homeBeside, { signal });
    canvas.addEventListener("keydown", this.#zoomWithKeys, { signal });
    canvas.addEventListener("webglcontextlost", () => this.onLost(true), { signal });
    canvas.addEventListener(
      "webglcontextrestored",
      () => {
        this.onLost(false);
        this.#useTheme(); // the background colour is lost as well
      },
      { signal },
    );
    this.#darkTheme.addEventListener("change", this.#useTheme, { signal });
    this.#useTheme();
    // Drawing at once keeps the view from flashing while the window changes its size.
    this.#size = new ResizeObserver(this.#draw);
    this.#size.observe(canvas);
  }

  /**
   * Replaces what is shown with this model and returns its box in mm with Z up. The first model is fitted to the
   * view; later ones keep the camera, unless their size is quite another. If the file is broken or too big, the old model stays and
   * this rejects with an `EngineError`.
   */
  async load(glb: ArrayBuffer): Promise<THREE.Box3> {
    this.#changes++;
    this.#lastShow = null;
    const model = readModel(glb);
    this.#removeItems();
    this.#removeModel();
    this.#model = model;
    this.#content.add(model.object);
    this.#useBox(model.box.clone());
    return model.box.clone();
  }

  /**
   * Shows these items, each at its place, instead of what was shown. A model is read once for its file,
   * so moving an item only moves it. The view is fitted as by `load`: the first time, and when the whole
   * box becomes quite another size. An item whose model is broken or too big is left out and named in
   * `refused`; an imported file may be larger than a design.
   *
   * Reading a big model takes seconds in which the page can't draw, so a frame is drawn first: the screen
   * can say that something is on its way. If another `show` or `load` comes meanwhile, this one changes
   * nothing and answers as the newest `show` does.
   */
  show(items: ViewItem[]): Promise<Shown> {
    const change = ++this.#changes;
    const shown = this.#show(items, change);
    this.#lastShow = shown;
    return shown;
  }

  async #show(items: ViewItem[], change: number): Promise<Shown> {
    const refusals = ({ isFile }: ViewItem) => this.#refused[isFile ? "file" : "design"];
    const isNew = (item: ViewItem) => !this.#models.has(item.glb) && !refusals(item).has(item.glb);
    if (items.some(isNew)) {
      await new Promise((drawn) => requestAnimationFrame(() => setTimeout(drawn)));
      if (change !== this.#changes) return this.#lastShow ?? { box: this.#box?.clone() ?? null, boxes: {}, refused: {} };
    }
    const refused: Record<string, EngineError> = {};
    const models = new Map<ArrayBuffer, Model>();
    for (const item of items) {
      const { glb, isFile } = item;
      if (models.has(glb) || refusals(item).has(glb)) continue;
      try {
        models.set(glb, this.#models.get(glb) ?? readModel(glb, isFile ? FILE_LIMITS : DESIGN_LIMITS));
      } catch (error) {
        refusals(item).set(glb, error as EngineError);
      }
    }
    this.#removeModel();
    const placed = new Map<string, Placed>();
    const boxes: Record<string, THREE.Box3> = {};
    for (const item of items) {
      const { key, glb, at, turn } = item;
      const model = models.get(glb);
      if (!model) refused[key] = refusals(item).get(glb)!;
      if (!model || placed.has(key)) continue;
      let shown = this.#placed.get(key);
      if (shown?.glb !== glb) {
        const object = model.object.clone(); // shares the geometry
        object.matrixAutoUpdate = false;
        this.#content.add(object);
        shown = { glb, object, place: "", box: new THREE.Box3() };
      }
      const place = JSON.stringify([at, turn]);
      if (shown.place !== place) {
        shown.object.matrix.copy(placement(at, turn));
        shown.object.matrixWorldNeedsUpdate = true;
        shown.box = placedBox(model, shown.object.matrix, turn);
        shown.place = place;
      }
      placed.set(key, shown);
      boxes[key] = shown.box.clone();
    }
    for (const [key, shown] of this.#placed) if (placed.get(key) !== shown) this.#content.remove(shown.object);
    for (const [glb, model] of this.#models) if (!models.has(glb)) model.dispose();
    this.#models = models;
    this.#placed = placed;
    const all = Object.values(boxes).reduce<THREE.Box3 | null>((sum, box) => (sum ?? new THREE.Box3()).union(box), null);
    this.#useBox(all);
    return { box: all?.clone() ?? null, boxes, refused };
  }

  /** What is shown now has this box: the grid goes under it, and the view is fitted if it is quite another size. */
  #useBox(box: THREE.Box3 | null): void {
    const before = this.#box;
    this.#box = box;
    if (box && before?.equals(box) && this.#grid) return this.#redraw();
    this.#removeGrid();
    if (!box) return this.#redraw();
    const size = diagonal(box);
    this.#grid = gridBelow(box);
    this.#scene.add(this.#grid);
    this.#useTheme(); // colours the new grid, and draws
    this.#controls.minDistance = size / 40;
    this.#controls.maxDistance = size * 15;
    const growth = before ? size / diagonal(before) : Infinity;
    if (growth > OTHER_SIZE || growth < 1 / OTHER_SIZE) this.#fit(this.#direction());
  }

  /** Turns back to the first view and moves the camera so that the whole model is visible. */
  fit(): void {
    this.#fit(FIRST_DIRECTION);
  }

  /** For an item that was just added: if it isn't wholly in view, moves back so that all is, looking the same way. */
  reveal(key: string): void {
    const box = this.#placed.get(key)?.box;
    if (box && !this.#sees(box)) this.#fit(this.#direction());
  }

  #sees({ min, max }: THREE.Box3): boolean {
    this.#resize();
    this.#camera.updateMatrixWorld();
    const corners = [min.x, max.x].flatMap((x) => [min.y, max.y].flatMap((y) => [min.z, max.z].map((z) => new THREE.Vector3(x, y, z))));
    return corners.every((corner) => {
      const isBehind = corner.clone().applyMatrix4(this.#camera.matrixWorldInverse).z >= 0;
      const { x, y } = corner.project(this.#camera);
      return !isBehind && Math.abs(x) <= 1 && Math.abs(y) <= 1;
    });
  }

  /** From the model towards the camera. */
  #direction(): THREE.Vector3 {
    return this.#camera.position.clone().sub(this.#controls.target).normalize();
  }

  /** Looks from this direction so that the whole model is visible. */
  #fit(direction: THREE.Vector3): void {
    const box = this.#box;
    if (!box) return;
    this.#resize();
    const camera = this.#camera;
    const target = box.getCenter(new THREE.Vector3());
    const back = direction.clone();
    // The size of the model as seen from this direction.
    camera.position.copy(target).add(back);
    camera.lookAt(target);
    camera.updateMatrixWorld();
    const seen = box.clone().applyMatrix4(camera.matrixWorldInverse);
    const slope = Math.tan(THREE.MathUtils.degToRad(FIELD_OF_VIEW / 2));
    const halfHeight = Math.max((seen.max.y - seen.min.y) / 2, (seen.max.x - seen.min.x) / 2 / camera.aspect);
    const distance = (halfHeight * MARGIN) / slope + (seen.max.z - seen.min.z) / 2;
    camera.position.copy(target).addScaledVector(back, distance);
    this.#controls.target.copy(target);
    this.#controls.update();
    this.#redraw();
  }

  /** Frees everything. The canvas can't be used again. */
  dispose(): void {
    this.#changes++;
    this.#lastShow = null;
    cancelAnimationFrame(this.#frame);
    this.#listeners.abort();
    this.#size.disconnect();
    this.#controls.removeEventListener("change", this.#redraw);
    this.#controls.removeEventListener("start", this.#startMoving);
    this.#controls.removeEventListener("end", this.#endMoving);
    this.#controls.dispose();
    this.#removeItems();
    this.#removeModel();
    this.#removeGrid();
    this.#renderer.dispose();
    this.#renderer.forceContextLoss();
  }

  #removeModel(): void {
    if (this.#model) this.#content.remove(this.#model.object);
    this.#model?.dispose();
    this.#model = null;
  }

  #removeItems(): void {
    for (const { object } of this.#placed.values()) this.#content.remove(object);
    for (const model of this.#models.values()) model.dispose();
    this.#placed.clear();
    this.#models.clear();
  }

  #removeGrid(): void {
    if (this.#grid) this.#scene.remove(this.#grid);
    this.#grid?.geometry.dispose();
    this.#grid?.material.dispose();
    this.#grid = null;
  }

  #useTheme = (): void => {
    const theme = this.#darkTheme.matches ? THEMES.dark : THEMES.light;
    this.#renderer.setClearColor(theme.background);
    this.#grid?.material.color.set(theme.grid);
    this.#redraw();
  };

  #startMoving = (): void => {
    this.#before.copy(this.#direction());
  };

  /** Moving and zooming keep the direction. */
  #endMoving = (): void => {
    if (this.#direction().angleTo(this.#before) > THREE.MathUtils.degToRad(1)) this.onTurned();
  };

  /** Only beside the model, so that a double click on a part stays free for later. */
  #homeBeside = (event: MouseEvent): void => {
    if (!this.#box) return;
    const { left, top, width, height } = this.#canvas.getBoundingClientRect();
    const point = new THREE.Vector2(((event.clientX - left) / width) * 2 - 1, -((event.clientY - top) / height) * 2 + 1);
    const ray = new THREE.Raycaster();
    ray.setFromCamera(point, this.#camera);
    if (ray.intersectObject(this.#content, true).length === 0) this.fit();
  };

  #zoomWithKeys = (event: KeyboardEvent): void => {
    const factor = { "+": 0.8, "=": 0.8, "-": 1.25 }[event.key];
    if (!factor || event.ctrlKey || event.metaKey) return;
    const { target } = this.#controls;
    this.#camera.position.sub(target).multiplyScalar(factor).add(target);
    this.#controls.update();
  };

  /** Draws before the next frame is shown, however often it is called until then. */
  #redraw = (): void => {
    this.#frame ||= requestAnimationFrame(this.#draw);
  };

  #draw = (): void => {
    cancelAnimationFrame(this.#frame);
    this.#frame = 0;
    if (!this.#resize()) return;
    const box = this.#box;
    if (box) {
      // The depth of a drawing has limited precision, so it spans only the model and its grid.
      const eye = this.#camera.position;
      const reach = box.getSize(new THREE.Vector3()).length() * 6;
      this.#camera.near = eye.distanceTo(this.#controls.target) / 100;
      this.#camera.far = eye.distanceTo(box.getCenter(new THREE.Vector3())) + reach;
      this.#camera.updateProjectionMatrix();
    }
    this.#renderer.render(this.#scene, this.#camera);
  };

  /** Gives the drawing the size of the canvas on the page. Returns whether it has one. */
  #resize(): boolean {
    const { clientWidth: width, clientHeight: height } = this.#canvas;
    if (width === 0 || height === 0) return false;
    const ratio = Math.min(devicePixelRatio, 2); // more can't be seen and costs time
    const size = this.#renderer.getSize(new THREE.Vector2());
    if (size.x !== width || size.y !== height || this.#renderer.getPixelRatio() !== ratio) {
      this.#renderer.setPixelRatio(ratio);
      this.#renderer.setSize(width, height, false);
      this.#camera.aspect = width / height;
      this.#camera.updateProjectionMatrix();
    }
    return true;
  }
}

const diagonal = (box: THREE.Box3) => box.getSize(new THREE.Vector3()).length();

/**
 * The box of a model at its place. Turned by quarter turns only, its own box's corners give it exactly;
 * otherwise each corner of its faces is placed, as a box of the box would be too large.
 */
function placedBox(model: Model, matrix: THREE.Matrix4, turn: Vec3): THREE.Box3 {
  if (turn.every((degrees) => degrees % 90 === 0)) return model.box.clone().applyMatrix4(matrix);
  const box = new THREE.Box3();
  const corner = new THREE.Vector3();
  const { position } = model.faces.attributes;
  for (let i = 0; i < position.count; i++) box.expandByPoint(corner.fromBufferAttribute(position, i).applyMatrix4(matrix));
  return box;
}

/** A faint grid on the ground below the model that fades out, with cells of 1, 2 or 5 x 10ⁿ mm. */
function gridBelow(box: THREE.Box3) {
  const size = box.getSize(new THREE.Vector3());
  const center = box.getCenter(new THREE.Vector3());
  const wanted = (Math.max(size.x, size.y, size.z) * 3.5) / GRID_CELLS;
  const power = 10 ** Math.floor(Math.log10(wanted));
  const cell = power * ([1, 2, 5].find((step) => step * power >= wanted) ?? 10);
  const half = GRID_CELLS / 2;
  const [x0, y0] = [center.x, center.y].map((value) => Math.round(value / cell) * cell);
  const z = box.min.z - size.length() / 1000; // just below, so that it doesn't flicker with the part

  const positions: number[] = [];
  const colours: number[] = [];
  const add = (i: number, j: number) => {
    positions.push(x0 + i * cell, y0 + j * cell, z);
    colours.push(1, 1, 1, 0.5 * Math.max(0, 1 - Math.hypot(i, j) / half) ** 1.5);
  };
  for (let i = -half; i <= half; i++) {
    for (let j = -half; j < half; j++) {
      add(i, j);
      add(i, j + 1);
      add(j, i);
      add(j + 1, i);
    }
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  geometry.setAttribute("color", new THREE.Float32BufferAttribute(colours, 4));
  const material = new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, depthWrite: false });
  return new THREE.LineSegments(geometry, material);
}
