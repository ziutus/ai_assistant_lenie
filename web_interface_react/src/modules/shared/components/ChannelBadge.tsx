import React from "react";
import { Link } from "react-router-dom";
import axios from "axios";
import { AuthorizationContext } from "../context/authorizationContext";

type Creator = { id: number; name: string; role: string };

const ROLE_LABELS: Record<string, string> = { author: "Autor", host: "Prowadzący", instructor: "Wykładowca" };

const pill: React.CSSProperties = {
  fontSize: "0.8em", fontWeight: 600, padding: "2px 9px", borderRadius: 10, textDecoration: "none",
};

// The channel / author (Document.byline) at the top of a document page. One channel has many
// documents and its own name glossary (/ner-glossary), so the name is a link to that glossary.
// With `documentId`, the people behind the document (its authors, the channel's hosts) follow as
// links to their person pages, opened in a new tab so the work on the document stays where it is.
const ChannelBadge = ({ channel, documentId, style }: {
  channel?: string | null; documentId?: string | number | null; style?: React.CSSProperties;
}) => {
  const name = (channel ?? "").trim();
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const key = name && documentId ? `${documentId}:${name}` : "";
  const [loaded, setLoaded] = React.useState<{ key: string; creators: Creator[] }>({ key: "", creators: [] });
  React.useEffect(() => {
    if (!key) return undefined;
    let cancelled = false;
    // Optional context: a failure only leaves the person links out.
    axios.get(`${apiUrl}/document/${documentId}/creators`, { headers: { "x-api-key": apiKey ?? "" } })
      .then((response) => { if (!cancelled) setLoaded({ key, creators: response?.data?.creators ?? [] }); })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [apiUrl, apiKey, documentId, key]);
  if (!name) return null;
  return (
    <>
      <Link
        to={`/ner-glossary?author=${encodeURIComponent(name)}`}
        title="Kanał / autor dokumentu — otwórz słownik nazw tego kanału"
        aria-label={`Kanał: ${name}`}
        style={{ ...pill, background: "#e0f2fe", color: "#075985", ...style }}
      >
        📺 Kanał: {name}
      </Link>
      {loaded.key === key && loaded.creators.map((person) => (
        <Link
          key={person.id}
          to={`/persons/${person.id}`}
          target="_blank"
          rel="noreferrer"
          title={`${ROLE_LABELS[person.role] ?? "Autor"} — otwórz stronę osoby w nowej karcie`}
          aria-label={`${ROLE_LABELS[person.role] ?? "Autor"}: ${person.name}`}
          style={{ ...pill, background: "#f3e8ff", color: "#6b21a8", ...style, marginLeft: 6 }}
        >
          👤 {person.name} ↗
        </Link>
      ))}
    </>
  );
};

export default ChannelBadge;
