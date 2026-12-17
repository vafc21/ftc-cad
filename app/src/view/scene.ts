/** What the 3D view and the pictures for the AI share: the model and its lights. */
import * as THREE from "three";
import { LineMaterial } from "three/addons/lines/LineMaterial.js";
import { LineSegments2 } from "three/addons/lines/LineSegments2.js";
import { LineSegmentsGeometry } from "three/addons/lines/LineSegmentsGeometry.js";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";
import type { EngineError } from "../lib/engine";
import { type Part, TOO_BIG, readGlb } from "./glb";

const BROKEN: EngineError = { kind: "view", message: "The 3D view can't show this model.", line: null };
const EMPTY: EngineError = { kind: "empty", message: "This model has no solid parts to show.", line: null };

/** For parts that have no colour of their own. */
const PART_COLOUR = new THREE.Color("#b3bcc6");
/** Darker colours are drawn this light (0 to 1), because on pure black no light makes a shape. */
const DARKEST = 0.27;
const DARK_EDGE = "#161b21";
const LIGHT_EDGE = "#aab4bf";
const EDGE_WIDTH = 1.5;
/** Only corners sharper than this get a line. The engine makes round walls of steps up to 17°. */
const EDGE_ANGLE = 25;
/**
 * Triangles that don't touch each other have three lines each, which takes long to draw. Honest
 * models have about one line for two triangles: 279,000 for 1,500 socket head screws.
 */
const MAX_LINES = 500_000;
/** In mm. The camera can't look at less. */
const SMALLEST_MODEL = 0.001;

/** A model that is ready to draw, in mm with Z up. */
export interface Model {
  object: THREE.Object3D;
  box: THREE.Box3;
  dispose(): void;
}

/** Reads a model file. Throws an `EngineError` if it is broken, empty or too big. */
export function readModel(glb: ArrayBuffer): Model {
  try {
    return build(readGlb(glb));
  } catch (error) {
    if (error === TOO_BIG || error === EMPTY) throw error;
    console.error(error);
    throw BROKEN;
  }
}

/** Puts all parts in one mesh and all edges in one or two, because each one costs time to draw. */
function build(parts: Part[]): Model {
  if (parts.length === 0) throw EMPTY;
  let lines = 0;
  const edges = { [DARK_EDGE]: [] as number[], [LIGHT_EDGE]: [] as number[] };
  const solids = parts.map((part) => {
    const solid = merge(part.faces);
    const { h, s, l } = (part.colour ?? PART_COLOUR).getHSL({ h: 0, s: 0, l: 0 }, THREE.SRGBColorSpace);
    const colour = new THREE.Color().setHSL(h, s, Math.max(l, DARKEST), THREE.SRGBColorSpace);
    const count = solid.attributes.position.count;
    const colours = new Float32Array(3 * count);
    for (let i = 0; i < count; i++) colour.toArray(colours, 3 * i);
    solid.setAttribute("color", new THREE.BufferAttribute(colours, 3));
    const list = edges[l <= DARKEST ? LIGHT_EDGE : DARK_EDGE];
    const { array, count: ends } = new THREE.EdgesGeometry(solid, EDGE_ANGLE).attributes.position;
    lines += ends / 2;
    if (lines > MAX_LINES) throw TOO_BIG;
    for (const value of array) list.push(value);
    return solid;
  });

  const geometry = merge(solids);
  geometry.computeBoundingBox();
  const box = geometry.boundingBox!;
  const size = box.getSize(new THREE.Vector3()).length();
  if (!(size >= SMALLEST_MODEL && size < Infinity)) throw new Error(`The size of the model is ${size} mm.`);
  // The offset moves the faces back a little, so that edges are drawn in front of them.
  const material = new THREE.MeshLambertMaterial({
    vertexColors: true,
    polygonOffset: true,
    polygonOffsetFactor: 1,
    polygonOffsetUnits: 1,
  });
  const object = new THREE.Group().add(new THREE.Mesh(geometry, material));
  const used: { dispose(): void }[] = [geometry, material];
  for (const [color, positions] of Object.entries(edges)) {
    if (positions.length === 0) continue;
    const lines = new LineSegmentsGeometry().setPositions(positions);
    const lineMaterial = new LineMaterial({ color, linewidth: EDGE_WIDTH });
    object.add(new LineSegments2(lines, lineMaterial));
    used.push(lines, lineMaterial);
  }
  return { object, box, dispose: () => used.forEach((item) => item.dispose()) };
}

function merge(geometries: THREE.BufferGeometry[]): THREE.BufferGeometry {
  const merged = mergeGeometries(geometries);
  if (!merged) throw new Error("The faces of the model don't belong together.");
  return merged;
}

/** Light from above and from over the viewer's left shoulder, so that no visible side is black. */
export function addLights(scene: THREE.Scene, camera: THREE.Camera): void {
  const sky = new THREE.HemisphereLight("#ffffff", "#7d858f", 1.7);
  sky.position.set(0, 0, 1);
  const lamp = new THREE.DirectionalLight("#ffffff", 1.9);
  lamp.position.set(-0.5, 0.7, 1);
  lamp.target.position.set(0, 0, 0);
  camera.add(lamp, lamp.target); // both move with the camera
  scene.add(camera, sky);
}
