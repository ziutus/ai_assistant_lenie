import React from "react";
import { copyText } from "../../utils/copyText";
import { DEBUG_DATA_LABEL } from "../../utils/debugData";

interface Props {
  text: string;
  initialCopy: Promise<boolean>;
  onClose: () => void;
}

export default function DebugDataDialog({ text, initialCopy, onClose }: Props) {
  const titleId = React.useId();
  const [copied, setCopied] = React.useState<boolean | null>(null);
  const showDialog = React.useCallback((dialog: HTMLDialogElement | null) => {
    if (!dialog || dialog.open) return;
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.open = true;
  }, []);

  React.useEffect(() => {
    let active = true;
    setCopied(null);
    void initialCopy.then((success) => { if (active) setCopied(success); });
    return () => { active = false; };
  }, [initialCopy]);

  const retryCopy = async () => {
    setCopied(null);
    setCopied(await copyText(text));
  };

  return (
    <dialog ref={showDialog} aria-labelledby={titleId} onCancel={(event) => { event.preventDefault(); onClose(); }}
      style={{ width: "min(32rem, 90vw)", boxSizing: "border-box" }}>
      <h2 id={titleId}>{DEBUG_DATA_LABEL}</h2>
      <textarea aria-labelledby={titleId} value={text} readOnly rows={8}
        style={{ width: "100%", boxSizing: "border-box" }} />
      <p role="status">{copied === null ? "Kopiowanie…" : copied
        ? "Skopiowano do schowka." : "Nie udało się skopiować. Możesz zaznaczyć tekst i skopiować go ręcznie."}</p>
      <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
        <button type="button" disabled={copied === null} onClick={() => void retryCopy()}>Kopiuj</button>
        <button type="button" onClick={onClose}>Zamknij</button>
      </div>
    </dialog>
  );
}
