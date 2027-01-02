import { ModelCatalogWarning } from "../../pages/llmModels";
import React from "react";
import classes from "./layout.module.css";
import { lenie_version } from "../../constants/variables";
import { NavLink, useLocation } from "react-router-dom";
import axios from "axios";
import { AuthorizationContext } from "../../context/authorizationContext";

interface SideNavigationProps {
  isMenuOpen: boolean;
  closeMenuOnMobile: () => void;
}

const MOBILE_BREAKPOINT = 768;
const OPEN_GROUPS_KEY = "lenie_menuOpenGroups";

type MenuItem = { to: string; label: string; end?: boolean };
type ExternalItem = { href: string; label: string };

// The web interfaces of the other NAS services share the host of the API address.
const serviceLinks = (apiUrl: string): ExternalItem[] => {
  try {
    const { hostname } = new URL(apiUrl);
    return [
      { href: `http://${hostname}:3030`, label: "Grafana" },
      { href: `http://${hostname}:9090`, label: "Prometheus" },
      { href: `http://${hostname}:9428/select/vmui/`, label: "VictoriaLogs" },
      { href: `http://${hostname}:9001`, label: "MinIO" },
      { href: `http://${hostname}:8210/ui/`, label: "Vault" },
      { href: `http://${hostname}:8550`, label: "Registry UI" },
    ];
  } catch {
    return [];
  }
};

const NEW_DOCUMENT_ITEMS: MenuItem[] = [
  { to: "/link", label: "Link" },
  { to: "/webpage", label: "Strona WWW (Alfa)" },
  { to: "/movie", label: "Film (Alfa)" },
  { to: "/youtube", label: "YouTube (Alfa)" },
  { to: "/email", label: "Email (Alfa)" },
  { to: "/upload-file", label: "Plik (Alfa)" },
];

const MENU_GROUPS: { name: string; items: MenuItem[] }[] = [
  {
    name: "Geopolityka",
    items: [
      { to: "/geopolitics", label: "Mapa i relacje" },
      { to: "/control-questions", label: "Pytania kontrolne" },
      { to: "/world-events", label: "Wydarzenia świata" },
      { to: "/persons", label: "Osoby" },
      { to: "/organizations", label: "Organizacje" },
      { to: "/places", label: "Miejsca" },
      { to: "/concepts", label: "Pojęcia i ideologie" },
      { to: "/products", label: "Produkty i systemy" },
      { to: "/text-analyses", label: "Analizy PR i perswazji" },
      { to: "/information-sources", label: "Źródła informacji" },
    ],
  },
  {
    name: "Wiedza IT",
    items: [
      { to: "/tool-recommendations", label: "Radar narzędzi" },
      { to: "/tools", label: "Spis narzędzi" },
    ],
  },
  {
    name: "Wiedza inna",
    items: [
      { to: "/topics", label: "Tematy" },
      { to: "/sources", label: "Źródła wiedzy" },
      { to: "/project-cards", label: "Karty projektów" },
      { to: "/company-registry", label: "Rejestr firm" },
    ],
  },
  {
    name: "Dieta",
    items: [
      { to: "/recipes", label: "Przepisy" },
      { to: "/meal-plan", label: "Plan posiłków", end: true },
      { to: "/meal-plan/shopping", label: "Lista zakupów" },
    ],
  },
  {
    name: "Kontakty",
    items: [
      { to: "/contacts", label: "Kontakty", end: true },
      { to: "/contacts/duplicates", label: "Duplikaty kontaktów" },
      { to: "/contact-events", label: "Wydarzenia kontaktów" },
      { to: "/contact-birthdays", label: "Urodziny" },
      { to: "/chats", label: "Rozmowy" },
      { to: "/whatsapp-groups", label: "Grupy WhatsApp" },
    ],
  },
  {
    name: "NER i porządki",
    items: [
      { to: "/persons-review", label: "Przegląd osób" },
      { to: "/ner-corrections", label: "Poprawki NER" },
      { to: "/ner-gazetteer", label: "Gazetteer NER" },
      { to: "/dictionaries", label: "Słowniki poprawek" },
      { to: "/ner-decisions", label: "Decyzje NER" },
      { to: "/chapter-groups", label: "Kategorie fragmentów" },
      { to: "/content-groups", label: "Zarządzanie tematami" },
      { to: "/feed-review-reasons", label: "Powody pominięcia" },
      { to: "/feeds", label: "Feedy" },
    ],
  },
  {
    name: "System",
    items: [
      { to: "/llm-models", label: "Modele LLM" },
      { to: "/costs", label: "Wydatki łącznie" },
      { to: "/llm-costs", label: "Koszty LLM" },
      { to: "/cloud-costs/gcp", label: "Koszty Google Cloud" },
      { to: "/prompt-templates", label: "Prompty LLM" },
      { to: "/llm-analysis", label: "Analizy LLM" },
      { to: "/service-status", label: "Status usług" },
      { to: "/jobs", label: "Joby" },
      { to: "/scheduler", label: "Scheduler" },
      { to: "/stats", label: "Statystyki" },
      { to: "/connect", label: "Ustawienia" },
    ],
  },
];

const matches = (pathname: string, item: MenuItem) => pathname === item.to || pathname.startsWith(`${item.to}/`);

const readOpenGroups = (): string[] => {
  try {
    const stored = JSON.parse(localStorage.getItem(OPEN_GROUPS_KEY) ?? "[]");
    return Array.isArray(stored) ? stored : [];
  } catch {
    return [];
  }
};

const mainLinkClass = ({ isActive }: { isActive: boolean }) => (isActive ? classes.activeLink : classes.link);
const subLinkClass = ({ isActive }: { isActive: boolean }) =>
  `${classes.subLink} ${isActive ? classes.activeLink : classes.link}`;

interface MenuGroupProps {
  name: string;
  items: MenuItem[];
  externalItems?: ExternalItem[];
  isOpen: boolean;
  onToggle: () => void;
}

const MenuGroup = ({ name, items, externalItems = [], isOpen, onToggle }: MenuGroupProps) => (
  <details open={isOpen}>
    <summary
      className={classes.groupSummary}
      onClick={(e) => {
        // The state is ours, and a click on a header must not close the menu on a phone.
        e.preventDefault();
        e.stopPropagation();
        onToggle();
      }}
    >
      {isOpen ? "▾" : "▸"} {name}
    </summary>
    <div className={classes.subLinkBox}>
      {items.map(({ to, label, end }) => (
        <NavLink key={to} to={to} end={end} className={subLinkClass}>
          {label}
        </NavLink>
      ))}
      {externalItems.map(({ href, label }) => (
        <a key={href} href={href} className={`${classes.subLink} ${classes.link}`} target="_blank" rel="noopener noreferrer">
          {label} ↗
        </a>
      ))}
    </div>
  </details>
);

const SideNavigation = ({ isMenuOpen, closeMenuOnMobile }: SideNavigationProps) => {
  const { pathname } = useLocation();
  const { apiUrl } = React.useContext(AuthorizationContext);
  const activeGroup = [{ name: "Nowy dokument", items: NEW_DOCUMENT_ITEMS }, ...MENU_GROUPS]
    .find((group) => group.items.some((item) => matches(pathname, item)))?.name;
  const [openGroups, setOpenGroups] = React.useState<string[]>(readOpenGroups);

  // Entering a page opens its group; the reader may still fold it afterwards.
  React.useEffect(() => {
    if (activeGroup) setOpenGroups((open) => (open.includes(activeGroup) ? open : [...open, activeGroup]));
  }, [activeGroup, pathname]);

  const toggle = (name: string) => {
    const next = openGroups.includes(name) ? openGroups.filter((group) => group !== name) : [...openGroups, name];
    setOpenGroups(next);
    localStorage.setItem(OPEN_GROUPS_KEY, JSON.stringify(next));
  };

  const group = (name: string, items: MenuItem[]) => (
    <MenuGroup
      key={name}
      name={name}
      items={items}
      externalItems={name === "System" ? serviceLinks(apiUrl) : undefined}
      isOpen={openGroups.includes(name)}
      onToggle={() => toggle(name)}
    />
  );

  return (
    <aside className={`${classes.sideNavigation} ${isMenuOpen ? classes.menuOpen : classes.menuClosed}`}>
      <div className={classes.logo}>
        <h1>Lenie</h1>
        <span>v{lenie_version}</span>
      </div>
      <nav className={classes.linksContent} onClick={closeMenuOnMobile}>
        <NavLink to="/list" className={mainLinkClass}>Dokumenty</NavLink>
        <NavLink to="/search" className={mainLinkClass}>Szukaj</NavLink>
        {group("Nowy dokument", NEW_DOCUMENT_ITEMS)}
        <NavLink to="/feed-review" className={mainLinkClass}>Kuracja feedów</NavLink>
        <div className={classes.groupList}>{MENU_GROUPS.map(({ name, items }) => group(name, items))}</div>
      </nav>
    </aside>
  );
};

interface LayoutProps {
  children: React.ReactNode;
}

type CloudFerroStatus = { status: "warning" | "down"; failures: number; last_error_code: string | null };

const DependencyWarning = () => {
  const { apiUrl, apiKey } = React.useContext(AuthorizationContext);
  const [alert, setAlert] = React.useState<CloudFerroStatus | null>(null);
  React.useEffect(() => {
    let cancelled = false;
    const check = async () => {
      try {
        const response = await axios.get(`${apiUrl}/service_status`, { headers: { "x-api-key": apiKey ?? "" } });
        const cloudferro = response.data.services?.find((service: any) => service.id === "cloudferro" || service.id === "cloudferro_llm");
        if (!cancelled) setAlert(cloudferro && ["warning", "down"].includes(cloudferro.status) ? cloudferro : null);
      } catch { /* The page itself stays usable while status is unavailable. */ }
    };
    void check();
    const timer = window.setInterval(() => void check(), 60_000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [apiKey, apiUrl]);
  if (!alert) return null;
  const unavailable = alert.status === "down";
  return <div style={{ marginBottom: 12, padding: "10px 12px", borderRadius: 6, border: `1px solid ${unavailable ? "#fca5a5" : "#fcd34d"}`, background: unavailable ? "#fef2f2" : "#fffbeb", color: unavailable ? "#991b1b" : "#92400e" }}>
    <strong>{unavailable ? "CloudFerro nie odpowiada" : "CloudFerro zgłasza błędy"}.</strong>{" "}
    Automatyczne etapy LLM i embeddingów mogą czekać na timeout; backend pozostaje dostępny.
    {alert.last_error_code ? ` Ostatni błąd: ${alert.last_error_code}.` : ""} {alert.failures} błędów w ostatnim oknie. {" "}
    <NavLink to="/service-status" style={{ color: "inherit", fontWeight: 700 }}>Zobacz status usług</NavLink>
  </div>;
};

const Layout = ({ children }: LayoutProps) => {
    const [isMenuOpen, setIsMenuOpen] = React.useState(false);
    const toggleMenu = () => setIsMenuOpen(!isMenuOpen);
    const closeMenuOnMobile = () => {
        if (window.innerWidth <= MOBILE_BREAKPOINT) {
            setIsMenuOpen(false);
        }
    };

    return (
        <main>
            <div className={classes.topBar} aria-hidden="true" />
            <button className={classes.hamburger} onClick={toggleMenu}>
                &#9776;
            </button>
            <SideNavigation isMenuOpen={isMenuOpen} closeMenuOnMobile={closeMenuOnMobile} />
            <div
                className={`${classes.scrim} ${isMenuOpen ? classes.scrimOpen : ""}`}
                onClick={() => setIsMenuOpen(false)}
            />
            <div className={classes.content}>
                <DependencyWarning />
                <ModelCatalogWarning />
                {children}
                <footer className={classes.footer}>Lenie · frontend v{lenie_version}</footer>
            </div>
        </main>
    );
};
(Layout as any).SideNavigation = SideNavigation;

export default Layout;
