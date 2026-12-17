import axios from "axios";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import YoutubeAdd from "./youtubeAdd";

vi.mock("axios");
vi.mock("../context/authorizationContext", async () => {
  const { createContext } = await import("react");
  return { AuthorizationContext: createContext({ apiUrl: "", apiKey: "test-key" }) };
});

const liveUrl = "https://www.youtube.com/live/WAje3UdlMZg";
const watchUrl = "https://www.youtube.com/watch?v=WAje3UdlMZg";

const openAddPage = () => render(
  <MemoryRouter initialEntries={["/youtube"]}>
    <Routes>
      <Route path="/youtube" element={<YoutubeAdd />} />
      <Route path="/youtube/42" element={<h2>Edytor filmu</h2>} />
    </Routes>
  </MemoryRouter>,
);

beforeEach(() => vi.resetAllMocks());
afterEach(cleanup);

it("starts with the link, fills title and channel, and saves after review", async () => {
  vi.mocked(axios.get).mockResolvedValue({
    data: { url: watchUrl, video_id: "WAje3UdlMZg", title: "Transmisja", byline: "Kanał" },
  });
  vi.mocked(axios.post).mockResolvedValue({ data: { document_id: 42 } });
  openAddPage();
  expect(screen.queryByLabelText("Tytuł")).toBeNull();
  fireEvent.change(screen.getByLabelText("URL filmu lub transmisji"), { target: { value: liveUrl } });
  fireEvent.click(screen.getByRole("button", { name: "Pobierz metadane" }));

  const title = await screen.findByDisplayValue("Transmisja");
  expect(screen.getByDisplayValue("Kanał")).toBeTruthy();
  expect(axios.get).toHaveBeenCalledWith("/youtube_metadata", expect.objectContaining({ params: { url: liveUrl } }));
  expect(axios.post).not.toHaveBeenCalled();
  fireEvent.change(title, { target: { value: "Transmisja na żywo" } });
  fireEvent.click(screen.getByRole("button", { name: "Dodaj film" }));

  expect(await screen.findByRole("heading", { name: "Edytor filmu" })).toBeTruthy();
  expect(axios.post).toHaveBeenCalledWith("/url_add", {
    url: watchUrl, type: "youtube", original_id: "WAje3UdlMZg", title: "Transmisja na żywo", byline: "Kanał",
  }, expect.anything());
});

it("allows filling unavailable metadata and clears the preview when the URL changes", async () => {
  vi.mocked(axios.get).mockResolvedValue({ data: { url: watchUrl, video_id: "WAje3UdlMZg" } });
  openAddPage();
  const url = screen.getByLabelText("URL filmu lub transmisji");
  fireEvent.change(url, { target: { value: liveUrl } });
  fireEvent.click(screen.getByRole("button", { name: "Pobierz metadane" }));

  expect((await screen.findByRole("status")).textContent).toContain("Brakujące pola możesz uzupełnić ręcznie");
  fireEvent.change(screen.getByLabelText("Tytuł"), { target: { value: "Tytuł ręczny" } });
  fireEvent.change(url, { target: { value: "https://youtu.be/oPYJlnigePg" } });
  expect(screen.queryByLabelText("Tytuł")).toBeNull();
  expect(screen.getByRole("button", { name: "Pobierz metadane" })).toBeTruthy();
});
