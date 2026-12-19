import { fireEvent, render, screen } from "@testing-library/react";
import axios from "axios";
import { afterEach, expect, it, vi } from "vitest";
import EventReviewControls, { eventContext } from "./eventReviewControls";

vi.mock("axios");
afterEach(() => vi.clearAllMocks());

const event = {
  id: 7, date_text: "2014 roku", event_date: "2014-01-01", event_date_end: "2014-12-31", date_precision: "year",
  description: "Rosja nie zdobyła terytorium od 2014 roku.", anchor_quote: "cytat",
};

it("marks the entry for a fix with the reader's note", async () => {
  vi.mocked(axios.post).mockResolvedValue({ data: { review_comment: "trwa do 2026" } });
  const onChange = vi.fn();
  render(<EventReviewControls apiUrl="" headers={{}} docId={11342} position={2} documentInfo={{}} event={event}
    onChange={onChange} />);

  fireEvent.click(screen.getByRole("button", { name: /Wymaga poprawki LLM/ }));
  fireEvent.change(screen.getByRole("textbox"), { target: { value: "trwa do 2026" } });
  fireEvent.click(screen.getByRole("button", { name: "Oznacz do poprawki" }));

  await vi.waitFor(() => expect(onChange).toHaveBeenCalledWith(true, "trwa do 2026"));
  expect(axios.post).toHaveBeenCalledWith(
    "/document_events/7/review", { requested: true, comment: "trwa do 2026" }, { headers: {} },
  );
});

it("puts the id, page, chapter and quote into the copied context", () => {
  const text = eventContext({
    docId: 11342, position: 2, documentInfo: { title: "Przegląd", published_on: "2026-12-16" }, event,
  });

  expect(text).toContain("wydarzenie #7");
  expect(text).toContain("/ner/11342/2");
  expect(text).toContain("Data publikacji: 2026-12-16");
  expect(text).toContain("Cytat: cytat");
  expect(text).toContain("/lenie-event-fix 7");
});
