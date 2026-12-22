import { useNavigate } from "react-router-dom";

export default function DocumentEditorSwitch({ editorPath, content, disabled, beforeNavigate, dirty = false }: {
  editorPath: string;
  content: boolean;
  disabled: boolean;
  beforeNavigate: () => Promise<boolean>;
  dirty?: boolean;
}) {
  const navigate = useNavigate();
  return (
    <button type="button" className="button" disabled={disabled} onClick={async () => {
      if (await beforeNavigate()) navigate(content ? editorPath : `${editorPath}/content`);
    }}>
      {content ? "← Metadane" : `${dirty ? "Zapisz i dalej" : "Dalej"}: Treść →`}
    </button>
  );
}
