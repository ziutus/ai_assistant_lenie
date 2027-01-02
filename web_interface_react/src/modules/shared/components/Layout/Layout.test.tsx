import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";

vi.mock("axios", () => ({ default: { get: vi.fn().mockResolvedValue({ data: { services: [] } }) } }));
import Layout from "./Layout";
import { lenie_version } from "../../constants/variables";
import { AuthorizationContext } from "../../context/authorizationContext";

it("shows the frontend version in a footer under every page", () => {
  render(
    <MemoryRouter>
      <AuthorizationContext.Provider value={{ apiUrl: "http://api.test", apiKey: "k" } as never}>
        <Layout><p>Zawartość strony</p></Layout>
      </AuthorizationContext.Provider>
    </MemoryRouter>,
  );
  const footer = screen.getByRole("contentinfo");
  expect(footer.textContent).toContain(`frontend v${lenie_version}`);
  expect(footer.previousElementSibling?.textContent).toContain("Zawartość strony");
});

const renderAt = (path: string) => render(
  <MemoryRouter initialEntries={[path]}>
    <AuthorizationContext.Provider value={{ apiUrl: "http://api.test", apiKey: "k" } as never}>
      <Layout><p>Strona</p></Layout>
    </AuthorizationContext.Provider>
  </MemoryRouter>,
);
const groupOf = (name: RegExp) => screen.getByText(name, { selector: "summary" }).closest("details")!;

it("opens only the menu group of the current page", () => {
  localStorage.clear();
  renderAt("/recipes/5");
  expect(groupOf(/Dieta/).open).toBe(true);
  expect(groupOf(/Geopolityka/).open).toBe(false);
  expect(groupOf(/System/).open).toBe(false);
});

it("remembers which menu groups the reader unfolded", () => {
  localStorage.clear();
  const first = renderAt("/list");
  fireEvent.click(screen.getByText(/Kontakty/, { selector: "summary" }));
  expect(groupOf(/Kontakty/).open).toBe(true);
  first.unmount();
  renderAt("/list");
  expect(groupOf(/Kontakty/).open).toBe(true);
});

it("links the services of the API host in the System group", () => {
  localStorage.clear();
  renderAt("/jobs");
  const links = {
    Grafana: ":3030",
    Prometheus: ":9090",
    VictoriaLogs: ":9428/select/vmui/",
    MinIO: ":9001",
    Vault: ":8210/ui/",
    "Registry UI": ":8550",
  };
  for (const [name, address] of Object.entries(links)) {
    expect(screen.getByRole("link", { name: new RegExp(name) }).getAttribute("href")).toBe(`http://api.test${address}`);
  }
});
