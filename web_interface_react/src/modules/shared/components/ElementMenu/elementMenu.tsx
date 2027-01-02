import React from "react";
import DebugDataDialog from "../DebugDataDialog/debugDataDialog";
import { copyText } from "../../utils/copyText";
import { buildDebugData, DEBUG_DATA_LABEL, type DebugData } from "../../utils/debugData";

// The minimum menu of anything shown as a thing of its own and that has no richer menu (AGENTS.md,
// "Menu rozwijane elementów"): copy the name, search it, copy the debug data.
export interface ElementAction { label: string; onSelect: () => void; disabled?: boolean }

export function useElementMenu(docId: string | number | undefined) {
  const [menu, setMenu] = React.useState<{ x: number; y: number; data: DebugData; actions?: ElementAction[] } | null>(null);
  const [debug, setDebug] = React.useState<{ text: string; initialCopy: Promise<boolean> } | null>(null);
  const menuRef = React.useRef<HTMLDivElement>(null);
  React.useEffect(() => {
    if (!menu) return;
    const outside = (event: PointerEvent) => {
      if (!menuRef.current?.contains(event.target as Node)) setMenu(null);
    };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") setMenu(null); };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [menu]);

  const showDebug = (data: DebugData) => {
    const text = buildDebugData(window.location.href, String(docId ?? ""), data);
    setDebug({ text, initialCopy: copyText(text) });
  };
  const open = (event: React.MouseEvent, data: DebugData, trigger: Element = event.currentTarget,
    actions?: ElementAction[]) => {
    event.stopPropagation();
    // A keyboard "click" has no pointer position.
    const box = trigger.getBoundingClientRect();
    setMenu({ x: event.clientX || box.left, y: event.clientY || box.bottom, data, actions });
  };

  const itemStyle: React.CSSProperties = { display: "block", width: "100%", textAlign: "left", padding: "6px 8px",
    minHeight: 36, boxSizing: "border-box", background: "transparent", border: 0, cursor: "pointer",
    font: "inherit", color: "inherit", textDecoration: "none" };
  const node = (
    <>
      {menu && (
        <div role="menu" ref={menuRef} aria-label={`Działania: ${menu.data.name}`}
          style={{ position: "fixed", zIndex: 30, width: 230, padding: 4, background: "white", color: "#1f2937",
            border: "1px solid #b9c8de", borderRadius: 6, boxShadow: "0 2px 8px #0002", fontSize: 14,
            fontWeight: 400, textDecoration: "none", whiteSpace: "normal",
            left: Math.max(8, Math.min(menu.x, window.innerWidth - 248)),
            top: Math.max(8, Math.min(menu.y, window.innerHeight - 16 - 36 * (menu.actions?.length ?? 3))) }}>
          {menu.actions ? menu.actions.map((action) => (
            <button key={action.label} type="button" role="menuitem" disabled={action.disabled}
              style={{ ...itemStyle, minHeight: 44, opacity: action.disabled ? 0.5 : 1 }}
              onClick={() => { setMenu(null); action.onSelect(); }}>{action.label}</button>
          )) : (
            <>
              <button type="button" role="menuitem" style={itemStyle}
                onClick={() => { void copyText(menu.data.name); setMenu(null); }}>Kopiuj nazwę</button>
              <a role="menuitem" style={itemStyle} target="_blank" rel="noopener noreferrer"
                href={`https://www.google.com/search?q=${encodeURIComponent(menu.data.name)}`}
                onClick={() => setMenu(null)}>Szukaj w Google</a>
              <button type="button" role="menuitem" style={itemStyle}
                onClick={() => { showDebug(menu.data); setMenu(null); }}>{DEBUG_DATA_LABEL}</button>
            </>
          )}
        </div>
      )}
      {debug && <DebugDataDialog {...debug} onClose={() => setDebug(null)} />}
    </>
  );
  return { open, showDebug, node };
}

// Trigger plus menu. With children they are the trigger (a chip label), without them a "⋮" button (a list row).
export default function ElementMenu({ docId, children, ...data }:
  DebugData & { docId: string | number | undefined; children?: React.ReactNode }) {
  const { open, node } = useElementMenu(docId);
  return (
    <>
      <button type="button" aria-haspopup="menu"
        className={children ? "element-menu-label" : "element-menu-more"}
        aria-label={children ? undefined : `Menu: ${data.name}`}
        onClick={(event) => open(event, data)}>
        {children ?? "⋮"}
      </button>
      {node}
    </>
  );
}
