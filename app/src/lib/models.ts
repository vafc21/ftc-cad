/** The models in the order of their ranks, which depends on the speed. */
import type { Effort } from "./protocol";
import type { Model } from "./serverClient";

export interface ModelRow {
  model: Model;
  /** Such as "1", "New" or "–". */
  rank: string;
  /** `null` if there is none yet. */
  score: string | null;
}

export interface ModelTable {
  hasRanks: boolean;
  rows: ModelRow[];
  /** Where the scores are from, or why there are none. */
  note: string | null;
}

const day = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

export function modelTable(models: Model[], effort: Effort): ModelTable {
  const rankOf = ({ ranks }: Model) => ranks?.[effort] ?? null;
  const rows = models.map((model) => {
    const ranked = rankOf(model);
    const score = ranked && `${ranked.about ? "≈ " : ""}${ranked.score.toFixed(3)}`;
    return { model, rank: ranked ? String(ranked.rank) : model.isNew ? "New" : "–", score };
  });
  if (!models.some((model) => rankOf(model))) {
    const knowsRanks = models.some(({ ranks }) => ranks);
    return { hasRanks: false, rows, note: knowsRanks && effort === "medium" ? "There are no scores for Quick." : null };
  }
  // New ones first, so that they are seen. Those without a score last, in the server's order.
  const place = (model: Model) => rankOf(model)?.rank ?? (model.isNew ? 0 : Infinity);
  rows.sort((a, b) => (place(a.model) === place(b.model) ? 0 : place(a.model) - place(b.model)));
  const source = models.find(({ scoresFrom }) => scoresFrom)?.scoresFrom;
  const from = source ? `: ${source.name}, read ${day.format(source.readOn)}` : "";
  return { hasRanks: true, rows, note: `Scores from 0 to 1${from}. Close scores are a tie.` };
}
