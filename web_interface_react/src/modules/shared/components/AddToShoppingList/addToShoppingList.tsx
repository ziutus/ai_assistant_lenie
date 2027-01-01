import React from "react";
import axios from "axios";
import { NavLink } from "react-router-dom";
import { AuthorizationContext } from "../../context/authorizationContext";
import { useRequestError } from "../../hooks/useRequestError";
import { addDays, mondayOf, weekLabel } from "../../utils/week";
import RequestErrorDetails from "../RequestErrorDetails/requestErrorDetails";

// "Dodaj do listy zakupów" on a recipe: buy for a dish without deciding when to cook it (PUT /shopping_list/dish).
// Adding the same recipe to a week again replaces its portions.

interface Props {
  recipeId: number;
  tags: string[];
  servings: string | null;
  hasProducts: boolean;
}

const AddToShoppingList = ({ recipeId, tags, servings, hasProducts }: Props) => {
  const { apiKey, apiUrl } = React.useContext(AuthorizationContext);
  const [open, setOpen] = React.useState(false);
  const [week, setWeek] = React.useState(() => mondayOf(null));
  // The whole recipe by default: as many portions as it makes.
  const [portions, setPortions] = React.useState(() => String(Number.parseInt(servings ?? "", 10) || 1));
  const [wege, setWege] = React.useState(false);
  const [added, setAdded] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = useRequestError(apiUrl, { Przepis: recipeId });
  const hasWege = tags.includes("wege");
  const thisWeek = mondayOf(null);

  const add = async () => {
    setBusy(true);
    setAdded(false);
    setError("");
    try {
      await axios.put(
        `${apiUrl}/shopping_list/dish`,
        { week, recipe_id: recipeId, portions: Number(portions) || 1, wege: hasWege && wege },
        { headers: { "x-api-key": `${apiKey}` } },
      );
      setAdded(true);
    } catch (e) {
      setError("Nie udało się zapisać na liście zakupów", e);
    }
    setBusy(false);
  };

  return (
    <div style={{ marginBottom: 10 }}>
      <button className="button" type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
        🛒 Dodaj do listy zakupów
      </button>
      {open && (
        <div style={{ marginTop: 8 }}>
          {!hasProducts && (
            <p className="errorText">Ten przepis nie ma rozpisanych składników, więc na liście nie pojawią się produkty.</p>
          )}
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
            <label>
              Lista na{" "}
              <select value={week} onChange={(e) => { setWeek(e.target.value); setAdded(false); }}>
                {[thisWeek, addDays(thisWeek, 7)].map((monday, index) => (
                  <option key={monday} value={monday}>
                    {index ? "następny" : "ten"} tydzień ({weekLabel(monday)})
                  </option>
                ))}
              </select>
            </label>
            <label>
              Porcje{" "}
              <input
                type="number" min="0.5" max="20" step="0.5" value={portions} style={{ width: 60 }}
                onChange={(e) => { setPortions(e.target.value); setAdded(false); }}
              />
            </label>
            {hasWege && (
              <label>
                <input type="checkbox" checked={wege} onChange={(e) => { setWege(e.target.checked); setAdded(false); }} />{" "}
                wersja wege
              </label>
            )}
            <button className="button" type="button" disabled={busy} onClick={add}>Dodaj składniki</button>
          </div>
          {added && (
            <p role="status">
              Dodano do listy. <NavLink to={`/meal-plan/shopping?week=${week}`}>Zobacz listę zakupów</NavLink>
            </p>
          )}
          {error.summary && (
            <>
              <p className="errorText">{error.summary}</p>
              <RequestErrorDetails details={error.details} />
            </>
          )}
        </div>
      )}
    </div>
  );
};

export default AddToShoppingList;
