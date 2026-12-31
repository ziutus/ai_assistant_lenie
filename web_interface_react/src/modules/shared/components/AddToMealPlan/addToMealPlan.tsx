import React from "react";
import axios from "axios";
import { NavLink } from "react-router-dom";
import { AuthorizationContext } from "../../context/authorizationContext";
import { useRequestError } from "../../hooks/useRequestError";
import { dayLabel, mondayOf, todayIso } from "../../utils/week";
import RequestErrorDetails from "../RequestErrorDetails/requestErrorDetails";
import { NewTabMark } from "../NewTabMark";

// "Dodaj do planu posiłków" on a recipe: puts it into one meal of one day (PUT /meal_plan/slot).
// The week of the chosen day is loaded first, so a recipe already there is never replaced unseen.

interface Plan {
  week: string;
  slots: { date: string; meal: string; recipe_id: number | null; title: string | null }[];
  meals: { tag: string; label: string }[];
}

const AddToMealPlan = ({ recipeId, tags }: { recipeId: number; tags: string[] }) => {
  const { apiKey, apiUrl } = React.useContext(AuthorizationContext);
  const [open, setOpen] = React.useState(false);
  const [date, setDate] = React.useState(() => todayIso());
  const [chosenMeal, setChosenMeal] = React.useState("");
  const [portions, setPortions] = React.useState("1");
  const [wege, setWege] = React.useState(false);
  const [plan, setPlan] = React.useState<Plan | null>(null);
  const [added, setAdded] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = useRequestError(apiUrl, { Przepis: recipeId });
  const headers = React.useMemo(() => ({ "x-api-key": `${apiKey}` }), [apiKey]);
  const week = date ? mondayOf(date) : "";

  React.useEffect(() => {
    if (!open || !week) return;
    let cancelled = false;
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
  const mealLabel = meals.find((m) => m.tag === meal)?.label;
  const loaded = plan?.week === week;
  const current = loaded ? plan.slots.find((s) => s.date === date && s.meal === meal) : undefined;
  const replaces = Boolean(current?.recipe_id && current.recipe_id !== recipeId);
  const hasWege = tags.includes("wege");

  const add = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setAdded("");
    setError("");
    try {
      const response = await axios.put(
        `${apiUrl}/meal_plan/slot`,
        { date, meal, enabled: true, recipe_id: recipeId, portions: Number(portions), wege: hasWege && wege },
        { headers },
      );
      setPlan(response.data);
      setAdded(`Dodano do planu: ${mealLabel}, ${dayLabel(date)}.`);
    } catch (e) {
      setError("Nie udało się dodać do planu", e);
    }
    setBusy(false);
  };

  const planUrl = `/meal-plan?week=${week}`;

  return (
    <div style={{ marginBottom: 10 }}>
      <button className="button" type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
        📅 Dodaj do planu posiłków
      </button>
      {open && (
        <form onSubmit={add} style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginTop: 8 }}>
          <label>
            Dzień{" "}
            <input type="date" required value={date} onChange={(e) => { setDate(e.target.value); setAdded(""); }} />
          </label>
          <label>
            Posiłek{" "}
            <select value={meal} onChange={(e) => { setChosenMeal(e.target.value); setAdded(""); }}>
              {meals.map((m) => <option key={m.tag} value={m.tag}>{m.label}</option>)}
            </select>
          </label>
          <label>
            Porcje{" "}
            <input
              type="number" required min="0.5" max="20" step="0.5" value={portions} style={{ width: 60 }}
              onChange={(e) => { setPortions(e.target.value); setAdded(""); }}
            />
          </label>
          {hasWege && (
            <label>
              <input type="checkbox" checked={wege} onChange={(e) => { setWege(e.target.checked); setAdded(""); }} />{" "}
              wersja wege
            </label>
          )}
          <button className="button" type="submit" disabled={busy || !loaded || !meal}>
            {replaces ? "Zastąp" : "Dodaj"}
          </button>
        </form>
      )}
      {open && !added && replaces && (
        <p style={{ margin: "6px 0" }}>W tym miejscu jest już „{current!.title}”. Zostanie zastąpione.</p>
      )}
      {open && !added && current?.recipe_id === recipeId && (
        <p style={{ margin: "6px 0" }}>Ten przepis jest już w tym miejscu.</p>
      )}
      {open && added && (
        <p role="status" style={{ margin: "6px 0" }}>
          {added}{" "}
          <NavLink to={planUrl} target="_blank" rel="noopener noreferrer">
            Zobacz plan tygodnia<NewTabMark to={planUrl} />
          </NavLink>
        </p>
      )}
      {open && error.summary && (
        <>
          <p className="errorText">{error.summary}</p>
          <RequestErrorDetails details={error.details} />
        </>
      )}
    </div>
  );
};

export default AddToMealPlan;
