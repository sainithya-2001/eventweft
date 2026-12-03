/**
 * The Incident Overview rendered from recorded API responses (test/fixtures/api, recorded from the API serving committed
 * files only). The fixtures are the real responses, so these numbers are the frozen baseline's numbers.
 */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { OverviewView } from "@/components/OverviewView";
import { apiBaseUrl, apiGet, regenerateCommand } from "@/lib/api";
import { loadOverview, type OverviewData } from "@/lib/overview";
import type { ValidationList } from "@/lib/types";

import artifactsMissing from "./fixtures/api/artifacts_missing.json";
import sources from "./fixtures/api/sources.json";
import validation from "./fixtures/api/validation.json";
import { unlabelledValues } from "./label-rules";
import { BASE, json, recordedFetcher } from "./recorded";

async function renderOverview(override: Record<string, Response> = {}): Promise<OverviewData> {
  const data = await loadOverview(recordedFetcher(override), BASE);
  render(<OverviewView data={data} />);
  return data;
}

function baseline(): HTMLElement {
  return document.querySelector<HTMLElement>(".baseline")!;
}

function cell(field: string, column: 0 | 1): HTMLElement {
  const row = baseline().querySelector<HTMLElement>(`tr[data-field="${field}"]`)!;
  return row.querySelectorAll<HTMLElement>("td")[column]!;
}

function showTreatment(name: "All flights" | "Excluding position-unknown") {
  fireEvent.click(screen.getByRole("button", { name }));
}

describe("Incident Overview from the recorded API", () => {
  it("shows the incident title, date, the short window with the ISO range in a tooltip, and the selected ground stop", async () => {
    await renderOverview();
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("FAA NOTAM outage and nationwide ground stop, January 11, 2023");
    expect(screen.getByText("Wednesday, January 11, 2023")).toBeInTheDocument();
    const window = screen.getByTestId("summary-window");
    expect(window).toHaveTextContent("Jan 11 12:00Z \u2192 Jan 12 04:00Z");
    expect(window).toHaveAttribute("title", "2023-01-11T12:00:00Z/2023-01-12T04:00:00Z");
    expect(window).toHaveClass("nowrap");
    expect(document.body).toHaveTextContent("12:15Z to 14:07Z");
    expect(document.body).toHaveTextContent("Only source giving both order and lift times");
  });

  it("puts a one-line result under the title, every number through the label component", async () => {
    await renderOverview();
    const banner = screen.getByTestId("result-banner");
    expect(banner.previousElementSibling?.tagName).toBe("H1");
    const withoutChips = banner.cloneNode(true) as HTMLElement;
    withoutChips.querySelectorAll(".chip").forEach((el) => el.remove());
    const sentence = withoutChips.textContent!.replace(/\s+/g, " ").replace(/\s+([),.])/g, "$1").trim();
    expect(sentence).toBe(
      "The frozen model reproduces 80% of the observed excess delay after the ground stop (M 620,697 min vs D 771,688 min, E \u221219.6%). Not recovered by 04:00Z.",
    );
    const labelled = [...banner.querySelectorAll<HTMLElement>(".labelled")];
    expect(labelled.map((el) => el.getAttribute("data-label"))).toEqual(["m_over_d", "attributed_model", "attributed_data", "residual"]);
    const share = within(banner).getByText("M \u00f7 D");
    expect(share).toHaveAttribute("title", "share of observed excess reproduced by the model");
    expect(share.closest(".labelled")).toHaveTextContent("80%");
    expect(within(banner).getAllByText("attributed (model)")).toHaveLength(1);
    const keep = banner.querySelector(".nowrap")!;
    expect(keep).toHaveTextContent(/^\(M 620,697 min attributed \(model\)$/); // "(M 620,697 min" stays on one line
    expect(within(banner).getByText("attributed (data)")).toBeInTheDocument();
    expect(within(banner).getByText("residual")).toBeInTheDocument();
    // no digit in the banner sits outside a labelled value, except the window end time
    const bare = banner.cloneNode(true) as HTMLElement;
    bare.querySelectorAll(".labelled").forEach((el) => el.remove());
    expect(bare.textContent!.replace("04:00Z", "")).not.toMatch(/\d/);
  });

  it("lists every key source with its type and a safe external link", async () => {
    await renderOverview();
    const items = document.querySelectorAll("[data-source]");
    expect(items).toHaveLength(sources.body.length);
    const nolen = document.querySelector<HTMLElement>('[data-source="faa-nolen-testimony-2023-02-15"]')!;
    const link = within(nolen).getByRole("link");
    expect(link).toHaveAttribute("href", "https://www.transportation.gov/federal-aviation-administrations-notam-system-failure-and-its-impacts-resilient-national-airspace");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(nolen).toHaveTextContent("primary");
  });

  it("shows the key events in UTC order with the claim text and classification", async () => {
    await renderOverview();
    const events = [...document.querySelectorAll<HTMLElement>("[data-event]")];
    expect(events).toHaveLength(7);
    const times = events.map((e) => e.querySelector("time")!.getAttribute("datetime")!);
    expect(times).toEqual([...times].sort());
    expect(events[0]!.querySelector("time")).toHaveTextContent("2023-01-10 18:05Z");
    expect(events[0]!.querySelector("time")).toHaveAttribute("title", expect.stringContaining("EST"));
    const titles = events.map((e) => e.querySelector(".event-title")!.textContent);
    expect(titles).toEqual([
      "NOTAMs posted after 1:05 p.m. ET removed",
      "Ground stop ordered (S2)",
      "Ground stop ordered (S1)",
      "EWR/ATL resuming (S2)",
      "Ground stop lifted (S2)",
      "Ground stop lifted (S1)",
      "Preliminary review: files deleted",
    ]);
    const c01 = events.find((e) => e.getAttribute("data-event") === "tl-03")!;
    expect(c01).not.toHaveTextContent("ordered the ground stop at approximately 7:15 a.m. EST"); // a short title, not the claim sentence
    expect(c01).toHaveTextContent("reported");
    expect(within(c01).getByRole("link", { name: "C01" })).toHaveAttribute("href", "/evidence#claim-C01");
  });

  it("shows one headline table, all flights by default, with D, M, E, R and the percentage error and their labels", async () => {
    await renderOverview();
    expect(document.querySelectorAll("table.headline")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "All flights" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Excluding position-unknown" })).toHaveAttribute("aria-pressed", "false");
    expect(baseline()).toHaveAttribute("data-treatment", "included");
    const expectCell = (field: string, column: 0 | 1, text: string, label: string, chip: string) => {
      const el = cell(field, column);
      expect(el).toHaveTextContent(text);
      expect(el.querySelector(".labelled")).toHaveAttribute("data-label", label);
      expect(within(el).getByText(chip)).toBeInTheDocument();
    };
    expectCell("observed", 0, "943,826", "observed", "observed");
    expectCell("control_mean", 0, "172,138", "observed", "observed");
    expectCell("D", 0, "771,688", "attributed_data", "attributed (data)");
    expectCell("M", 0, "620,697", "attributed_model", "attributed (model)");
    expectCell("E", 0, "\u2212150,991", "residual", "residual");
    expectCell("R", 0, "150,991", "residual", "residual");
    expectCell("percentage_error", 0, "\u221219.6%", "residual", "residual");
    expectCell("D", 1, "49.42", "attributed_data", "attributed (data)");
    expectCell("M", 1, "39.66", "attributed_model", "attributed (model)");
    expectCell("E", 1, "\u22129.76", "residual", "residual");
    expectCell("R", 1, "9.76", "residual", "residual");
    expectCell("percentage_error", 1, "\u221219.7%", "residual", "residual");
  });

  it("switches the same table to the treatment without position-unknown flights, and back", async () => {
    await renderOverview();
    showTreatment("Excluding position-unknown");
    expect(baseline()).toHaveAttribute("data-treatment", "excluded");
    expect(screen.getByRole("button", { name: "Excluding position-unknown" })).toHaveAttribute("aria-pressed", "true");
    expect(document.querySelectorAll("table.headline")).toHaveLength(1);
    expect(cell("D", 0)).toHaveTextContent("717,024");
    expect(cell("M", 0)).toHaveTextContent("613,539");
    expect(cell("E", 0)).toHaveTextContent("\u2212103,485");
    expect(cell("percentage_error", 0)).toHaveTextContent("\u221214.4%");
    expect(cell("D", 0).querySelector(".labelled")).toHaveAttribute("data-label", "attributed_data");
    showTreatment("All flights");
    expect(cell("D", 0)).toHaveTextContent("771,688");
  });

  it("gives the misses the same visual weight as the matches, in both treatments", async () => {
    await renderOverview();
    const shape = (el: HTMLElement) => {
      const value = el.querySelector(".labelled-value")!;
      return { tag: value.tagName, className: value.className, inRow: el.closest("tbody") !== null };
    };
    for (const name of ["All flights", "Excluding position-unknown"] as const) {
      showTreatment(name);
      for (const column of [0, 1] as const) {
        const match = shape(cell("M", column));
        for (const field of ["D", "E", "R", "percentage_error"]) expect(shape(cell(field, column))).toEqual(match);
      }
    }
    const peak = baseline().querySelector('[data-hour="peak"]')!;
    const recovery = baseline().querySelector('[data-hour="recovery"]')!;
    expect(recovery.className).toBe(peak.className);
  });

  it("shows the four peak hours as one compact labelled row", async () => {
    await renderOverview();
    const rows = baseline().querySelectorAll('[data-hour="peak"]');
    expect(rows).toHaveLength(1);
    const item = (key: string) => rows[0]!.querySelector<HTMLElement>(`[data-key="${key}"]`)!;
    expect(rows[0]!.querySelectorAll("[data-key]")).toHaveLength(4);
    expect(item("D_raw")).toHaveTextContent("12:00Z");
    expect(item("D_per_departure")).toHaveTextContent("12:00Z");
    expect(item("M_raw")).toHaveTextContent("13:00Z");
    expect(item("M_per_departure")).toHaveTextContent("12:00Z");
    expect(item("M_raw").querySelector("time")).toHaveAttribute("title", "2023-01-11 13:00Z");
    expect(within(item("D_raw")).getByText("attributed (data)")).toBeInTheDocument();
    expect(within(item("M_raw")).getByText("attributed (model)")).toBeInTheDocument();
  });

  it("collapses the four recovery values into one line when none recovered", async () => {
    await renderOverview();
    const line = "Not recovered within summary window (observed and modelled, total and per departure)";
    const recovery = baseline().querySelectorAll('[data-hour="recovery"]');
    expect(recovery).toHaveLength(1);
    expect(recovery[0]).toHaveTextContent(line);
    expect(recovery[0]!.querySelectorAll("[data-key]")).toHaveLength(0);
    expect(screen.getAllByText(line)).toHaveLength(1);
    showTreatment("Excluding position-unknown");
    expect(screen.getAllByText(line)).toHaveLength(1);
    expect(document.body).not.toHaveTextContent("null");
  });

  it("lists the four recovery hours separately when any of them recovered", async () => {
    const body = structuredClone(validation.body) as ValidationList;
    body.records[0]!.positions.included.recovery_hour_utc.D_raw = "2023-01-11T22:00:00Z";
    await renderOverview({ "/validation": json(200, body) });
    const recovery = baseline().querySelector<HTMLElement>('[data-hour="recovery"]')!;
    expect(recovery.querySelectorAll("[data-key]")).toHaveLength(4);
    expect(recovery.querySelector('[data-key="D_raw"]')).toHaveTextContent("22:00Z");
    expect(recovery.querySelector('[data-key="M_raw"]')).toHaveTextContent("not recovered within summary window");
    expect(screen.getByTestId("result-banner")).not.toHaveTextContent("Not recovered by");
  });

  it("lists all six variants in the API's fixed order, not only the baseline", async () => {
    await renderOverview();
    const rows = [...document.querySelectorAll<HTMLElement>("[data-variant]")];
    const recorded = (validation.body as ValidationList).records.map((r) => r.variant);
    expect(rows.map((r) => r.getAttribute("data-variant"))).toEqual(recorded);
    expect(recorded).toEqual(["baseline", "ground_stop_S2", "rate_p90", "rate_p99", "rate_peak", "staggered_ewr_atl"]);
    const s2 = rows.find((r) => r.getAttribute("data-variant") === "ground_stop_S2")!;
    expect(s2).toHaveTextContent("\u221237.1%");
    expect(screen.getByText(/Fixed order; not ranked/)).toBeInTheDocument();
    const table = document.querySelector<HTMLElement>("table.variants")!;
    const columns = [...table.querySelectorAll("thead [data-column-label]")].map((h) => h.getAttribute("data-column-label"));
    expect(columns).toEqual(["attributed_data", "attributed_model", "residual", "residual", "residual"]);
    expect(table.querySelectorAll("tbody .chip")).toHaveLength(0); // the chip once per column, not per cell
  });

  it("keeps every number labelled, per value in single displays and per column in tables", async () => {
    await renderOverview();
    expect(unlabelledValues(document.body)).toEqual([]);
    // the headline keeps a chip on every value
    for (const el of document.querySelectorAll(".baseline .labelled")) expect(el.querySelector(".chip")).not.toBeNull();
  });

  it("links to the other three views", async () => {
    await renderOverview();
    const nav = screen.getByRole("navigation", { name: "Other views" });
    const hrefs = within(nav).getAllByRole("link").map((a) => a.getAttribute("href"));
    expect(hrefs).toEqual(["/evidence", "/network", "/validation"]);
  });
});

describe("missing artifacts and API failures", () => {
  it("shows the regenerate instruction for a 404 with artifacts_missing, and the rest of the page", async () => {
    await renderOverview({ "/validation": json(404, artifactsMissing.body) });
    const notice = screen.getByRole("status");
    expect(notice).toHaveTextContent("run artifacts not present");
    expect(within(notice).getByText("python -m eventweft.runs.regenerate").tagName).toBe("CODE");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByTestId("result-banner")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("FAA NOTAM outage"); // the other sections still render
    expect(document.querySelectorAll("[data-source]").length).toBeGreaterThan(0);
  });

  it("shows an API error as a notice in its section, not an error page", async () => {
    await renderOverview({ "/incidents/faa-notam-2023-01-11/sources": json(500, { detail: "boom" }) });
    expect(screen.getByRole("alert")).toHaveTextContent("API error 500");
    expect(screen.getByRole("heading", { level: 1 })).toBeInTheDocument();
  });

  it("classifies responses", async () => {
    const fetcher = recordedFetcher({ "/x": json(404, { detail: "unknown run 'x'" }), "/m": json(404, artifactsMissing.body) });
    expect((await apiGet("/incidents/faa-notam-2023-01-11", fetcher, BASE)).kind).toBe("ok");
    expect(await apiGet("/x", fetcher, BASE)).toEqual({ kind: "error", path: "/x", status: 404, detail: "unknown run 'x'" });
    expect(await apiGet("/m", fetcher, BASE)).toEqual({ kind: "missing", path: "/m", detail: artifactsMissing.body.detail });
    const down = async (): Promise<Response> => {
      throw new TypeError("fetch failed");
    };
    expect(await apiGet("/health", down, BASE)).toEqual({ kind: "error", path: "/health", status: null, detail: `The API is not reachable at ${BASE}.` });
  });

  it("reads the API base URL from the environment", () => {
    expect(apiBaseUrl({ EVENTWEFT_API_URL: "http://api:8000/" })).toBe("http://api:8000");
    expect(apiBaseUrl({ NEXT_PUBLIC_API_URL: "http://localhost:9000" })).toBe("http://localhost:9000");
    expect(apiBaseUrl({ EVENTWEFT_API_URL: "http://a", NEXT_PUBLIC_API_URL: "http://b" })).toBe("http://a");
    expect(apiBaseUrl({})).toBe("http://localhost:8000");
  });

  it("splits the regenerate command out of the detail", () => {
    expect(regenerateCommand("run artifacts not present; regenerate with python -m eventweft.runs.regenerate")).toEqual({
      message: "run artifacts not present",
      command: "python -m eventweft.runs.regenerate",
    });
    expect(regenerateCommand("something else")).toEqual({ message: "something else", command: null });
  });
});
