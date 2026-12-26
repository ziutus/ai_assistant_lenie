import { render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import SelectionEntityMenu from "./selectionEntityMenu";

afterEach(() => vi.restoreAllMocks());

test("a selection near the bottom of the window keeps the whole menu on screen", () => {
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(400);
  render(<SelectionEntityMenu x={10} y={window.innerHeight - 30} text="Huti" apiUrl="" docId="1" headers={{}}
    onClose={() => {}} onDebugData={() => {}} onAdded={() => {}} />);
  expect(screen.getByRole("menu").style.top).toBe(`${window.innerHeight - 408}px`);
});
