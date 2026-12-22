import React from "react";
import axios from "axios";
import { Link, useParams } from "react-router-dom";
import { AuthorizationContext } from "../context/authorizationContext";
import SkillHint from "../components/SkillHint";

interface ProductDocument {
  id: number; title: string | null; mentions: number; entity_id: number;
  document_type: string | null; ingested_at: string | null; product_name: string;
}

interface ProductRef { id: number; name: string }
interface ProductInfo {
  name: string;
  product_id: number | null;
  description: string | null;
  variants: string[];
  mentions: number;
  document_count: number;
  documents: ProductDocument[];
  aliases: { id: number; alias: string }[];
  ancestors: ProductRef[];
  parent: ProductRef | null;
  siblings: ProductRef[];
  children: { name: string; product_id: number }[];
}

const ProductLink = ({ name }: { name: string }) => <Link to={`/products/${encodeURIComponent(name)}`}>{name}</Link>;

const ProductDetailContent = ({ name }: { name: string }) => {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const headers = React.useMemo(() => ({ "x-api-key": apiKey ?? "" }), [apiKey]);
  const [product, setProduct] = React.useState<ProductInfo | null>(null);
  const [isLoading, setIsLoading] = React.useState(false);
  const [error, setError] = React.useState("");
  const [isEditing, setIsEditing] = React.useState(false);
  const [draft, setDraft] = React.useState("");
  const [isSaving, setIsSaving] = React.useState(false);
  const [reload, setReload] = React.useState(0);
  const [parentName, setParentName] = React.useState("");
  const [childName, setChildName] = React.useState("");

  React.useEffect(() => {
    let cancelled = false;
    setIsLoading(true);
    setError("");
    axios.get(`${apiUrl}/entity_product`, { headers, params: { name } })
      .then((response) => {
        if (cancelled) return;
        setProduct(response.data);
        setParentName(response.data.parent?.name ?? "");
      })
      .catch((reason: any) => {
        if (!cancelled) {
          setProduct(null);
          setError(`Nie udało się pobrać produktu: ${reason.response?.data?.message || reason.message}`);
        }
      })
      .finally(() => { if (!cancelled) setIsLoading(false); });
    return () => { cancelled = true; };
  }, [apiUrl, headers, name, reload]);

  const saveDescription = async () => {
    if (!product) return;
    setIsSaving(true);
    setError("");
    try {
      const response = await axios.put(`${apiUrl}/entity_product/description`,
        { name: product.name, description: draft }, { headers });
      setProduct({ ...product, description: response.data.description ?? null,
        product_id: response.data.product_id ?? product.product_id });
      setIsEditing(false);
    } catch (reason: any) {
      setError(`Nie udało się zapisać opisu: ${reason.response?.data?.message || reason.message}`);
    } finally {
      setIsSaving(false);
    }
  };

  const register = async (name: string, parentId?: number) => {
    const response = await axios.post(`${apiUrl}/products`, { name, parent_id: parentId }, { headers });
    return response.data.product as ProductRef & { parent_id: number | null };
  };

  const editFamily = async (action: "parent" | "detach" | "child") => {
    if (!product) return;
    setIsSaving(true);
    setError("");
    try {
      if (action === "parent") {
        const name = parentName.trim();
        if (name.localeCompare(product.name, "pl", { sensitivity: "accent" }) === 0) {
          throw new Error("Produkt nie może należeć do samego siebie.");
        }
        const parent = await register(name);
        if (product.product_id) {
          await axios.patch(`${apiUrl}/products/${product.product_id}`, { parent_id: parent.id }, { headers });
        } else {
          const current = await register(product.name, parent.id);
          if (current.parent_id !== parent.id) {
            await axios.patch(`${apiUrl}/products/${current.id}`, { parent_id: parent.id }, { headers });
          }
        }
      } else if (action === "detach" && product.product_id) {
        await axios.patch(`${apiUrl}/products/${product.product_id}`, { parent_id: null }, { headers });
      } else if (action === "child") {
        const parentId = product.product_id ?? (await register(product.name)).id;
        const child = await register(childName.trim(), parentId);
        if (child.parent_id !== parentId) {
          throw new Error("Ta nazwa jest już w rejestrze. Możesz zmienić rodzinę na stronie tego produktu.");
        }
        setChildName("");
      }
      setReload((value) => value + 1);
    } catch (reason: any) {
      setError(`Nie udało się zmienić rodziny: ${reason.response?.data?.message || reason.message}`);
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div>
      <nav aria-label="Ścieżka produktu" style={{ marginBottom: 6 }}>
        <Link to="/products">← Produkty i systemy</Link>
        {product?.ancestors?.map((ancestor) => (
          <React.Fragment key={ancestor.id}> / <ProductLink name={ancestor.name} /></React.Fragment>
        ))}
      </nav>
      {isLoading && <p style={{ color: "#64748b" }}>Wczytuję…</p>}
      {error && <p role="alert" style={{ color: "#a33" }}>{error}</p>}
      {product && (
        <>
          <h2 style={{ marginBottom: 4 }}>🛰️ {product.name}</h2>
          <p style={{ color: "#64748b", marginTop: 0 }}>
            {product.document_count ?? new Set(product.documents.map((doc) => doc.id)).size} dok. · {product.mentions} wzmianek
          </p>

          <section aria-label="Opis produktu" style={{ marginBottom: 16 }}>
            <h3 style={{ marginBottom: 4 }}>Opis
              <SkillHint skill="/lenie-product-enrich" command={`/lenie-product-enrich /products/${encodeURIComponent(product.name)}`}>
                Skill czyta rozdział, w którym pada nazwa, sprawdza fakty w sieci i proponuje opis do akceptacji.
              </SkillHint>
            </h3>
            {isEditing ? (
              <div>
                <textarea aria-label="Opis produktu" rows={5} maxLength={2000} value={draft}
                  onChange={(event) => setDraft(event.target.value)} style={{ width: "100%", maxWidth: 720 }} />
                <div style={{ display: "flex", gap: 8, marginTop: 6 }}>
                  <button type="button" className="button" disabled={isSaving} onClick={saveDescription}>Zapisz</button>
                  <button type="button" className="button" disabled={isSaving} onClick={() => setIsEditing(false)}>Anuluj</button>
                </div>
              </div>
            ) : (
              <div>
                <p style={{ margin: "4px 0", whiteSpace: "pre-wrap", color: product.description ? undefined : "#94a3b8" }}>
                  {product.description || "Brak opisu."}
                </p>
                <button type="button" className="button"
                  disabled={isSaving} onClick={() => { setDraft(product.description ?? ""); setIsEditing(true); }}>
                  {product.description ? "Edytuj opis" : "Dodaj opis"}
                </button>
              </div>
            )}
          </section>

          <section aria-label="Rodzina" style={{ marginBottom: 16 }}>
            <h3 style={{ marginBottom: 4 }}>Rodzina</h3>
            {!product.parent && Boolean(product.children?.length) && (
              <p>Samo „{product.name}” w dokumencie oznacza jedyny wymieniony tam model.</p>
            )}
            {Boolean(product.children?.length) && (
              <ul aria-label="Modele i wersje">
                {product.children.map((child) => <li key={child.product_id}><ProductLink name={child.name} /></li>)}
              </ul>
            )}
            {Boolean(product.siblings?.length) && (
              <>
                <h4>Inne produkty w tej rodzinie</h4>
                <ul>
                  {product.siblings.map((sibling) => <li key={sibling.id}><ProductLink name={sibling.name} /></li>)}
                </ul>
              </>
            )}
            <form onSubmit={(event) => { event.preventDefault(); void editFamily("parent"); }}>
              <label>Nazwa produktu nadrzędnego{" "}
                <input value={parentName} maxLength={200} onChange={(event) => setParentName(event.target.value)} />
              </label>{" "}
              <button type="submit" className="button" disabled={isSaving || isLoading || !parentName.trim()}>
                Zapisz rodzinę
              </button>{" "}
              {product.parent && (
                <button type="button" className="button" disabled={isSaving || isLoading}
                  onClick={() => void editFamily("detach")}>Odłącz od rodziny</button>
              )}
            </form>
            <form style={{ marginTop: 8 }} onSubmit={(event) => { event.preventDefault(); void editFamily("child"); }}>
              <label>Nazwa modelu{" "}
                <input value={childName} maxLength={200} onChange={(event) => setChildName(event.target.value)} />
              </label>{" "}
              <button type="submit" className="button" disabled={isSaving || isLoading || !childName.trim()}>
                Dodaj model
              </button>
            </form>
          </section>

          {Boolean(product.aliases?.length) && (
            <section aria-label="Aliasy" style={{ marginBottom: 16 }}>
              <h3 style={{ marginBottom: 4 }}>Aliasy</h3>
              <p style={{ margin: 0 }}>{product.aliases.map((alias) => alias.alias).join(", ")}</p>
            </section>
          )}

          {product.variants.length > 0 && (
            <section aria-label="Pisownie" style={{ marginBottom: 16 }}>
              <h3 style={{ marginBottom: 4 }}>Pisownie w tekstach</h3>
              <p style={{ margin: 0 }}>{product.variants.join(", ")}</p>
            </section>
          )}

          <section aria-label="Dokumenty">
            <h3 style={{ marginBottom: 4 }}>Dokumenty</h3>
            <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
              {product.documents.map((document) => (
                <li key={document.entity_id} style={{ padding: "6px 10px", marginBottom: 6, border: "1px solid #e2e8f0", borderRadius: 6, background: "#fff" }}>
                  <Link to={`/webpage/${document.id}`}>{document.title || `Dokument ${document.id}`}</Link>{" "}
                  <span style={{ color: "#64748b", fontSize: "0.85em" }}>
                    {document.product_name && <><ProductLink name={document.product_name} /> · </>}
                    ×{document.mentions}{document.document_type ? ` · ${document.document_type}` : ""}
                    {document.ingested_at ? ` · ${document.ingested_at.slice(0, 10)}` : ""}
                  </span>{" "}
                  <Link to={`/ner/${document.id}`} style={{ fontSize: "0.85em" }}>NER</Link>
                </li>
              ))}
            </ul>
          </section>
        </>
      )}
    </div>
  );
};

const ProductDetail = () => {
  const { name = "" } = useParams();
  return <ProductDetailContent key={name} name={name} />;
};

export default ProductDetail;
