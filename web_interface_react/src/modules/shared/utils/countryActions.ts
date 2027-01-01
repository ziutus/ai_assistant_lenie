import type { ElementAction } from "./debugData";
import { emptySearchCriteria, explicitSearchParams } from "./searchCriteria";

// Explicit mode: the country name is searched as it is, without an LLM interpreting it.
export const countrySearchActions = (name: string): ElementAction[] => [{
  label: "Szukaj dokumentów o tym kraju",
  href: `/search?${new URLSearchParams(explicitSearchParams(emptySearchCriteria(name), "10"))}`,
}];
