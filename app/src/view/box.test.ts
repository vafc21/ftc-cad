import { expect, test } from "vitest";
import { changed, plateGlb } from "../testing";
import nestedUrl from "./fixtures/nested.glb?url";
import threePartsUrl from "./fixtures/three-parts.glb?url";
import { FILE_LIMITS, boxOf } from "./glb";
import { readModel } from "./scene";

const get = async (url: string) => (await fetch(url)).arrayBuffer();

test("the box from a model's description is the box of its faces", async () => {
  const plate = await plateGlb();
  const turned = changed(plate, (gltf) => {
    gltf.nodes[0].rotation = [0, 0, Math.SQRT1_2, Math.SQRT1_2]; // a quarter turn
    gltf.nodes[0].translation = [0.1, 0.02, 0]; // in metres
  });
  for (const glb of [plate, turned, await get(nestedUrl), await get(threePartsUrl)]) {
    const box = boxOf(glb)!;
    const real = readModel(glb, FILE_LIMITS).box;
    box.min.toArray().forEach((mm, i) => expect(mm).toBeCloseTo(real.min.toArray()[i], 2));
    box.max.toArray().forEach((mm, i) => expect(mm).toBeCloseTo(real.max.toArray()[i], 2));
  }
});

test("no face is read for it", async () => {
  const plate = await plateGlb();
  const length = new DataView(plate).getUint32(12, true);
  expect(boxOf(plate.slice(0, 20 + length))).not.toBeNull(); // the description alone
});

test("a model that doesn't tell its box, or can't be read, has none", async () => {
  const plate = await plateGlb();
  const silent = changed(plate, ({ accessors }) => accessors.forEach((accessor: any) => delete accessor.min));
  const odd = changed(plate, ({ accessors }) => accessors.forEach((accessor: any) => (accessor.max = ["a", 0, 0])));
  for (const glb of [silent, odd, new ArrayBuffer(4), new TextEncoder().encode("not a model, but long enough").buffer]) {
    expect(boxOf(glb)).toBeNull();
  }
});
