import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { apiFetch, requestFailure } from "../utils/apiFetch";
import { useRequestError } from "./useRequestError";

vi.mock("../utils/backendProbe", () => ({ probeBackend: vi.fn(async () => ["Sonda: backend odpowiada"]) }));

afterEach(() => vi.unstubAllGlobals());

const hook = () => renderHook(() => useRequestError("http://api.test", { Dokument: 5 }));

it("adds the request and a backend probe when the server never answered", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  const cause = await apiFetch("http://api.test/document/5/analyze_chunks", { method: "POST" }).catch((e) => e);
  const { result } = hook();
  act(() => result.current[1]("Nie udało się uruchomić analizy", cause));
  await waitFor(() => expect(result.current[0].details).toContain("Sonda: backend odpowiada"));
  expect(result.current[0].summary).toContain("brak odpowiedzi serwera");
  expect(result.current[0].details).toContain("Żądanie: POST http://api.test/document/5/analyze_chunks");
  expect(result.current[0].details).toContain("Dokument: 5");
});

it("shows the server message and HTTP status of a rejected request", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
    ok: false, status: 409, statusText: "CONFLICT", json: async () => ({ status: "error", message: "Trwa analiza" }),
  }));
  const data = await (await apiFetch("http://api.test/chunk/1", { method: "DELETE" })).json();
  const { result } = hook();
  act(() => result.current[1]("Nie udało się usunąć chunka", requestFailure(data)));
  expect(result.current[0].summary).toBe("Nie udało się usunąć chunka: Trwa analiza");
  expect(result.current[0].details).toContain("Odpowiedź HTTP: 409 CONFLICT");
});

it("keeps plain messages without details and clears them", () => {
  const { result } = hook();
  act(() => result.current[1]("Zaznacz cytat"));
  expect(result.current[0]).toEqual({ summary: "Zaznacz cytat", details: "" });
  act(() => result.current[1](""));
  expect(result.current[0].summary).toBe("");
});
