export const PLACE_KIND_LABELS: Record<string, string> = {
  place: "Miejsce",
  air_base: "Baza lotnicza",
  land_base: "Baza lądowa",
  naval_base: "Baza morska",
  military_base: "Baza wojskowa",
  pipeline: "Rurociąg",
};

export function ordinaryPlaceCount(item: { count: number; base_mentions?: { count: number }[] }): number {
  return Math.max(0, item.count - (item.base_mentions ?? []).reduce((total, base) => total + base.count, 0));
}
