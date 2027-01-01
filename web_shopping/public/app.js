// Phone view of the shopping list. The NAS writes `data` (the computed list); this page writes only
// `changes`, which the NAS takes over at the next synchronisation.
import { initializeApp } from "https://www.gstatic.com/firebasejs/13.5.1/firebase-app.js";
import { getAuth, GoogleAuthProvider, onAuthStateChanged, signInWithPopup }
  from "https://www.gstatic.com/firebasejs/13.5.1/firebase-auth.js";
import { collection, doc, FieldPath, initializeFirestore, onSnapshot, persistentLocalCache, updateDoc }
  from "https://www.gstatic.com/firebasejs/13.5.1/firebase-firestore.js";

const $ = (id) => document.getElementById(id);
const status = (text) => { $("status").textContent = text; };
let lists = new Map();
let selected = null;
let db;

const monday = () => {
  const day = new Date();
  day.setDate(day.getDate() - ((day.getDay() + 6) % 7));
  return [day.getFullYear(), day.getMonth() + 1, day.getDate()].map((n) => String(n).padStart(2, "0")).join("-");
};

const change = (name, fields) => {
  // Not awaited: offline the promise settles only after reconnecting, the list updates at once.
  const [first, ...rest] = Object.entries(fields).flatMap(([key, value]) => [new FieldPath("changes", name, key), value]);
  updateDoc(doc(db, "lists", selected), first, ...rest).catch((e) => status(`Nie zapisano: ${e.message}`));
};

const element = (tag, text, parent) => {
  const node = parent.appendChild(document.createElement(tag));
  if (text) node.textContent = text;
  return node;
};

const row = (ul, name, checked, text, own) => {
  const li = element("li", "", ul);
  if (checked) li.className = "done";
  const label = element("label", "", li);
  const box = element("input", "", label);
  box.type = "checkbox";
  box.checked = checked;
  box.onchange = () => change(name, { checked: box.checked });
  element("span", text, label);
  if (own) {
    const remove = element("button", "×", li);
    remove.setAttribute("aria-label", `Usuń: ${name}`);
    remove.onclick = () => change(name, { removed: true });
  }
};

const render = () => {
  const list = $("list");
  list.replaceChildren();
  const current = lists.get(selected);
  if (!current) return;
  const data = JSON.parse(current.data);
  const changes = current.changes || {};
  const isChecked = (name, fallback) => changes[name]?.checked ?? fallback;

  for (const category of new Set(data.items.map((i) => i.category))) {
    element("h2", category, list);
    const ul = element("ul", "", list);
    for (const item of data.items.filter((i) => i.category === category)) {
      row(ul, item.name, isChecked(item.name, item.checked), `${item.name} ${item.text}`.trim(), false);
    }
  }
  const own = new Map(data.own_items.map((i) => [i.name, i.checked]));
  for (const [name, value] of Object.entries(changes)) {
    if (value.own) own.set(name, false);
    if (value.removed) own.delete(name);
  }
  if (own.size) element("h2", "własne", list);
  const ul = element("ul", "", list);
  for (const [name, checked] of own) row(ul, name, isChecked(name, checked), name, true);
};

const showWeeks = () => {
  const weeks = [...lists.keys()].sort();
  if (!weeks.includes(selected)) selected = weeks.find((w) => w >= monday()) ?? weeks.at(-1) ?? null;
  $("week").replaceChildren(...weeks.map((week) => new Option(`tydzień od ${week}`, week, false, week === selected)));
};

$("week").onchange = (e) => { selected = e.target.value; render(); };
$("add").onsubmit = (e) => {
  e.preventDefault();
  const name = $("own").value.trim().replace(/\s+/g, " ").toLowerCase();
  if (name && selected) change(name, { own: true, removed: false });
  $("own").value = "";
};

const start = async () => {
  const app = initializeApp(await (await fetch("/__/firebase/init.json")).json());
  db = initializeFirestore(app, { localCache: persistentLocalCache() }, "shopping");
  const auth = getAuth(app);
  $("signin").onclick = () =>
    signInWithPopup(auth, new GoogleAuthProvider()).catch((e) => status(`Logowanie nieudane: ${e.message}`));
  let stop = null;
  onAuthStateChanged(auth, (user) => {
    stop?.();
    $("signin").hidden = !!user;
    $("app").hidden = true;
    if (!user) return status("Zaloguj się, aby zobaczyć listę.");
    stop = onSnapshot(
      collection(db, "lists"),
      { includeMetadataChanges: true },
      (snapshot) => {
        lists = new Map(snapshot.docs.map((d) => [d.id, d.data()]));
        $("app").hidden = false;
        showWeeks();
        render();
        const sentAt = lists.get(selected)?.sent_at;
        status(!selected ? "Nie ma jeszcze żadnej listy. Wyślij ją z Lenie."
          : snapshot.metadata.hasPendingWrites ? "Zmiany czekają na internet."
          : `${snapshot.metadata.fromCache ? "Bez połączenia. " : ""}Wysłana ${new Date(sentAt).toLocaleString("pl-PL")}.`);
      },
      (e) => status(`Brak dostępu do listy: ${e.message}`),
    );
  });
};

navigator.serviceWorker?.register("sw.js");
start().catch((e) => status(`Nie udało się uruchomić: ${e.message}`));
