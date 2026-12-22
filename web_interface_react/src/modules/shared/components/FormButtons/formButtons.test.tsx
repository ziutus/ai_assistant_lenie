import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import FormButtons from "./formButtons";

afterEach(cleanup);

const mount = (values: Record<string, unknown>, isLoading = false) => {
  const next = vi.fn();
  const save = vi.fn();
  render(<FormButtons message="" isError={false} isLoading={isLoading} formik={{ values }}
    handleSaveWebsiteNext={next} handleSaveWebsiteToCorrect={save} />);
  return { next, save };
};
const youtube = { document_type: "youtube", text: "## Wstęp\n\nTekst." };

const CONTINUE = "Zapisz i przejdź dalej: poprawienie rozdziałów →";

it("continues a YouTube transcript to the next stage of the flow, with no shortcut that skips stages", () => {
  const { next } = mount(youtube);
  fireEvent.click(screen.getByRole("button", { name: CONTINUE }));
  expect(next).toHaveBeenLastCalledWith(youtube, "chapters");
  expect(screen.queryByRole("button", { name: "Przejdź prosto do chunków" })).toBeNull();
  expect(screen.queryByRole("button", { name: /przeglądu NER/ })).toBeNull();
});

it("disables the continue button without a transcript or while saving", () => {
  mount({ document_type: "youtube", text: "  " });
  expect((screen.getByRole("button", { name: CONTINUE }) as HTMLButtonElement).disabled).toBe(true);
  cleanup();
  mount(youtube, true);
  expect((screen.getByRole("button", { name: CONTINUE }) as HTMLButtonElement).disabled).toBe(true);
});

it("keeps the other document types unchanged", () => {
  mount({ document_type: "webpage", text: "x" });
  expect(screen.getByRole("button", { name: "Zatwierdź Markdown i przejdź do chunków" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Przejdź prosto do chunków" })).toBeNull();
  cleanup();
  mount({ document_type: "email", text: "x" });
  expect(screen.getByRole("button", { name: "Zapisz jako gotowy i przejdź dalej" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Przejdź prosto do chunków" })).toBeNull();
});

it("leads a movie transcript (e.g. a Spotify episode) to its chapters, like YouTube", () => {
  const movie = { document_type: "movie", text: "## Wstęp\n\nTekst." };
  const { next } = mount(movie);
  fireEvent.click(screen.getByRole("button", { name: CONTINUE }));
  expect(next).toHaveBeenLastCalledWith(movie, "chapters");
});

it("still has the plain save button", () => {
  const { save } = mount(youtube);
  fireEvent.click(screen.getByRole("button", { name: "Zapisz" }));
  expect(save).toHaveBeenCalledWith(youtube);
});

it("shows the technical details under an error message, and hides them for a success message", () => {
  const props = { isLoading: false, formik: { values: { document_type: "webpage", text: "x" } },
    handleSaveWebsiteNext: vi.fn(), handleSaveWebsiteToCorrect: vi.fn() };
  render(<FormButtons {...props} message="Nie udało się zapisać dokumentu: brak odpowiedzi serwera"
    isError errorDetails={"Operacja: zapis\nOdpowiedź HTTP: brak"} />);
  expect(screen.getByText("Szczegóły techniczne")).toBeTruthy();
  expect(screen.getByText(/Odpowiedź HTTP: brak/)).toBeTruthy();
  cleanup();
  render(<FormButtons {...props} message="Zapisano" isError={false} errorDetails="stare szczegóły" />);
  expect(screen.queryByText("Szczegóły techniczne")).toBeNull();
});
