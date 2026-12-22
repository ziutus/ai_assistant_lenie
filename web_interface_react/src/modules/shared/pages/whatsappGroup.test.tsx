import React from "react";
import axios from "axios";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { AuthorizationContext } from "../context/authorizationContext";
import WhatsappGroup from "./whatsappGroup";

vi.mock("axios");

const response = {
  group: { name: "Testowa", last_synced_at: null },
  members: [],
  total: 0,
  summary: { active: 0, in_contacts: 0, missing: 0, unverified: 0 },
};

const renderPage = (url = "/whatsapp-groups/1") => render(
  <AuthorizationContext.Provider value={{ apiUrl: "/api", apiKey: "k" } as never}>
    <MemoryRouter initialEntries={[url]}>
      <Routes><Route path="/whatsapp-groups/:id" element={<WhatsappGroup />} /></Routes>
    </MemoryRouter>
  </AuthorizationContext.Provider>,
);
const lastParams = () => {
  const calls = vi.mocked(axios.get).mock.calls;
  return calls[calls.length - 1][1]!.params;
};

afterEach(() => { window.localStorage.clear(); vi.clearAllMocks(); });

it("remembers the chosen number of members per page", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: response });
  const first = renderPage();
  await waitFor(() => expect(lastParams()).toMatchObject({ limit: 50 }));

  fireEvent.change(screen.getByLabelText(/Na stronie/), { target: { value: "100" } });
  await waitFor(() => expect(lastParams()).toMatchObject({ limit: 100, offset: 0 }));
  first.unmount();
  vi.clearAllMocks();

  const second = renderPage();
  await waitFor(() => expect(lastParams()).toMatchObject({ limit: 100 }));
  second.unmount();
  vi.clearAllMocks();

  // A shared address wins over the remembered choice.
  renderPage("/whatsapp-groups/1?page_size=25&page=2");
  await waitFor(() => expect(lastParams()).toMatchObject({ limit: 25, offset: 25 }));
});
