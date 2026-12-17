import * as THREE from "three";
import { LineSegments2 } from "three/addons/lines/LineSegments2.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { afterEach, expect, test, vi } from "vitest";
import { BROKEN, TOO_BIG, changed, copies, inRows, plateGlb } from "../testing";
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

/** A model of triangles that don't touch each other, made from one small list of corners. */
function looseTriangles(glb: ArrayBuffer, perPart: number, parts: number): ArrayBuffer {
  return copies(
    changed(glb, (gltf) => {
      const { accessors, bufferViews, meshes } = gltf;
      // Reads other numbers of the file as corners. All of them lie apart from each other.
      const position = accessors.push({ bufferView: 0, componentType: 5126, count: 3 * perPart, type: "VEC3" }) - 1;
      bufferViews[0] = { buffer: 0, byteOffset: 0 };
      const indices = accessors.push({ bufferView: 4, componentType: 5123, count: 3 * perPart, type: "SCALAR" }) - 1;
      bufferViews[4] = { buffer: 0, byteOffset: gltf.buffers[0].byteLength };
      gltf.buffers[0].byteLength += 6 * perPart;
      meshes[0].primitives = [{ attributes: { POSITION: position }, indices }];
    }, { more: Uint16Array.from({ length: 3 * perPart }, (_, i) => i) }),
    parts - 1,
    inRows,
  );
}

test("a small file can't ask for endless lines", { timeout: 60_000 }, async () => {
  const glb = looseTriangles(await plateGlb(), 300, 3000); // 900,000 triangles with 2.7 million lines
  expect(glb.byteLength).toBeLessThan(300_000);
  const start = performance.now();
  expect(() => readModel(glb)).toThrow(expect.objectContaining(TOO_BIG));
  expect(performance.now() - start).toBeLessThan(2000);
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
