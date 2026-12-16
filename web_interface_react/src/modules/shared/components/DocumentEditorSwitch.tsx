import { useNavigate } from "react-router-dom";

export default function DocumentEditorSwitch({ editorPath, content, disabled, beforeNavigate }: {
  editorPath: string;
  content: boolean;
  disabled: boolean;
  beforeNavigate: () => Promise<boolean>;
}) {
  const navigate = useNavigate();
  return (
    <button type="button" className="button" disabled={disabled} onClick={async () => {
      if (await beforeNavigate()) navigate(content ? editorPath : `${editorPath}/content`);
    }}>
      {content ? "← Metadane" : "Przejdź do treści →"}
    </button>
  );
}
