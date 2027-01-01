import React from "react";
import {
  groupByCountry, seatShortName, withoutCountrySuffix, type SeatedOrganization,
} from "../../utils/organizationCountry";

// Up to this many organizations stay a plain list with the country next to each name.
const PLAIN_LIST_LIMIT = 5;
const STORAGE_KEY = "lenie.entities.groupOrganizationsByCountry";
const CHANGED_EVENT = "lenie:group-organizations-changed";

const subscribe = (notify: () => void) => {
  window.addEventListener(CHANGED_EVENT, notify);
  return () => window.removeEventListener(CHANGED_EVENT, notify);
};
const readGrouping = () => window.localStorage.getItem(STORAGE_KEY) !== "0";

export interface ChipsVariant<T> {
  label?: string;
  items: T[];
  nameOf: (item: T, name: string) => string;
  noteOf?: (item: T) => string;
}

/** The "Organizacje" block: rows per country, or a plain list for a few organizations / when switched off. */
export default function OrganizationGroups<T extends SeatedOrganization>({ items, renderChips }: {
  items: T[];
  renderChips: (variant: ChipsVariant<T>) => React.ReactNode;
}) {
  const grouped = React.useSyncExternalStore(subscribe, readGrouping);
  if (!items.length) return null;
  const nameOf = (item: T, name: string) => withoutCountrySuffix(name, item);
  const many = items.length > PLAIN_LIST_LIMIT;
  const toggle = many && (
    <label style={{ marginLeft: 12, fontSize: "0.9em", fontWeight: "normal", cursor: "pointer" }}>
      <input type="checkbox" checked={grouped} onChange={(event) => {
        window.localStorage.setItem(STORAGE_KEY, event.target.checked ? "1" : "0");
        window.dispatchEvent(new Event(CHANGED_EVENT));
      }} />{" "}grupuj po kraju
    </label>
  );
  if (!many || !grouped) {
    return (
      <div style={{ marginTop: 6 }}>
        {toggle && <div><strong>Organizacje ({items.length})</strong>{toggle}</div>}
        {renderChips({ label: toggle ? undefined : "Organizacje", items, nameOf, noteOf: seatShortName })}
      </div>
    );
  }
  return (
    <section aria-label="Organizacje według kraju" style={{ marginTop: 6 }}>
      <div><strong>Organizacje ({items.length})</strong>{toggle}</div>
      {groupByCountry(items).map((group) => (
        <div key={group.key} role="group" aria-label={group.label}
          style={{ display: "flex", flexWrap: "wrap", columnGap: 12, alignItems: "baseline",
            borderTop: "1px solid #d5dde8", padding: "2px 0 6px", marginTop: 4 }}>
          <strong style={{ flex: "0 0 11em", marginTop: 6 }}>{group.label} ({group.items.length})</strong>
          <div style={{ flex: "1 1 260px", minWidth: 0 }}>
            {renderChips({ items: group.items, nameOf })}
          </div>
        </div>
      ))}
    </section>
  );
}
