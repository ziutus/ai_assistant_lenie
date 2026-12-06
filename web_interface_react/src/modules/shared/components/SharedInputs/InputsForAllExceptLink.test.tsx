import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import InputsForAllExceptLink from "./InputsForAllExceptLink";

vi.mock("axios", () => ({ default: { get: vi.fn(() => new Promise(() => {})), post: vi.fn() } }));
vi.mock("../ArticlePreparationPanel/articlePreparationPanel", () => ({ default: () => null }));
vi.mock("../MarkdownLineEditor/markdownLineEditor", () => ({ default: () => null }));
vi.mock("../ArticleSourceComparison/articleSourceComparison", () => ({ default: () => null }));
afterEach(cleanup);
const formik = { values: { document_type: "youtube", text: "## Rozdział\n\nTekst.", text_md: "Markdown",
  chapter_list: "0:00 Rozdział", outline_md: "Plan", note: "Notatka" }, handleChange: vi.fn() };

it.each([undefined, false, true])("hides only the text input when hideText=%s without altering form values", hideText => {
  render(<MemoryRouter><InputsForAllExceptLink formik={formik} isLoading={false} handleRemoveNotNeededText={vi.fn()} hideText={hideText} /></MemoryRouter>);
  expect(screen.queryByLabelText("Website content") !== null).toBe(!hideText);
  expect(screen.getByLabelText("Note:")).toBeTruthy();
  expect(screen.getByLabelText("Chapter list:")).toBeTruthy();
  expect(screen.getByLabelText("Spis treści (AI) — Markdown:")).toBeTruthy();
  expect(screen.getByText("Website MarkDown content")).toBeTruthy();
  expect(formik.values.text).toBe("## Rozdział\n\nTekst.");
  expect(formik.handleChange).not.toHaveBeenCalled();
});

it("links the entities summary of an article to the NER review page of the document", () => {
  const withId = { ...formik, values: { ...formik.values, id: 11239, document_type: "webpage" } };
  render(<MemoryRouter><InputsForAllExceptLink formik={withId} isLoading={false} handleRemoveNotNeededText={vi.fn()} /></MemoryRouter>);
  expect(screen.getByRole("link", { name: /Przegląd NER/ }).getAttribute("href")).toBe("/ner/11239");
  expect(screen.queryByText(/Etap 2/)).toBeNull();
});

it.each(["youtube", "movie"])("has no entities summary on a %s transcript: the flow goes through the stage bar", (type) => {
  const withId = { ...formik, values: { ...formik.values, id: 11239, document_type: type } };
  render(<MemoryRouter><InputsForAllExceptLink formik={withId} isLoading={false} handleRemoveNotNeededText={vi.fn()} /></MemoryRouter>);
  expect(screen.queryByRole("link", { name: /Przegląd NER/ })).toBeNull();
  expect(screen.queryByText("Osoby, miejsca i organizacje")).toBeNull();
});
