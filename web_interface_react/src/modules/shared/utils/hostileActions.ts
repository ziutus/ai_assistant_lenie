// A hostile action named in the text with its perpetrator country ("rosyjskich ataków informacyjnych").
export interface HostileAction {
  actors: string[];
  targets: string[];
  status: "stated" | "low_priority" | "negated" | "hypothetical";
  quote: string;
  label?: string;
  outcomes?: string[];
}

const STATUS_NOTE: Record<HostileAction["status"], string> = {
  stated: "",
  low_priority: "cel niepriorytetowy",
  negated: "tekst zaprzecza",
  hypothetical: "przypuszczenie lub pytanie",
};

export const hostileActionText = (action: HostileAction) => {
  const note = STATUS_NOTE[action.status];
  return `${action.actors.join(", ")} → ${action.targets.join(", ") || "cel niepodany"}${note ? ` (${note})` : ""}`;
};

/** Distinct "actor → target" lines, each with the sentences it comes from. */
export const hostileActionLines = (actions: HostileAction[]) => {
  const lines = new Map<string, string[]>();
  actions.forEach((action) => {
    const text = hostileActionText(action);
    lines.set(text, [...(lines.get(text) ?? []), action.quote]);
  });
  return [...lines].map(([text, quotes]) => ({ text, title: quotes.join("\n") }));
};

const OUTCOME: Record<string, string> = {
  proposed: "nowa propozycja",
  merged: "dołączono do propozycji",
  known: "już w rejestrze",
  rejected_before: "wcześniej odrzucone",
  no_target: "brak celu, bez propozycji",
  dated: "dotyczy innego roku, bez propozycji",
  negated: "bez propozycji",
  hypothetical: "bez propozycji",
  no_reference_date: "brak daty dokumentu, bez propozycji",
  invalid: "nie udało się zapisać",
};

/** One sentence for the message under the geopolitics button; empty when the rules found nothing. */
export const hostileActionSummary = (actions: HostileAction[] | undefined) => {
  if (!actions?.length) return "";
  const parts = actions.map((action) => {
    const outcomes = [...new Set((action.outcomes ?? []).map((key) => OUTCOME[key] ?? key))];
    return `${action.label}: ${hostileActionText(action)}${outcomes.length ? ` [${outcomes.join(", ")}]` : ""}`;
  });
  return ` Wrogie działania wskazane w tekście (bez modelu): ${[...new Set(parts)].join("; ")}.`;
};
