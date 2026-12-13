import { cleanup, render, screen } from "@testing-library/react";
import axios from "axios";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import ChannelBadge from "./ChannelBadge";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("shows the channel and links to its glossary", () => {
  render(<MemoryRouter><ChannelBadge channel=" Na Wschód od Bliskiego Wschodu " /></MemoryRouter>);
  const link = screen.getByRole("link", { name: "Kanał: Na Wschód od Bliskiego Wschodu" });
  expect(link.textContent).toContain("Na Wschód od Bliskiego Wschodu");
  expect(link.getAttribute("href")).toBe("/ner-glossary?author=Na%20Wsch%C3%B3d%20od%20Bliskiego%20Wschodu");
});

it.each([null, undefined, "", "   "])("renders nothing for %p", (channel) => {
  const { container } = render(<MemoryRouter><ChannelBadge channel={channel} /></MemoryRouter>);
  expect(container.textContent).toBe("");
});

it("links the people behind the document to their pages in a new tab", async () => {
  const get = vi.spyOn(axios, "get").mockResolvedValue({
    data: { creators: [{ id: 1105, name: "Wojciech Szewko", role: "host" }] },
  });
  render(<MemoryRouter><ChannelBadge channel="Kanał" documentId="11334" /></MemoryRouter>);
  const link = await screen.findByRole("link", { name: "Prowadzący: Wojciech Szewko" });
  expect(link.getAttribute("href")).toBe("/persons/1105");
  expect(link.getAttribute("target")).toBe("_blank");
  expect(get.mock.calls[0][0]).toContain("/document/11334/creators");
});
