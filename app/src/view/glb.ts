/**
 * Reads the engine's model files: one mesh for each part, with one primitive for each face. Loose
 * edges and points of a design are primitives as well. They are not drawn.
 *
 * An AI-written design can write its file itself, and a few bytes can ask for endless work: one
 * mesh can be used a million times. So the work is counted before it begins, and only what the
 * engine writes is read. (The general loader of three.js also does work that can't be counted from
 * outside. For example, it copies the name of a mesh for each of its faces.)
 */
import * as THREE from "three";
import type { EngineError } from "../lib/engine";

export const TOO_BIG: EngineError = { kind: "too_big", message: "This model is too big to show.", line: null };

/** What a model may have in all, where a part that is used twice counts twice. */
export interface Limits {
  triangles: number;
  /** Faces, loose edges and points, and nodes. Each one costs time, however small it is. */
  pieces: number;
  /** The text that describes the model. */
  jsonBytes: number;
  /**
   * Lines drawn at sharp corners (scene.ts). Triangles that don't touch each other have three lines each,
   * which takes long to draw; honest models have about one line for two triangles.
   */
  lines: number;
}

/**
 * For designs, which an AI writes. A design with 1,500 socket head screws has 534,000 triangles,
 * 19,500 pieces and 279,000 lines. The engine writes about 500 bytes of JSON for each new face, and 80 for one that it
 * can repeat. So 24 MiB is enough for 48,000 different faces, or for all the pieces if most of them
 * are repeated, as screws are. 5,000 boxes of different sizes need 17 MB.
 */
export const DESIGN_LIMITS: Limits = { triangles: 1_000_000, pieces: 100_000, jsonBytes: 24 * 1024 * 1024, lines: 500_000 };

/**
 * For imported STEP files, whose model the engine made from a whole robot: the team's robot has 5.0
 * million triangles where they are placed, 31 MB of JSON and 2.0 million lines.
 */
export const FILE_LIMITS: Limits = {
  triangles: 8_000_000,
  pieces: 1_000_000,
  jsonBytes: 128 * 1024 * 1024,
  lines: 4_000_000,
};

/** The engine's files are in metres with Y up. The app uses millimetres with Z up. */
const TO_MM_Z_UP = new THREE.Matrix4().makeRotationX(Math.PI / 2).scale(new THREE.Vector3(1000, 1000, 1000));

/** Has at least one face. */
export interface Part {
  /** `null` if the design gave it no colour. */
  colour: THREE.Color | null;
  /** In mm with Z up. Each has positions, normals and an index. */
  faces: THREE.BufferGeometry[];
}

/** The fields of a glTF file that are read here. */
interface Gltf {
  scenes: { nodes: number[] }[];
  nodes: {
    mesh?: number;
    children?: number[];
    matrix?: number[];
    translation?: [number, number, number];
    rotation?: [number, number, number, number];
    scale?: [number, number, number];
  }[];
  meshes: { primitives: Primitive[] }[];
  materials?: { pbrMetallicRoughness?: { baseColorFactor?: number[] } }[];
  accessors: { bufferView: number; byteOffset?: number; componentType: number; count: number; min?: number[]; max?: number[] }[];
  bufferViews: { buffer: number; byteOffset?: number; byteStride?: number }[];
}

interface Primitive {
  attributes: { POSITION: number; NORMAL?: number };
  indices: number;
  material?: number;
  /** What the index means: 4 is triangles, 1 is lines, and 0 is points. */
  mode?: number;
}

const isFace = ({ mode = 4 }: Primitive) => mode === 4;

const NUMBER_TYPES = { 5121: Uint8Array, 5123: Uint16Array, 5125: Uint32Array, 5126: Float32Array };
const FLOAT = 5126;

/**
 * The model's description, and where its numbers start. After a header of 12 bytes the file has two chunks: the
 * description as JSON, and the numbers. Each begins with its length and its kind.
 */
function describe(glb: ArrayBuffer, limits: Limits): { gltf: Gltf; numbersStart: number } {
  const jsonBytes = new DataView(glb).getUint32(12, true);
  if (jsonBytes > limits.jsonBytes) throw TOO_BIG;
  const gltf: Gltf = JSON.parse(new TextDecoder().decode(new Uint8Array(glb, 20, jsonBytes)));
  return { gltf, numbersStart: 20 + jsonBytes + 8 };
}

/**
 * The box around a model in mm with Z up, from its description alone: each face's smallest and largest numbers stand
 * there, so nothing else of a big file is read. `null` if it doesn't say, or can't be read.
 */
export function boxOf(glb: ArrayBuffer, limits: Limits = FILE_LIMITS): THREE.Box3 | null {
  try {
    const { gltf } = describe(glb, limits);
    const boxes = new Map<number, THREE.Box3>();
    const all = new THREE.Box3();
    for (const { mesh, place } of usedMeshes(gltf, limits)) {
      let box = boxes.get(mesh);
      if (!box) {
        box = new THREE.Box3();
        for (const { attributes } of gltf.meshes[mesh].primitives.filter(isFace)) {
          const { min, max } = gltf.accessors[attributes.POSITION];
          if (!isCorner(min) || !isCorner(max)) return null;
          box.expandByPoint(new THREE.Vector3(...min)).expandByPoint(new THREE.Vector3(...max));
        }
        boxes.set(mesh, box);
      }
      all.union(box.clone().applyMatrix4(place));
    }
    return all.isEmpty() ? null : all;
  } catch {
    return null; // the 3D view says what is wrong with it
  }
}

const isCorner = (values: unknown): values is [number, number, number] =>
  Array.isArray(values) && values.length === 3 && values.every(Number.isFinite);

/** Throws `TOO_BIG`, or any other error if the file is broken. */
export function readGlb(glb: ArrayBuffer, limits: Limits = DESIGN_LIMITS): Part[] {
  const { gltf, numbersStart } = describe(glb, limits);

  /** The numbers of an accessor, `size` for each item. */
  function numbers(index: number, size: number) {
    const { bufferView, byteOffset = 0, componentType, count } = gltf.accessors[index];
    const view = gltf.bufferViews[bufferView];
    const type = NUMBER_TYPES[componentType as keyof typeof NUMBER_TYPES];
    const itemBytes = size * type.BYTES_PER_ELEMENT;
    if (view.buffer !== 0) throw new Error("The model refers to another file.");
    if ((componentType === FLOAT) !== (size === 3) || (view.byteStride ?? itemBytes) !== itemBytes) {
      throw new Error("The numbers of the model have an unknown form.");
    }
    const start = numbersStart + (view.byteOffset ?? 0) + byteOffset;
    const array = new type(glb.slice(start, start + count * itemBytes));
    if (array.length !== count * size) throw new Error("The file ends early.");
    return new THREE.BufferAttribute(array, size);
  }

  function readFace({ attributes, indices }: Primitive): THREE.BufferGeometry {
    const face = new THREE.BufferGeometry();
    face.setAttribute("position", numbers(attributes.POSITION, 3));
    face.setIndex(numbers(indices, 1));
    if (attributes.NORMAL === undefined) face.computeVertexNormals();
    else face.setAttribute("normal", numbers(attributes.NORMAL, 3));
    if (face.attributes.normal.count !== face.attributes.position.count) throw new Error("Normals are missing.");
    return face;
  }

  const meshes = new Map<number, Part>();
  return usedMeshes(gltf, limits).map(({ mesh, place }) => {
    let part = meshes.get(mesh);
    if (!part) {
      const faces = gltf.meshes[mesh].primitives.filter(isFace);
      part = { colour: colourOf(gltf, faces[0]), faces: faces.map(readFace) };
      meshes.set(mesh, part);
    }
    return { colour: part.colour, faces: part.faces.map((face) => face.clone().applyMatrix4(place)) };
  });
}

/** Each use of a mesh that has faces, with its place. Throws `TOO_BIG` before the costly work. */
function usedMeshes(gltf: Gltf, limits: Limits): { mesh: number; place: THREE.Matrix4 }[] {
  const faces = gltf.meshes.map(({ primitives }) => primitives.filter(isFace));
  const triangles = faces.map((list) => list.reduce((sum, face) => sum + trianglesOf(gltf, face), 0));
  const used = [];
  const seen = new Set<number>();
  const open = gltf.scenes.flatMap(({ nodes }) => nodes).map((index) => ({ index, parent: TO_MM_Z_UP }));
  let [allTriangles, pieces] = [0, open.length];
  for (let next = open.pop(); next; next = open.pop()) {
    const { index, parent } = next;
    if (seen.has(index)) throw new Error("A node of the model is used twice.");
    seen.add(index);
    const node = gltf.nodes[index];
    const place = parent.clone().multiply(placeOf(node));
    if (node.mesh !== undefined) {
      if (faces[node.mesh].length > 0) used.push({ mesh: node.mesh, place });
      allTriangles += triangles[node.mesh];
      pieces += gltf.meshes[node.mesh].primitives.length;
    }
    const children = node.children ?? [];
    pieces += children.length;
    if (allTriangles > limits.triangles || pieces > limits.pieces) throw TOO_BIG;
    for (const child of children) open.push({ index: child, parent: place });
  }
  return used;
}

/** The work for a face. Corners that no triangle uses cost time as well. */
function trianglesOf({ accessors }: Gltf, { attributes, indices }: Primitive): number {
  const counts = [accessors[indices].count, accessors[attributes.POSITION].count];
  if (!counts.every((count) => Number.isInteger(count) && count >= 0)) throw new Error("A count is not a number.");
  if (counts[0] % 3 !== 0) throw new Error("A face ends in the middle of a triangle.");
  return Math.max(...counts) / 3;
}

function placeOf({ matrix, translation, rotation, scale }: Gltf["nodes"][number]): THREE.Matrix4 {
  if (matrix) return new THREE.Matrix4().fromArray(matrix);
  return new THREE.Matrix4().compose(
    new THREE.Vector3(...(translation ?? [0, 0, 0])),
    new THREE.Quaternion(...(rotation ?? [0, 0, 0, 1])),
    new THREE.Vector3(...(scale ?? [1, 1, 1])),
  );
}

function colourOf({ materials }: Gltf, { material }: Primitive): THREE.Color | null {
  if (material === undefined) return null;
  const [red, green, blue] = materials?.[material].pbrMetallicRoughness?.baseColorFactor ?? [1, 1, 1];
  return new THREE.Color().setRGB(red, green, blue, THREE.LinearSRGBColorSpace);
}
