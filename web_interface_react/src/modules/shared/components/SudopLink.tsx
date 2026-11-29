import React from "react";

// SUDOP (UOKiK) — public aid received by a beneficiary. The search has no known
// NIP deep link, so this opens the search form.
const SUDOP_SEARCH_URL = "https://sudop.uokik.gov.pl/search/aidBeneficiary";

export default function SudopLink({ style }: { style?: React.CSSProperties }) {
  return (
    <a
      href={SUDOP_SEARCH_URL}
      target="_blank"
      rel="noopener noreferrer"
      title="SUDOP - Wyszukiwanie pomocy otrzymanej przez beneficjenta (UOKiK) — wyszukaj po NIP-ie"
      style={style}
    >
      SUDOP: pomoc otrzymana przez beneficjenta ↗
    </a>
  );
}
