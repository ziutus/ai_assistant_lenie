import React from "react";
import axios from "axios";
import { NavLink } from "react-router-dom";
import { AuthorizationContext } from "../../context/authorizationContext";
import { useRequestError } from "../../hooks/useRequestError";
import { addDays, dayLabel, mondayOf, todayIso, weekLabel } from "../../utils/week";
import RequestErrorDetails from "../RequestErrorDetails/requestErrorDetails";
import { NewTabMark } from "../NewTabMark";

// "Dodaj do planu posiłków" on a recipe: the week of one meal at a glance (what is on which day, where a recipe
// is missing); a click on a day puts this recipe there (PUT /meal_plan/slot). Nothing has to be remembered, and
// another recipe is replaced only by a second click.

interface Plan {
  week: string;
  slots: { date: string; meal: string; recipe_id: number | null; title: string | null }[];
  meals: { tag: string; label: string }[];
}

const dayStyle: React.CSSProperties = {
  display: "flex", flexDirection: "column", gap: 4, minHeight: 78, padding: 6, textAlign: "left",
  border: "1px solid #cbd5e1", borderRadius: 6, cursor: "pointer", font: "inherit",
};
const colours = { mine: "#dcfce7", other: "#eef2ff", missing: "#fef3c7", off: "#fff" };
const clamp: React.CSSProperties = {
  display: "-webkit-box", WebkitLineClamp: 3, WebkitBoxOrient: "vertical", overflow: "hidden", fontSize: "0.85em",
};

const AddToMealPlan = ({ recipeId, tags }: { recipeId: number; tags: string[] }) => {
  const { apiKey, apiUrl } = React.useContext(AuthorizationContext);
  const [open, setOpen] = React.useState(false);
  const [week, setWeek] = React.useState(() => mondayOf(null));
  const [chosenMeal, setChosenMeal] = React.useState("");
  const [portions, setPortions] = React.useState("1");
  const [wege, setWege] = React.useState(false);
  const [plan, setPlan] = React.useState<Plan | null>(null);
  const [replacing, setReplacing] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = useRequestError(apiUrl, { Przepis: recipeId });
  const headers = React.useMemo(() => ({ "x-api-key": `${apiKey}` }), [apiKey]);
  // Meals that were switched off before this recipe was put there: taking it off switches them off again.
  const wasOff = React.useRef(new Set<string>());

  React.useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setReplacing("");
    setError("");
    axios.get(`${apiUrl}/meal_plan`, { headers, params: { week } })
      .then((response) => !cancelled && setPlan(response.data))
      .catch((e) => !cancelled && setError("Nie udało się pobrać planu", e));
    return () => {
      cancelled = true;
    };
  }, [open, week, apiUrl, headers, setError]);

  const meals = plan?.meals ?? [];
  const meal = chosenMeal || (meals.find((m) => tags.includes(m.tag)) ?? meals[0])?.tag || "";
  const hasWege = tags.includes("wege");
  const today = todayIso();
  const slotAt = (date: string) => plan?.slots.find((s) => s.date === date && s.meal === meal);

  const save = async (change: Record<string, unknown>) => {
    setBusy(true);
    setError("");
    try {
      const response = await axios.put(`${apiUrl}/meal_plan/slot`, change, { headers });
      setPlan(response.data);
    } catch (e) {
      setError("Nie udało się zapisać w planie", e);
    }
    setBusy(false);
  };

  const pick = (date: string) => {
    const slot = slotAt(date);
    const key = `${date}|${meal}`;
    if (slot?.recipe_id === recipeId) {
      setReplacing("");
      save(wasOff.current.has(key) ? { date, meal, enabled: false } : { date, meal, recipe_id: null });
      return;
    }
    if (slot?.recipe_id && replacing !== date) {
      setReplacing(date);
      return;
    }
    if (!slot) wasOff.current.add(key);
    setReplacing("");
    save({ date, meal, enabled: true, recipe_id: recipeId, portions: Number(portions) || 1, wege: hasWege && wege });
  };

  const planUrl = `/meal-plan?week=${week}`;

  return (
    <div style={{ marginBottom: 10 }}>
      <button className="button" type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
        📅 Dodaj do planu posiłków
      </button>
      {open && (
        <div style={{ marginTop: 8 }}>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginBottom: 8 }}>
            <label>
              Posiłek{" "}
              <select value={meal} onChange={(e) => { setChosenMeal(e.target.value); setReplacing(""); }}>
                {meals.map((m) => <option key={m.tag} value={m.tag}>{m.label}</option>)}
              </select>
            </label>
            <label>
              Porcje{" "}
              <input
                type="number" min="0.5" max="20" step="0.5" value={portions} style={{ width: 60 }}
                onChange={(e) => setPortions(e.target.value)}
              />
            </label>
            {hasWege && (
              <label>
                <input type="checkbox" checked={wege} onChange={(e) => setWege(e.target.checked)} /> wersja wege
              </label>
            )}
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginBottom: 8 }}>
            <button className="button" type="button" onClick={() => setWeek(addDays(week, -7))}>← Poprzedni</button>
            <strong>{weekLabel(week)}</strong>
            <button className="button" type="button" onClick={() => setWeek(addDays(week, 7))}>Następny →</button>
          </div>
          {plan?.week === week && meal && (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(100px, 1fr))", gap: 6 }}>
              {Array.from({ length: 7 }, (_, index) => addDays(week, index)).map((date) => {
                const slot = slotAt(date);
                const kind = !slot ? "off" : !slot.recipe_id ? "missing" : slot.recipe_id === recipeId ? "mine" : "other";
                const text = {
                  off: "nie włączone",
                  missing: "brak przepisu",
                  mine: "✓ ten przepis",
                  other: replacing === date ? `kliknij jeszcze raz, aby zastąpić „${slot?.title}”` : slot?.title ?? "",
                }[kind];
                const day = `${dayLabel(date)}${date === today ? " (dziś)" : ""}`;
                return (
                  <button
                    key={date} type="button" disabled={busy} onClick={() => pick(date)} aria-label={`${day}: ${text}`}
                    title={kind === "mine" ? "Kliknij, aby usunąć z tego dnia" : slot?.title ?? "Kliknij, aby dodać"}
                    style={{
                      ...dayStyle, background: colours[kind], opacity: date < today ? 0.6 : 1,
                      borderColor: replacing === date ? "#b91c1c" : date === today ? "#334155" : "#cbd5e1",
                    }}
                  >
                    <strong>{day}</strong>
                    <span style={clamp}>{text}</span>
                  </button>
                );
              })}
            </div>
          )}
          <p style={{ color: "#667", margin: "6px 0" }}>
            Kliknij dzień, aby dodać ten przepis; kliknięcie „✓ ten przepis” usuwa go.{" "}
            <NavLink to={planUrl} target="_blank" rel="noopener noreferrer">
              Cały plan tygodnia<NewTabMark to={planUrl} />
            </NavLink>
          </p>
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

export default AddToMealPlan;
