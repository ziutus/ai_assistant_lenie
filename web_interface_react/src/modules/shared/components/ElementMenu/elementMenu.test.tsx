// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import ElementMenu from "./elementMenu";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("opens the menu of a list row and copies the debug data with its details", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  render(<ElementMenu docId={5} chapter={{ position: 2 }} element="Okres czasowy" name="II wojna"
    details={[["Lata", "1939–1945"], ["Uzasadnienie", null]]} />);
  expect(screen.queryByRole("menu")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Menu: II wojna" }));
  expect(screen.getAllByRole("menuitem").map((item) => item.textContent))
    .toEqual(["Kopiuj nazwę", "Szukaj w Google", "Dane do debug"]);
  await act(async () => { fireEvent.click(screen.getByRole("menuitem", { name: "Dane do debug" })); });
  expect(screen.queryByRole("menu")).toBeNull();
  const text = writeText.mock.calls[0][0] as string;
  for (const line of ["Dokument: 5", "Rozdział: 2", "Element: Okres czasowy", "Nazwa elementu: II wojna",
    "Lata: 1939–1945"]) expect(text).toContain(line);
  expect(text).not.toContain("Uzasadnienie");
});

it("uses the children as the trigger and closes on Escape", () => {
  render(<ElementMenu docId={5} element="Państwa rozdziału" name="Rosja">🌍 Rosja</ElementMenu>);
  fireEvent.click(screen.getByRole("button", { name: "🌍 Rosja" }));
  expect(screen.getByRole("menu", { name: "Działania: Rosja" })).toBeTruthy();
  fireEvent.keyDown(document, { key: "Escape" });
  expect(screen.queryByRole("menu")).toBeNull();
});
