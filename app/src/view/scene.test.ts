import * as THREE from "three";
import { LineSegments2 } from "three/addons/lines/LineSegments2.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";
import { afterEach, expect, test, vi } from "vitest";
import { BROKEN, TOO_BIG, changed, copies, inRows, plateGlb } from "../testing";
import { findEdges } from "./edges";
import { readGlb } from "./glb";
import { readModel } from "./scene";

const FIXTURES = import.meta.glob<string>("./fixtures/*.glb", { query: "?url", import: "default", eager: true });
const fixture = async (name: string) => (await fetch(FIXTURES[`./fixtures/${name}.glb`])).arrayBuffer();

afterEach(() => void vi.restoreAllMocks());

/** Each triangle of a mesh as text: its corners in hundredths of a mm, from the lowest one on. */
function trianglesOf({ index, attributes: { position } }: THREE.BufferGeometry): string[] {
  const corner = (i: number) =>
    [position.getX(i), position.getY(i), position.getZ(i)].map((mm) => Math.round(mm * 100) + 0).join(" ");
  return Array.from({ length: index!.count / 3 }, (_, i) => {
    const corners = [0, 1, 2].map((k) => corner(index!.getX(3 * i + k)));
    const first = corners.indexOf([...corners].sort()[0]);
    return [...corners.slice(first), ...corners.slice(0, first)].join(", ");
  });
}

/** What is drawn of the model file: its faces, and the number of its edge lines. */
function drawn(glb: ArrayBuffer) {
  const model = readModel(glb);
  let [triangles, lines] = [[] as string[], 0];
  model.object.traverse((object) => {
    if (object instanceof LineSegments2) lines += object.geometry.instanceCount;
    else if (object instanceof THREE.Mesh) triangles = trianglesOf(object.geometry);
  });
  model.dispose();
  return { triangles: triangles.sort(), lines };
}

test.for(["plate", "nested", "loose-line", "loose-points", "loose-mixed"])(
  "the faces of %s are those that three.js's own loader reads",
  async (name) => {
    const glb = await fixture(name);
    const { scene } = await new GLTFLoader().parseAsync(glb, "");
    scene.applyMatrix4(new THREE.Matrix4().makeRotationX(Math.PI / 2).scale(new THREE.Vector3(1000, 1000, 1000)));
    scene.updateMatrixWorld(true);
    const expected: string[] = [];
    scene.traverse((object) => {
      if (object instanceof THREE.Mesh) expected.push(...trianglesOf(object.geometry.clone().applyMatrix4(object.matrixWorld)));
    });
    expect(expected.length).toBeGreaterThan(20);
    expect(drawn(glb).triangles).toEqual(expected.sort());
  },
);

test("a model without faces says that there is nothing to show", async () => {
  const loose = await fixture("only-loose");
  const empty = changed(loose, (gltf) => (gltf.scenes[0].nodes = []));
  const message = "This model has no solid parts to show.";
  for (const glb of [loose, empty]) {
    expect(() => readModel(glb)).toThrow(expect.objectContaining({ kind: "empty", message, line: null }));
  }
});

test("loose lines and points count as pieces", async () => {
  const glb = changed(await fixture("loose-mixed"), ({ meshes: [{ primitives }] }) => {
    const line = primitives.find(({ mode }: { mode: number }) => mode === 1);
    for (let i = 0; i < 100_000; i++) primitives.push(line);
  });
  expect(() => readModel(glb)).toThrow(expect.objectContaining(TOO_BIG));
});

test("a face with half a triangle is refused", async () => {
  vi.spyOn(console, "error").mockReturnValue();
  const glb = changed(await plateGlb(), ({ accessors, meshes }) => {
    accessors[meshes[0].primitives[0].indices].count = 5;
  });
  expect(() => readModel(glb)).toThrow(expect.objectContaining(BROKEN));
});

/** A small file with triangles between random corners, which hardly ever share an edge. */
function randomTriangles(glb: ArrayBuffer, { faces, parts }: { faces: number; parts: number }): ArrayBuffer {
  const [corners, perFace] = [3000, 1000];
  let seed = 1;
  const random = () => (seed = (seed * 48271) % 2147483647) / 2147483647;
  const positions = Float32Array.from({ length: 3 * (corners + faces) }, () => random() / 10);
  const indices = Uint16Array.from({ length: 3 * perFace }, () => random() * corners);
  const more = new Uint8Array(positions.byteLength + indices.byteLength);
  more.set(new Uint8Array(positions.buffer));
  more.set(new Uint8Array(indices.buffer), positions.byteLength);
  const change = ({ accessors, bufferViews, buffers, meshes }: any) => {
    const [view, start] = [bufferViews.length, buffers[0].byteLength];
    bufferViews.push({ buffer: 0, byteOffset: start }, { buffer: 0, byteOffset: start + positions.byteLength });
    const index = accessors.push({ bufferView: view + 1, componentType: 5123, count: 3 * perFace }) - 1;
    // Each face begins at the next corner of the same list, so all its triangles are different.
    meshes[0].primitives = Array.from({ length: faces }, (_, i) => {
      const position = accessors.push({ bufferView: view, byteOffset: 12 * i, componentType: 5126, count: corners }) - 1;
      return { attributes: { POSITION: position, NORMAL: position }, indices: index };
    });
  };
  return copies(changed(glb, change, { more }), parts - 1, inRows);
}

test.for([
  { faces: 1, parts: 999 },
  { faces: 999, parts: 1 },
])("a small file can't ask for endless lines: $faces faces in $parts parts", { timeout: 60_000 }, async (shape) => {
  const glb = randomTriangles(await plateGlb(), shape); // 999,000 triangles with 3 million lines
  expect(glb.byteLength).toBeLessThan(300_000);
  expect(() => readModel(glb)).toThrow(expect.objectContaining(TOO_BIG));
});

test("the search for lines stops at the limit, not at the end of the part", () => {
  const part = new THREE.BoxGeometry(1, 1, 1, 100, 100, 100).toNonIndexed(); // 120,000 triangles
  const { position } = part.attributes;
  for (let i = 0; i < position.count; i++) position.setX(i, i); // now none of them touch
  part.setIndex(Array.from({ length: position.count }, (_, i) => i));
  const reads = [vi.spyOn(part.index!, "getX"), vi.spyOn(position, "getX")];
  expect(() => findEdges(part, 3000)).toThrow(expect.objectContaining(TOO_BIG));
  for (const read of reads) expect(read.mock.calls.length).toBeLessThan(10_000); // for 1,001 triangles
});

test.for(["plate", "nested", "loose-line", "loose-points", "loose-mixed"])(
  "the lines of %s are those that three.js finds",
  async (name) => {
    for (const { faces } of readGlb(await fixture(name))) {
      const part = mergeGeometries(faces);
      expect(findEdges(part, 1000)).toEqual([...new THREE.EdgesGeometry(part, 25).attributes.position.array]);
    }
  },
);

test("surfaces that end, cross or touch get the lines that three.js finds", () => {
  const shapes = [
    new THREE.PlaneGeometry(10, 10, 4, 4),
    new THREE.TorusKnotGeometry(10, 3, 64, 8),
    new THREE.ConeGeometry(5, 10, 9, 2, true),
    // The same faces three times, and the other way round: more than two triangles at each edge.
    mergeGeometries([1, 1, -1, 1].map((x) => new THREE.BoxGeometry(4, 5, 6).scale(x, 1, 1))),
    // Triangles without an area, and corners closer than the precision.
    new THREE.BoxGeometry(4, 0, 6, 3, 3, 3),
    new THREE.SphereGeometry(0.0003, 12, 8),
  ];
  for (const shape of shapes) {
    expect(findEdges(shape, 10_000)).toEqual([...new THREE.EdgesGeometry(shape, 25).attributes.position.array]);
  }
});

test("honest models get all their lines", { timeout: 60_000 }, async () => {
  const plate = await plateGlb();
  const { lines } = drawn(plate);
  expect(lines).toBeGreaterThan(100);
  // As many as two designs with 1,500 socket head screws, less a few.
  const parts = Math.floor(490_000 / lines);
  expect(drawn(copies(plate, parts - 1, inRows)).lines).toBe(parts * lines);
});

test("a long description is refused before it is read", async () => {
  const plate = await plateGlb();
  const parse = vi.spyOn(JSON, "parse");
  const long = new Uint8Array(30_000_000);
  long.set(new Uint8Array(plate));
  new DataView(long.buffer).setUint32(12, long.length - 20, true);
  expect(() => readModel(long.buffer)).toThrow(expect.objectContaining(TOO_BIG));
  expect(parse).not.toHaveBeenCalled();
});
