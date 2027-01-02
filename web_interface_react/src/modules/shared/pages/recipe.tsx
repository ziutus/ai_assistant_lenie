import React from "react";
import axios from "axios";
import { NavLink, useParams } from "react-router-dom";
import { AuthorizationContext } from "../context/authorizationContext";
import AddToMealPlan from "../components/AddToMealPlan/addToMealPlan";
import AddToShoppingList from "../components/AddToShoppingList/addToShoppingList";
import RecipeRating, { type Rating } from "../components/RecipeRating/recipeRating";

// One recipe (GET /recipes/:id): ingredients, method and where the meal plan
// of the source book serves it. The text is the same Document as in /list and
// /read; the edit form lives at /text/:id.

interface Product {
  line_no: number;
  raw_text: string;
  name: string;
  quantity: number | null;
  quantity_max: number | null;
  unit: string | null;
  grams: number | null;
  category: string;
  variant: "main" | "alternative" | "wege";
  optional: boolean;
  needs_review: boolean;
  review_reason: string | null;
}

const variantLabel = { main: "", alternative: "zamiennik", wege: "wersja wege" };

const amount = (p: Product) =>
  p.quantity === null ? "—" : `${p.quantity}${p.quantity_max === null ? "" : `–${p.quantity_max}`} ${p.unit ?? ""}`.trim();

interface RecipeDetail {
  id: number;
  title: string;
  tags: string[];
  byline: string | null;
  note: string | null;
  servings: string | null;
  meals: string[];
  section: string | null;
  nutrition: string | null;
  notes: string[];
  ingredients: { text: string; label: boolean }[];
  method: string[];
  menu_slots: string[];
  products?: Product[];
  photos?: { url: string; thumb_url: string; caption: string | null }[];
  ratings?: Rating[];
  can_rate?: boolean;
}

const sectionTitle: React.CSSProperties = { marginTop: 18, marginBottom: 6 };

const cell: React.CSSProperties = { padding: "2px 10px 2px 0", borderBottom: "1px solid #eee" };

const Recipe = () => {
  const { id } = useParams();
  const { apiKey, apiUrl } = React.useContext(AuthorizationContext);
  const [recipe, setRecipe] = React.useState<RecipeDetail | null>(null);
  const [isLoading, setIsLoading] = React.useState(true);
  const [error, setError] = React.useState("");

  React.useEffect(() => {
    let cancelled = false;
    const headers = { "Content-Type": "application/json", "x-api-key": `${apiKey}` };
    const load = async () => {
      setIsLoading(true);
      setError("");
      try {
        const response = await axios.get(`${apiUrl}/recipes/${id}`, { headers });
        if (!cancelled) setRecipe(response.data.recipe);
      } catch (e: any) {
        if (cancelled) return;
        console.error("Error fetching recipe", e);
        setError(`Nie udało się pobrać przepisu: ${e.response?.data?.message || e.message}`);
      }
      setIsLoading(false);
    };
    load();
    return () => {
      cancelled = true;
    };
  }, [id, apiUrl, apiKey]);

  return (
    <div style={{ maxWidth: 760 }}>
      <p><NavLink to="/recipes">← Wszystkie przepisy</NavLink></p>
      {isLoading && <div className={"loader"}></div>}
      {error && <p className={"errorText"}>{error}</p>}
      {recipe && (
        <>
          <h2 style={{ marginBottom: 6 }}>{recipe.title}</h2>
          <div style={{ color: "#667", marginBottom: 8 }}>
            {[recipe.servings && `porcje: ${recipe.servings}`, recipe.meals.length && recipe.meals.join(", "), recipe.section]
              .filter(Boolean)
              .join(" · ")}
          </div>
          <AddToMealPlan key={`plan-${recipe.id}`} recipeId={recipe.id} tags={recipe.tags} />
          <AddToShoppingList
            key={`shopping-${recipe.id}`} recipeId={recipe.id} tags={recipe.tags} servings={recipe.servings}
            hasProducts={Boolean(recipe.products?.length)}
          />
          {(recipe.photos ?? []).map((photo) => (
            <img
              key={photo.url} src={photo.url} alt={photo.caption ?? recipe.title}
              style={{ width: "100%", maxWidth: 420, borderRadius: 8, margin: "8px 0" }}
            />
          ))}
          {recipe.nutrition && <p style={{ fontStyle: "italic" }}>{recipe.nutrition}</p>}
          {recipe.notes.map((note, index) => (
            <blockquote key={index} style={{ margin: "8px 0", paddingLeft: 12, borderLeft: "3px solid #cbd5e1" }}>
              {note}
            </blockquote>
          ))}

          <h3 style={sectionTitle}>Składniki</h3>
          <ul style={{ margin: 0, paddingLeft: 20 }}>
            {recipe.ingredients.map((item, index) =>
              item.label ? (
                <li key={index} style={{ listStyle: "none", marginLeft: -20, marginTop: 8, fontWeight: 600 }}>{item.text}</li>
              ) : (
                <li key={index}>{item.text}</li>
              ),
            )}
          </ul>

          {(recipe.products ?? []).length > 0 && (
            <details style={{ marginTop: 12 }}>
              <summary>Składniki do listy zakupów ({recipe.products!.length})</summary>
              <table style={{ borderCollapse: "collapse", marginTop: 8 }}>
                <thead>
                  <tr style={{ textAlign: "left" }}>
                    {["Produkt", "Ilość", "Gramy / ml", "Dział", "Uwagi"].map((h) => <th key={h} style={cell}>{h}</th>)}
                  </tr>
                </thead>
                <tbody>
                  {recipe.products!.map((p, index) => (
                    <tr key={index} title={p.raw_text}>
                      <td style={cell}>{p.name}</td>
                      <td style={cell}>{amount(p)}</td>
                      <td style={cell}>{p.grams ?? "—"}</td>
                      <td style={cell}>{p.category}</td>
                      <td style={cell}>
                        {[variantLabel[p.variant], p.optional && "opcjonalnie", p.needs_review && `do sprawdzenia: ${p.review_reason}`]
                          .filter(Boolean)
                          .join(", ")}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </details>
          )}

          {recipe.method.length > 0 && (
            <>
              <h3 style={sectionTitle}>Przygotowanie</h3>
              {recipe.method.map((paragraph, index) => (
                <p key={index} style={{ lineHeight: 1.5 }}>{paragraph}</p>
              ))}
            </>
          )}

          {recipe.menu_slots.length > 0 && (
            <>
              <h3 style={sectionTitle}>W jadłospisie</h3>
              <ul style={{ margin: 0, paddingLeft: 20 }}>
                {recipe.menu_slots.map((slot) => <li key={slot}>{slot}</li>)}
              </ul>
            </>
          )}

          <p style={{ color: "#667", marginTop: 20 }}>
            {[recipe.byline, recipe.note].filter(Boolean).join(" · ")}
            {" · "}
            <NavLink to={`/text/${recipe.id}`}>edytuj dokument</NavLink>
          </p>

          {/* Content first, the opinion last (AGENTS.md). */}
          {recipe.ratings && (
            <>
              <h3 style={sectionTitle}>Ocena</h3>
              <RecipeRating key={`rating-${recipe.id}`} recipeId={recipe.id} initial={recipe.ratings} canRate={Boolean(recipe.can_rate)} />
            </>
          )}
        </>
      )}
    </div>
  );
};

export default Recipe;
