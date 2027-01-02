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

it("links the monitoring tools of the API host in the System group", () => {
  localStorage.clear();
  renderAt("/jobs");
  expect(screen.getByRole("link", { name: /Grafana/ }).getAttribute("href")).toBe("http://api.test:3030");
  expect(screen.getByRole("link", { name: /Prometheus/ }).getAttribute("href")).toBe("http://api.test:9090");
});
