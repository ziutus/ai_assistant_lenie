import React from "react";
import axios from "axios";
import { useNavigate } from "react-router-dom";
import Input from "../components/Input/input";
import RequestErrorDetails from "../components/RequestErrorDetails/requestErrorDetails";
import { AuthorizationContext } from "../context/authorizationContext";
import { describeRequestError } from "../utils/requestError";

interface YoutubePreview {
  url: string;
  video_id: string;
  title?: string;
  byline?: string;
}

const YoutubeAdd = () => {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const navigate = useNavigate();
  const [url, setUrl] = React.useState("");
  const [preview, setPreview] = React.useState<YoutubePreview | null>(null);
  const [title, setTitle] = React.useState("");
  const [byline, setByline] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<ReturnType<typeof describeRequestError> | null>(null);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (busy || !url.trim()) return;
    setBusy(true);
    setError(null);
    const startedAt = Date.now();
    const headers = { "x-api-key": `${apiKey}` };
    try {
      if (preview) {
        const { data } = await axios.post(`${apiUrl}/url_add`, {
          url: preview.url,
          type: "youtube",
          original_id: preview.video_id,
          title: title.trim(),
          byline: byline.trim(),
        }, { headers, timeout: 15000 });
        navigate(`/youtube/${data.document_id}`, { replace: true });
      } else {
        const { data } = await axios.get<YoutubePreview>(`${apiUrl}/youtube_metadata`, {
          headers,
          params: { url: url.trim() },
          timeout: 15000,
        });
        setTitle(data.title ?? "");
        setByline(data.byline ?? "");
        setPreview(data);
      }
    } catch (requestError) {
      if (preview && axios.isAxiosError(requestError) && requestError.response?.status === 409) {
        const { document_id, existing_document_type } = requestError.response.data;
        if (existing_document_type === "youtube" && document_id) {
          navigate(`/youtube/${document_id}`, { replace: true });
          return;
        }
      }
      const operation = preview ? "Nie udało się dodać filmu" : "Nie udało się pobrać metadanych YouTube";
      setError(describeRequestError(requestError, operation, { startedAt, context: { Adres: url.trim() } }));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ maxWidth: 720 }}>
      <h2>Dodaj film z YouTube</h2>
      <form onSubmit={submit}>
        <Input
          id="youtube-url"
          name="youtube-url"
          label="URL filmu lub transmisji"
          type="url"
          placeholder="https://www.youtube.com/watch?v=…"
          value={url}
          required
          disabled={busy}
          onChange={(event) => {
            setUrl(event.target.value);
            setPreview(null);
            setError(null);
          }}
        />
        {preview && <>
          {(!preview.title || !preview.byline) && (
            <p role="status">YouTube nie udostępnił wszystkich metadanych. Brakujące pola możesz uzupełnić ręcznie.</p>
          )}
          <Input id="youtube-title" name="youtube-title" label="Tytuł" value={title}
            disabled={busy} onChange={(event) => setTitle(event.target.value)} />
          <Input id="youtube-byline" name="youtube-byline" label="Autor / kanał" value={byline}
            disabled={busy} onChange={(event) => setByline(event.target.value)} />
        </>}
        <button type="submit" className="button" disabled={busy || !url.trim()}>
          {preview ? (busy ? "Zapisuję…" : "Dodaj film") : (busy ? "Pobieram…" : "Pobierz metadane")}
        </button>
        {error && <>
          <p role="alert">{error.summary}</p>
          <RequestErrorDetails details={error.details} />
        </>}
      </form>
    </div>
  );
};

export default YoutubeAdd;
