import React from "react";
import axios from "axios";
import { NavLink, useSearchParams } from "react-router-dom";
import { AuthorizationContext } from "../context/authorizationContext";
import { addDays, dayLabel, mondayOf, weekLabel } from "../utils/week";

// The week's meal plan (GET /meal_plan). It opens as a plan to read; the controls show up
// only after "Edytuj plan". A meal is bought only when it is switched on; the shopping list
// is computed from the chosen recipes on /meal-plan/shopping.

interface Slot {
  date: string;
  meal: string;
  recipe_id: number | null;
  title: string | null;
  portions: number;
  wege: boolean;
  has_wege: boolean;
}

interface RecipeOption {
  id: number;
  title: string;
  meals: string[];
  liked?: boolean | null;
}

// My own rating in front of the title, so a disliked dish is not planned by mistake.
const option = (r: RecipeOption) => (
  <option key={r.id} value={r.id}>{r.liked === true ? "👍 " : r.liked === false ? "👎 " : ""}{r.title}</option>
);

const cell: React.CSSProperties = { border: "1px solid #e5e7eb", padding: 4, verticalAlign: "top" };

// One switched-on meal as it is read: the dish, and only what differs from one plain portion.
const Planned = ({ slot }: { slot: Slot }) => {
  if (!slot.recipe_id) return <em style={{ color: "#667" }}>brak przepisu</em>;
  const extras = [
    slot.portions !== 1 ? `porcje: ${slot.portions.toLocaleString("pl-PL")}` : "",
    slot.wege ? "wege" : "",
  ].filter(Boolean);
  return (
    <>
      <NavLink to={`/recipes/${slot.recipe_id}`}>{slot.title}</NavLink>
      {extras.length > 0 && <div style={{ color: "#667" }}>{extras.join(", ")}</div>}
    </>
  );
};

const MealPlan = () => {
  const { apiKey, apiUrl } = React.useContext(AuthorizationContext);
  const [searchParams, setSearchParams] = useSearchParams();
  const week = mondayOf(searchParams.get("week"));
  const [slots, setSlots] = React.useState<Slot[]>([]);
  const [meals, setMeals] = React.useState<{ tag: string; label: string }[]>([]);
  const [recipes, setRecipes] = React.useState<RecipeOption[]>([]);
  const [bookWeek, setBookWeek] = React.useState("1-1");
  const [message, setMessage] = React.useState("");
  const [error, setError] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [editing, setEditing] = React.useState(false);
  const headers = React.useMemo(() => ({ "x-api-key": `${apiKey}` }), [apiKey]);

  const apply = (data: { slots: Slot[]; meals: { tag: string; label: string }[] }) => {
    setSlots(data.slots);
    setMeals(data.meals);
  };
  const fail = (e: any) => setError(`Nie udało się zapisać planu: ${e.response?.data?.message || e.message}`);

  React.useEffect(() => {
    let cancelled = false;
    setError("");
    setMessage("");
    Promise.all([
      axios.get(`${apiUrl}/meal_plan`, { headers, params: { week } }),
      axios.get(`${apiUrl}/meal_plan/recipes`, { headers }),
    ])
      .then(([plan, list]) => {
        if (cancelled) return;
        apply(plan.data);
        setRecipes(list.data.recipes);
      })
      .catch((e) => !cancelled && setError(`Nie udało się pobrać planu: ${e.response?.data?.message || e.message}`));
    return () => {
      cancelled = true;
    };
  }, [week, apiUrl, headers]);

  // One request at a time: every answer replaces the whole grid.
  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await action();
    } catch (e) {
      fail(e);
    }
    setBusy(false);
  };
  const putSlot = async (change: Record<string, unknown>) => {
    const response = await axios.put(`${apiUrl}/meal_plan/slot`, change, { headers });
    apply(response.data);
  };

  const days = Array.from({ length: 7 }, (_, index) => addDays(week, index));
  const slotAt = (date: string, meal: string) => slots.find((s) => s.date === date && s.meal === meal);
  const toggleRow = (meal: string) =>
    run(async () => {
      const allOn = days.every((date) => slotAt(date, meal));
      for (const date of days) {
        if (allOn || !slotAt(date, meal)) await putSlot({ date, meal, enabled: !allOn });
      }
    });
  const goTo = (value: string) => setSearchParams({ week: value });
  const withRecipe = slots.filter((s) => s.recipe_id).length;

  return (
    <div>
      <h2 style={{ marginBottom: 8 }}>Plan posiłków</h2>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginBottom: 10 }}>
        <button className="button" type="button" onClick={() => goTo(addDays(week, -7))}>← Poprzedni</button>
        <strong>{weekLabel(week)}</strong>
        <button className="button" type="button" onClick={() => goTo(addDays(week, 7))}>Następny →</button>
        <NavLink to={`/meal-plan/shopping?week=${week}`}>🛒 Lista zakupów</NavLink>
        {/* Not disabled while saving: leaving the portions field starts a save just before this click. */}
        <button className="button" type="button" onClick={() => { setEditing(!editing); setMessage(""); }}>
          {editing ? "✓ Zakończ edycję" : "✏️ Edytuj plan"}
        </button>
      </div>
      {editing && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginBottom: 10 }}>
          <button
            className="button" type="button" disabled={busy}
            onClick={() =>
              run(async () => {
                const response = await axios.post(`${apiUrl}/meal_plan/copy`, { from: addDays(week, -7), to: week }, { headers });
                apply(response.data);
              })
            }
          >
            Kopiuj poprzedni tydzień
          </button>
          <label>
            Jadłospis z książki:{" "}
            <select value={bookWeek} onChange={(e) => setBookWeek(e.target.value)}>
              {[1, 2, 3].flatMap((month) =>
                [1, 2, 3, 4].map((number) => (
                  <option key={`${month}-${number}`} value={`${month}-${number}`}>miesiąc {month}, tydzień {number}</option>
                )),
              )}
            </select>
          </label>
          <button
            className="button" type="button" disabled={busy}
            onClick={() =>
              run(async () => {
                const [month, number] = bookWeek.split("-").map(Number);
                const response = await axios.post(`${apiUrl}/meal_plan/fill`, { week, month, book_week: number }, { headers });
                apply(response.data);
                setMessage(`Wstawiono przepisów: ${response.data.filled}, bez propozycji w książce: ${response.data.missing}.`);
              })
            }
          >
            Wypełnij włączone posiłki
          </button>
        </div>
      )}
      <p style={{ color: "#667" }}>
        {editing
          ? `Włączone posiłki: ${slots.length} z 35, z przepisem: ${withRecipe}. Kliknij nazwę posiłku, aby włączyć go lub wyłączyć w całym tygodniu. Zmiany zapisują się od razu.`
          : meals.length > 0 &&
            (slots.length ? `Posiłki w planie: ${slots.length}, z przepisem: ${withRecipe}.` : "Na ten tydzień nic nie zaplanowano.")}
      </p>
      {message && <p role="status">{message}</p>}
      {error && <p className="errorText">{error}</p>}

      <div style={{ overflowX: "auto" }}>
        <table style={{ borderCollapse: "collapse", minWidth: 1100, tableLayout: "fixed", width: "100%" }}>
          <thead>
            <tr>
              <th style={{ ...cell, width: 110 }}>Posiłek</th>
              {days.map((date) => <th key={date} style={cell}>{dayLabel(date)}</th>)}
            </tr>
          </thead>
          <tbody>
            {meals.map((meal) => (
              <tr key={meal.tag}>
                <th style={{ ...cell, textAlign: "left" }}>
                  {editing
                    ? <button type="button" className="button" disabled={busy} onClick={() => toggleRow(meal.tag)}>{meal.label}</button>
                    : meal.label}
                </th>
                {days.map((date) => {
                  const slot = slotAt(date, meal.tag);
                  const background = slot ? "#fff" : "#f8fafc";
                  if (!editing) {
                    return <td key={date} style={{ ...cell, background }}>{slot ? <Planned slot={slot} /> : "—"}</td>;
                  }
                  const name = `${meal.label}, ${dayLabel(date)}`;
                  const fitting = recipes.filter((r) => r.meals.includes(meal.tag));
                  const other = recipes.filter((r) => !r.meals.includes(meal.tag));
                  return (
                    <td key={date} style={{ ...cell, background }}>
                      <label style={{ display: "block" }}>
                        <input
                          type="checkbox" checked={Boolean(slot)} disabled={busy} aria-label={`Włącz: ${name}`}
                          onChange={(e) => run(() => putSlot({ date, meal: meal.tag, enabled: e.target.checked }))}
                        />{" "}
                        {slot ? "z diety" : "—"}
                      </label>
                      {slot && (
                        <>
                          <select
                            aria-label={`Przepis: ${name}`} value={slot.recipe_id ?? ""} disabled={busy} style={{ width: "100%" }}
                            onChange={(e) =>
                              run(() => putSlot({ date, meal: meal.tag, recipe_id: e.target.value ? Number(e.target.value) : null }))
                            }
                          >
                            <option value="">— wybierz —</option>
                            <optgroup label={meal.label}>
                              {fitting.map(option)}
                            </optgroup>
                            <optgroup label="Pozostałe">
                              {other.map(option)}
                            </optgroup>
                          </select>
                          {slot.recipe_id && <NavLink to={`/recipes/${slot.recipe_id}`}>{slot.title}</NavLink>}
                          <label style={{ display: "block" }}>
                            porcje{" "}
                            <input
                              type="number" min="0.5" step="0.5" key={slot.portions} defaultValue={slot.portions}
                              aria-label={`Porcje: ${name}`} style={{ width: 55 }}
                              onBlur={(e) => {
                                const portions = Number(e.target.value);
                                if (portions !== slot.portions) run(() => putSlot({ date, meal: meal.tag, portions }));
                              }}
                            />
                          </label>
                          {slot.has_wege && (
                            <label style={{ display: "block" }}>
                              <input
                                type="checkbox" checked={slot.wege} disabled={busy}
                                onChange={(e) => run(() => putSlot({ date, meal: meal.tag, wege: e.target.checked }))}
                              />{" "}
                              wege
                            </label>
                          )}
                        </>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};

export default MealPlan;
