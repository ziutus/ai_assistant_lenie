import { render, screen } from "@testing-library/react";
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
