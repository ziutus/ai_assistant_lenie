import axios from "axios";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import SourceChannels from "./sourceChannels";

vi.mock("axios");
const source = { id: 2, name: "Źródło", role: "host", channels: [{
  id: 7, platform: "spotify", name: "Podcast", url: "https://open.spotify.com/show/abc", external_id: "abc",
  is_paid: false, subscribed: true, document_count: 5,
}] };
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(axios.get).mockResolvedValue({ data: { sources: [source] } });
  vi.mocked(axios.patch).mockResolvedValue({});
  vi.mocked(axios.post).mockResolvedValue({});
  vi.mocked(axios.delete).mockResolvedValue({});
});
afterEach(cleanup);
const open = () => render(<SourceChannels personId={1} apiUrl="https://api.example.org" apiKey="test-key" />);

it("renders source, role, count and saves checkboxes immediately", async () => {
  open();
  expect(await screen.findByText("Kanały (1)")).toBeTruthy();
  expect(screen.getByText("Źródło — prowadzący")).toBeTruthy();
  expect(screen.getByText("Dokumenty: 5")).toBeTruthy();
  expect(screen.getByRole("link", { name: "Podcast" }).getAttribute("href")).toBe(source.channels[0].url);
  const row = within(screen.getByRole("listitem"));
  fireEvent.click(row.getByLabelText("Płatny"));
  await waitFor(() => expect(axios.patch).toHaveBeenCalledWith(
    "https://api.example.org/source_channels/7", { is_paid: true }, expect.anything(),
  ));
  await waitFor(() => expect((row.getByLabelText("Subskrybuję") as HTMLInputElement).disabled).toBe(false));
  fireEvent.click(row.getByLabelText("Subskrybuję"));
  await waitFor(() => expect(axios.patch).toHaveBeenLastCalledWith(
    "https://api.example.org/source_channels/7", { subscribed: false }, expect.anything(),
  ));
});

it("requires confirmation before deleting and allows cancellation", async () => {
  open();
  fireEvent.click(await screen.findByText("Usuń"));
  expect(axios.delete).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Anuluj"));
  expect(screen.queryByText("Potwierdź usunięcie")).toBeNull();
  fireEvent.click(screen.getByText("Usuń"));
  fireEvent.click(screen.getByText("Potwierdź usunięcie"));
  await waitFor(() => expect(axios.delete).toHaveBeenCalledWith(
    "https://api.example.org/source_channels/7", expect.anything(),
  ));
});

it("adds a channel with all form fields", async () => {
  open();
  const form = within(await screen.findByRole("group", { name: "Dodaj kanał" }));
  fireEvent.change(form.getByLabelText("Platforma"), { target: { value: "spotify" } });
  fireEvent.change(form.getByLabelText("Nazwa"), { target: { value: "Nowy" } });
  fireEvent.change(form.getByLabelText("Adres URL"), { target: { value: "https://open.spotify.com/show/new" } });
  fireEvent.change(form.getByLabelText("Identyfikator zewnętrzny"), { target: { value: "new" } });
  fireEvent.click(form.getByLabelText("Płatny"));
  fireEvent.click(form.getByLabelText("Subskrybuję"));
  fireEvent.click(form.getByRole("button", { name: "Dodaj kanał" }));
  await waitFor(() => expect(axios.post).toHaveBeenCalledWith("https://api.example.org/sources/2/channels", {
    platform: "spotify", name: "Nowy", url: "https://open.spotify.com/show/new", external_id: "new",
    is_paid: true, subscribed: true,
  }, expect.anything()));
});

it("draws nothing without sources", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: { sources: [] } });
  const { container } = open();
  await waitFor(() => expect(axios.get).toHaveBeenCalled());
  expect(container.innerHTML).toBe("");
});

it("shows a Polish error with request URL details", async () => {
  vi.mocked(axios.patch).mockRejectedValue({
    config: { method: "patch", url: "https://api.example.org/source_channels/7" },
    response: { status: 409, data: { message: "Kanał już istnieje." } },
  });
  open();
  await screen.findByText("Kanały (1)");
  fireEvent.click(within(screen.getByRole("listitem")).getByLabelText("Płatny"));
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("Nie udało się zapisać kanału");
  expect(alert.textContent).toContain("https://api.example.org/source_channels/7");
  expect(alert.textContent).not.toContain("test-key");
});
