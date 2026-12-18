import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { type Model, addLights, readModel } from "./scene";

const THEMES = {
  light: { background: "#e8ebee", grid: "#8d98a3" },
  dark: { background: "#1c1f23", grid: "#707a85" },
};
/** Looks from the front right above. */
const FIRST_DIRECTION = new THREE.Vector3(0.55, -1, 0.8).normalize();
const FIELD_OF_VIEW = 30;
const MARGIN = 1.12;
/** A new model that is this many times larger or smaller than the one before is fitted to the view. */
const OTHER_SIZE = 2;
const GRID_CELLS = 24;

/**
 * Shows one model on a canvas: the left button turns, the right one (or Shift and the left one)
 * moves, the wheel zooms. A double click beside the model turns back to the first view. Draws only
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
  #model: Model | null = null;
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
   * Replaces the model and returns its box in mm with Z up. The first model is fitted to the
   * view; later ones keep the camera, unless their size is quite another. If the file is broken or too big, the old model stays and
   * this rejects with an `EngineError`.
   */
  async load(glb: ArrayBuffer): Promise<THREE.Box3> {
    const model = readModel(glb);
    const box = model.box.clone();
    const size = diagonal(box);
    const growth = this.#model ? size / diagonal(this.#model.box) : Infinity;
    this.#removeModel();
    this.#model = model;
    this.#grid = gridBelow(box);
    this.#scene.add(model.object, this.#grid);
    this.#useTheme(); // colours the new grid, and draws
    this.#controls.minDistance = size / 40;
    this.#controls.maxDistance = size * 15;
    if (growth > OTHER_SIZE || growth < 1 / OTHER_SIZE) this.#fit(this.#direction());
    return box;
  }

  /** Turns back to the first view and moves the camera so that the whole model is visible. */
  fit(): void {
    this.#fit(FIRST_DIRECTION);
  }

  /** From the model towards the camera. */
  #direction(): THREE.Vector3 {
    return this.#camera.position.clone().sub(this.#controls.target).normalize();
  }

  /** Looks from this direction so that the whole model is visible. */
  #fit(direction: THREE.Vector3): void {
    if (!this.#model) return;
    this.#resize();
    const { box } = this.#model;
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
    cancelAnimationFrame(this.#frame);
    this.#listeners.abort();
    this.#size.disconnect();
    this.#controls.removeEventListener("change", this.#redraw);
    this.#controls.removeEventListener("start", this.#startMoving);
    this.#controls.removeEventListener("end", this.#endMoving);
    this.#controls.dispose();
    this.#removeModel();
    this.#renderer.dispose();
    this.#renderer.forceContextLoss();
  }

  #removeModel(): void {
    if (this.#model) this.#scene.remove(this.#model.object);
    this.#model?.dispose();
    this.#model = null;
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
    if (!this.#model) return;
    const { left, top, width, height } = this.#canvas.getBoundingClientRect();
    const point = new THREE.Vector2(((event.clientX - left) / width) * 2 - 1, -((event.clientY - top) / height) * 2 + 1);
    const ray = new THREE.Raycaster();
    ray.setFromCamera(point, this.#camera);
    if (ray.intersectObject(this.#model.object, true).length === 0) this.fit();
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
    if (this.#model) {
      // The depth of a drawing has limited precision, so it spans only the model and its grid.
      const { box } = this.#model;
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
