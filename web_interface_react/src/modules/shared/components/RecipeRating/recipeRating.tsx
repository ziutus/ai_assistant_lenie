import React from "react";
import axios from "axios";
import { AuthorizationContext } from "../../context/authorizationContext";
import { useRequestError } from "../../hooks/useRequestError";
import RequestErrorDetails from "../RequestErrorDetails/requestErrorDetails";

// The household's opinions on a recipe: "Lubię" / "Nie lubię" and a comment (PUT /recipes/:id/rating).
// The API key says who is rating; what the others wrote is listed below.

export interface Rating {
  user_id: number;
  name: string;
  liked: boolean | null;
  comment: string | null;
  mine: boolean;
}

// My own decision in the first person, somebody else's by their name.
export const ratingLabel = (rating: Rating) => {
  if (rating.liked === null) return rating.mine ? "💬 Moja opinia" : `💬 ${rating.name}`;
  if (rating.mine) return rating.liked ? "👍 Lubię" : "👎 Nie lubię";
  return rating.liked ? `👍 ${rating.name} lubi` : `👎 ${rating.name} nie lubi`;
};

const choice = (active: boolean): React.CSSProperties => ({
  padding: "3px 12px", borderRadius: 14, border: "1px solid #cbd5e1", background: active ? "#dbeafe" : "#fff",
  cursor: "pointer", font: "inherit",
});

const RecipeRating = ({ recipeId, initial, canRate }: { recipeId: number; initial: Rating[]; canRate: boolean }) => {
  const { apiKey, apiUrl } = React.useContext(AuthorizationContext);
  const [ratings, setRatings] = React.useState(initial);
  const [comment, setComment] = React.useState(initial.find((r) => r.mine)?.comment ?? "");
  const [busy, setBusy] = React.useState(false);
  const [notice, setNotice] = React.useState("");
  const [error, setError] = useRequestError(apiUrl, { Przepis: recipeId });
  const mine = ratings.find((r) => r.mine);
  const others = ratings.filter((r) => !r.mine);

  const save = async (change: { liked?: boolean | null; comment?: string }) => {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const response = await axios.put(`${apiUrl}/recipes/${recipeId}/rating`, change, {
        headers: { "x-api-key": `${apiKey}` },
      });
      const next: Rating[] = response.data.ratings;
      setRatings(next);
      if (change.comment !== undefined) {
        setComment(next.find((r) => r.mine)?.comment ?? "");
        setNotice("Zapisano opinię.");
      }
    } catch (e) {
      setError("Nie udało się zapisać oceny", e);
    }
    setBusy(false);
  };
  const vote = (liked: boolean) => save({ liked: mine?.liked === liked ? null : liked });

  return (
    <section aria-label="Oceny przepisu" style={{ marginBottom: 12 }}>
      {canRate ? (
        <>
          <div style={{ display: "flex", gap: 8, marginBottom: 6 }}>
            <button type="button" disabled={busy} aria-pressed={mine?.liked === true} style={choice(mine?.liked === true)} onClick={() => vote(true)}>
              👍 Lubię
            </button>
            <button type="button" disabled={busy} aria-pressed={mine?.liked === false} style={choice(mine?.liked === false)} onClick={() => vote(false)}>
              👎 Nie lubię
            </button>
          </div>
          <label style={{ display: "block" }}>
            Moja opinia i wrażenia
            <textarea
              rows={2} maxLength={4000} value={comment} style={{ display: "block", width: "100%", marginTop: 4 }}
              onChange={(e) => { setComment(e.target.value); setNotice(""); }}
            />
          </label>
          <button
            className="button" type="button" style={{ marginTop: 4 }}
            disabled={busy || comment.trim() === (mine?.comment ?? "")} onClick={() => save({ comment })}
          >
            Zapisz opinię
          </button>{" "}
          {notice && <span role="status">{notice}</span>}
        </>
      ) : (
        <p style={{ color: "#667", margin: "4px 0" }}>
          Ocenić przepis można po połączeniu kluczem użytkownika (klucz serwisowy nie należy do żadnej osoby).
        </p>
      )}
      {others.length > 0 && (
        <ul style={{ margin: "8px 0 0", paddingLeft: 20 }}>
          {others.map((r) => (
            <li key={r.user_id}>{ratingLabel(r)}{r.comment ? `: ${r.comment}` : ""}</li>
          ))}
        </ul>
      )}
      {error.summary && (
        <>
          <p className="errorText">{error.summary}</p>
          <RequestErrorDetails details={error.details} />
        </>
      )}
    </section>
  );
};

export default RecipeRating;
