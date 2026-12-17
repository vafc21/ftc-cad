import { expect, test } from "vitest";
import { MODELS } from "../testingServer";
import { modelTable } from "./models";
import { toModels } from "./serverClient";

const models = toModels(MODELS);
const rows = (effort: "medium" | "high" | "max", from = models) =>
  modelTable(from, effort).rows.map(({ model, rank, score }) => [rank, model.label, score]);

test("Normal and Best are sorted by their own ranks", () => {
  expect(rows("high")).toEqual([
    ["New", "GPT-6.3 Astra", null],
    ["1", "GPT-6.2 Sol", "0.640"],
    ["2", "Claude Fable 5.2", "≈ 0.609"],
    ["3", "Claude Opus 5.5", "0.297"],
    ["4", "Claude Sonnet 5.5", "0.165"],
    ["5", "Claude Haiku 5.5", "0.112"],
    ["–", "GPT-6.1 Terra", null],
    ["–", "GPT-6 Luna", null],
  ]);
  expect(rows("max").map(([rank, label]) => [rank, label]).slice(0, 3)).toEqual([
    ["New", "GPT-6.3 Astra"],
    ["1", "Claude Fable 5.2"],
    ["2", "GPT-6.2 Sol"],
  ]);
  expect(modelTable(models, "high").note).toBe(
    "Scores from 0 to 1: BenchCAD, read 15 Dec 2026. Close scores are a tie.",
  );
});

test("Quick has no scores, and keeps the server's order", () => {
  const { hasRanks, note } = modelTable(models, "medium");
  expect(hasRanks).toBe(false);
  expect(note).toBe("There are no scores for Quick.");
  expect(rows("medium").map(([, label]) => label)).toEqual(models.map(({ label }) => label));
});

test("a server that knows no ranks gives a plain list", () => {
  const plain = toModels(MODELS.map(({ cli, id, label }) => ({ cli, id, label })));
  for (const effort of ["medium", "high", "max"] as const) {
    expect(modelTable(plain, effort)).toMatchObject({ hasRanks: false, note: null });
    expect(rows(effort, plain).map(([, label]) => label)).toEqual(MODELS.map(({ label }) => label));
  }
});

test("a new model that has a score is ranked like the others", () => {
  const scored = models.map((model) =>
    model.isNew ? { ...model, ranks: { ...model.ranks!, high: { rank: 1, score: 0.9, about: false } } } : model,
  );
  expect(rows("high", scored)[0]).toEqual(["1", "GPT-6.3 Astra", "0.900"]);
});

test("a rank that makes no sense is left out, and the model stays", () => {
  const broken = toModels([
    { ...MODELS[0], ranks: { medium: null, high: { rank: "first", score: 2 }, max: null } },
    { ...MODELS[1], ranks: 5, is_new: "yes", scores_from: "somewhere" },
  ]);
  expect(broken).toMatchObject([
    { id: MODELS[0].id, ranks: null },
    { id: MODELS[1].id, ranks: null, isNew: false, scoresFrom: null },
  ]);
});
