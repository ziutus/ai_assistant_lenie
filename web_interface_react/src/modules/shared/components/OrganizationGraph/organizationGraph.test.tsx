import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import axios from "axios";
import OrganizationGraph from "./organizationGraph";

vi.mock("axios");
vi.mock("../RelationshipGraph/relationshipGraph", () => ({
  default: ({ data }: { data: { nodes: unknown[]; edges: unknown[] } }) =>
    <div data-testid="graph">{data.nodes.length} węzły, {data.edges.length} krawędzie</div>,
}));

const graph = {
  nodes: [{ id: "organization:1", type: "organization", label: "A" }, { id: "organization:2", type: "organization", label: "B" }],
  edges: [{ id: "entity_relations:1", source: "organization:2", target: "organization:1", type: "jest częścią", status: "confirmed" }],
  truncated: false,
};

describe("OrganizationGraph", () => {
  beforeEach(() => { vi.mocked(axios.get).mockReset(); });

  it("loads the graph with depth 2 by default and draws it", async () => {
    vi.mocked(axios.get).mockResolvedValue({ data: graph });
    render(<OrganizationGraph apiUrl="http://api" apiKey="k" organizationId={1} />);
    expect((await screen.findByTestId("graph")).textContent).toBe("2 węzły, 1 krawędzie");
    expect(axios.get).toHaveBeenCalledWith("http://api/organizations/1/graph",
      expect.objectContaining({ params: { depth: 2 }, headers: { "x-api-key": "k" } }));
  });

  it("reloads with the chosen depth", async () => {
    vi.mocked(axios.get).mockResolvedValue({ data: graph });
    render(<OrganizationGraph apiUrl="http://api" apiKey="k" organizationId={1} />);
    await screen.findByTestId("graph");
    fireEvent.change(screen.getByLabelText("Zasięg grafu (liczba kroków)"), { target: { value: "3" } });
    await waitFor(() => expect(axios.get).toHaveBeenLastCalledWith("http://api/organizations/1/graph",
      expect.objectContaining({ params: { depth: 3 } })));
  });

  it("says when the graph was truncated or empty", async () => {
    vi.mocked(axios.get).mockResolvedValue({ data: { nodes: [], edges: [], truncated: true } });
    render(<OrganizationGraph apiUrl="http://api" apiKey="k" organizationId={1} />);
    expect(await screen.findByText("Brak powiązań do narysowania.")).toBeTruthy();
    expect(screen.getByRole("status").textContent).toContain("Graf jest obcięty");
  });
});
