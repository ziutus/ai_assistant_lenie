export const DEBUG_DATA_LABEL = "Dane do debug";

// An entry of an element's menu above the minimum: either does something or leads somewhere (new tab).
export type ElementAction = { label: string; onSelect?: () => void; href?: string };

export interface DebugData {
  actions?: ElementAction[];
  chapter?: { position: number; title?: string };
  element: string;
  name: string;
  entityType?: string;
  // Extra "label: value" lines of elements that are not entities (an event proposal, a tone passage).
  details?: [string, string | number | null | undefined][];
  item?: {
    id?: number;
    text: string;
    information_source_id?: number | null;
    person_id?: number | null;
    organization_id?: number | null;
  };
}

export function buildDebugData(page: string, docId: string, { chapter, element, name, entityType, item, details }: DebugData): string {
  const title = chapter?.position === 0 ? "Wstęp" : chapter?.title;
  const fields: [string, string | number | null | undefined][] = [
    ["Strona", page],
    ["Dokument", docId],
    ["Rozdział", chapter && (title ? `${chapter.position} „${title}”` : chapter.position)],
    ["Element", element],
    ["Nazwa elementu", name],
    ["Typ encji", entityType],
    ["ID encji", item?.id],
    ["Forma w tekście", item?.text !== name ? item?.text : undefined],
    ["ID źródła informacji", item?.information_source_id],
    ["ID osoby w rejestrze", item?.person_id],
    ["ID organizacji w rejestrze", item?.organization_id],
    ...(details ?? []),
  ];
  return fields.flatMap(([label, value]) => value == null || value === ""
    ? [] : [`${label}: ${String(value).replace(/[\r\n]+/g, " ")}`]).join("\n");
}
