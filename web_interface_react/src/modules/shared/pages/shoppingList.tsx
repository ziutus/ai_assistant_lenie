import React from "react";
import axios from "axios";
import { NavLink, useSearchParams } from "react-router-dom";
import { AuthorizationContext } from "../context/authorizationContext";
import { mondayOf, weekLabel } from "../utils/week";

// Shopping list of one week (GET /shopping_list). "Drukuj / zapisz PDF" uses the browser's print
// dialog; print CSS (styles/index.css, .shopping-print) leaves only the list.

interface Amount {
  unit: string;
  quantity: number;
}

export interface ShoppingItem {
  name: string;
  category: string;
  grams: number | null;
  ml: number | null;
  units: Amount[];
  pieces: Amount[];
  unquantified: boolean;
  needs_review: boolean;
  optional: boolean;
  checked: boolean;
  sources: { title: string; text: string }[];
}

interface ShoppingData {
  items: ShoppingItem[];
  own_items: { name: string; checked: boolean }[];
  dishes: { id: number; title: string; portions: number; servings_known: boolean; wege: boolean; extra_portions?: number }[];
  missing: { id: number; title: string }[];
  aliases: { alias: string; canonical: string }[];
  cloud?: boolean;
}

const number = (value: number) => String(value).replace(".", ",");

export const amountText = (item: ShoppingItem): string => {
  const parts: string[] = [];
  if (item.grams) {
    const about = item.pieces.map((p) => `${number(p.quantity)} ${p.unit}`).join(", ");
    parts.push(`${item.grams} g${about ? ` (ok. ${about})` : ""}`);
  }
  if (item.ml) parts.push(`${item.ml} ml`);
  parts.push(...item.units.map((u) => `${number(u.quantity)} ${u.unit}`));
  if (item.unquantified) parts.push(parts.length ? "trochę" : "do smaku");
  return parts.join(" + ");
};

const ShoppingList = () => {
  const { apiKey, apiUrl } = React.useContext(AuthorizationContext);
  const [searchParams] = useSearchParams();
  const week = mondayOf(searchParams.get("week"));
  const [data, setData] = React.useState<ShoppingData | null>(null);
  const [own, setOwn] = React.useState("");
  const [mergeFrom, setMergeFrom] = React.useState("");
  const [mergeInto, setMergeInto] = React.useState("");
  const [error, setError] = React.useState("");
  const [sent, setSent] = React.useState("");
  const [sending, setSending] = React.useState(false);
  const [version, setVersion] = React.useState(0);
  const headers = React.useMemo(() => ({ "x-api-key": `${apiKey}` }), [apiKey]);

  React.useEffect(() => {
    let cancelled = false;
    axios
      .get(`${apiUrl}/shopping_list`, { headers, params: { week } })
      .then((response) => !cancelled && setData(response.data))
      .catch((e) => !cancelled && setError(`Nie udało się pobrać listy: ${e.response?.data?.message || e.message}`));
    return () => {
      cancelled = true;
    };
  }, [week, apiUrl, headers, version]);

  React.useEffect(() => {
    // The browser proposes the page title as the PDF file name.
    const title = document.title;
    document.title = `Lista zakupów ${week}`;
    return () => {
      document.title = title;
    };
  }, [week]);

  const put = async (path: string, body: Record<string, unknown>) => {
    setError("");
    try {
      await axios.put(`${apiUrl}/shopping_list/${path}`, body, { headers });
      setVersion((v) => v + 1);
    } catch (e: any) {
      setError(`Nie udało się zapisać: ${e.response?.data?.message || e.message}`);
    }
  };

  const sync = async () => {
    setError("");
    setSent("");
    setSending(true);
    try {
      const response = await axios.post(`${apiUrl}/shopping_list/sync`, { week }, { headers });
      setSent(`Wysłano na telefon. Zmiany przejęte z telefonu: ${response.data.taken}.`);
      setVersion((v) => v + 1);
    } catch (e: any) {
      setError(`Nie udało się zsynchronizować: ${e.response?.data?.message || e.message}`);
    } finally {
      setSending(false);
    }
  };

  const categories = Array.from(new Set((data?.items ?? []).map((i) => i.category)));
  const row = (name: string, checked: boolean, content: React.ReactNode, title?: string) => (
    <li key={name} title={title} style={{ breakInside: "avoid", padding: "2px 0" }}>
      <label style={{ textDecoration: checked ? "line-through" : "none" }}>
        <input type="checkbox" checked={checked} onChange={(e) => put("item", { week, name, checked: e.target.checked })} />{" "}
        {content}
      </label>
    </li>
  );

  return (
    <div className="shopping-print" style={{ maxWidth: 760 }}>
      <p className="no-print"><NavLink to={`/meal-plan?week=${week}`}>← Plan posiłków</NavLink></p>
      <h2 style={{ marginBottom: 6 }}>Lista zakupów, {weekLabel(week)}</h2>
      <p className="no-print">
        <button className="button" type="button" onClick={() => window.print()}>Drukuj / zapisz PDF</button>{" "}
        {data?.cloud && (
          <button className="button" type="button" onClick={sync} disabled={sending}>
            {sending ? "Wysyłam…" : "Synchronizuj z telefonem"}
          </button>
        )}
      </p>
      {sent && <p className="no-print" role="status">{sent}</p>}
      {error && <p className="errorText">{error}</p>}
      {data && data.missing.length > 0 && (
        <p className="errorText">
          Brak rozpisanych składników, więc nie ma ich na liście: {data.missing.map((m) => m.title).join(", ")}.
        </p>
      )}
      {data && !data.items.length && !data.own_items.length && <p>Na ten tydzień nie ma jeszcze przepisów ani własnych pozycji.</p>}

      {categories.map((category) => (
        <section key={category}>
          <h3 style={{ marginTop: 14, marginBottom: 4 }}>{category}</h3>
          <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
            {data!.items.filter((i) => i.category === category).map((item) =>
              row(
                item.name, item.checked,
                <>
                  <strong>{item.name}</strong> {amountText(item)}
                  {item.optional && " (opcjonalnie)"}
                  {item.needs_review && <span title="Ilość do sprawdzenia w przepisie"> ⚠️</span>}
                </>,
                item.sources.map((s) => `${s.title}: ${s.text}`).join("\n"),
              ),
            )}
          </ul>
        </section>
      ))}

      {data && (
        <>
          <h3 style={{ marginTop: 14, marginBottom: 4 }}>własne</h3>
          <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
            {data.own_items.map((item) =>
              row(item.name, item.checked, (
                <>
                  {item.name}{" "}
                  <button type="button" className="button no-print" aria-label={`Usuń: ${item.name}`}
                    onClick={() => put("item", { week, name: item.name, remove: true })}>×</button>
                </>
              )),
            )}
          </ul>
          <form
            className="no-print"
            onSubmit={(e) => {
              e.preventDefault();
              if (own.trim()) put("item", { week, name: own, own: true }).then(() => setOwn(""));
            }}
          >
            <input value={own} onChange={(e) => setOwn(e.target.value)} placeholder="np. kawa" aria-label="Własna pozycja" />{" "}
            <button className="button" type="submit">Dodaj</button>
          </form>

          <h3 style={{ marginTop: 14, marginBottom: 4 }}>Dania w tym tygodniu</h3>
          <ul>
            {data.dishes.map((d) => (
              <li key={`${d.id}-${d.wege}`}>
                {d.title}{d.wege ? " (wege)" : ""}: porcji {number(d.portions)}
                {!d.servings_known && " (przepis nie podaje liczby porcji, liczę jak 1)"}
                {!!d.extra_portions && (
                  <span className="no-print">
                    {" "}(w tym dodane z przepisu: {number(d.extra_portions)}){" "}
                    <button type="button" className="button" aria-label={`Zdejmij z listy: ${d.title}`}
                      onClick={() => put("dish", { week, recipe_id: d.id, remove: true })}>Zdejmij z listy</button>
                  </span>
                )}
              </li>
            ))}
          </ul>

          <details className="no-print" style={{ marginTop: 14 }}>
            <summary>Scal nazwy produktów</summary>
            <p style={{ color: "#667" }}>Gdy ten sam produkt występuje dwa razy pod różnymi nazwami. Działa na wszystkie tygodnie.</p>
            {[["Produkt", mergeFrom, setMergeFrom] as const, ["scal do", mergeInto, setMergeInto] as const].map(
              ([label, value, set]) => (
                <label key={label} style={{ marginRight: 10 }}>
                  {label}{" "}
                  <select value={value} onChange={(e) => set(e.target.value)}>
                    <option value="">— wybierz —</option>
                    {data.items.map((i) => <option key={i.name} value={i.name}>{i.name}</option>)}
                  </select>
                </label>
              ),
            )}
            <button
              className="button" type="button" disabled={!mergeFrom || !mergeInto || mergeFrom === mergeInto}
              onClick={() =>
                put("alias", { alias: mergeFrom, canonical: mergeInto }).then(() => setMergeFrom(""))
              }
            >
              Scal
            </button>
            <ul>
              {data.aliases.map((a) => (
                <li key={a.alias}>
                  {a.alias} → {a.canonical}{" "}
                  <button type="button" className="button" onClick={() => put("alias", { alias: a.alias, canonical: "" })}>Cofnij</button>
                </li>
              ))}
            </ul>
          </details>
        </>
      )}
    </div>
  );
};

export default ShoppingList;
