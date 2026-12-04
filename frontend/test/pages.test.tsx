/**
 * The four pages rendered through their real page components, in both data modes.
 *
 * API mode: the pages call the API (the global fetch, answered here from the recorded responses) and render at request
 * time. Snapshot mode (EVENTWEFT_DATA_MODE=snapshot): the pages read public/snapshot/ and make no API call at all; the
 * global fetch throws if it is used. The same checks run in both modes.
 */
import { createHash } from "node:crypto";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, sep } from "node:path";

import { cleanup, render, screen, within } from "@testing-library/react";
import type { ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Footer } from "@/components/Footer";
import { LIVE_RERUN_LINE } from "@/lib/api";
import { readManifest, snapshotFetcher, snapshotFile, sourceText } from "@/lib/snapshot";

import { unlabelledValues } from "./label-rules";
import { BASE, full, recordedFetcher } from "./recorded";

// These tests render whole pages and read thousands of snapshot files: on a busy machine they can pass 5 s, vitest's default.
// The longer limit is for this file only; the global timeout is unchanged (vitest.config.mts).
vi.setConfig({ testTimeout: 30_000 });

const connection = vi.hoisted(() => vi.fn(async () => {}));
vi.mock("next/server", () => ({ connection }));

const SNAPSHOT = join(__dirname, "..", "public", "snapshot");
const FROZEN = JSON.parse(readFileSync(join(__dirname, "..", "..", "data", "frozen", "baseline_2023.json"), "utf-8")) as {
  config_hash: string;
  runs: { variant: string; outage: { run_id: string; result_sha256: string }; no_outage: { run_id: string; result_sha256: string } }[];
};
const BASELINE = FROZEN.runs.find((r) => r.variant === "baseline")!;

type Mode = "api" | "snapshot";

function useMode(mode: Mode) {
  const fetchSpy = vi.fn(
    mode === "snapshot"
      ? async () => {
          throw new Error("snapshot mode must not call the API");
        }
      : recordedFetcher({
          [full.airport.url]: full.airport, [full.tail.url]: full.tail, [full.panels.url]: full.panels,
          [full.statesOutage.url]: full.statesOutage, [full.statesNoOutage.url]: full.statesNoOutage,
          [full.runOutage.url]: full.runOutage, [full.runNoOutage.url]: full.runNoOutage,
        }), // fmt: skip
  );
  beforeEach(() => {
    vi.stubEnv("EVENTWEFT_DATA_MODE", mode === "snapshot" ? "snapshot" : "");
    vi.stubEnv("EVENTWEFT_SNAPSHOT_DIR", SNAPSHOT);
    vi.stubEnv("EVENTWEFT_API_URL", BASE);
    vi.stubGlobal("fetch", fetchSpy);
    connection.mockClear();
    fetchSpy.mockClear();
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });
  return fetchSpy;
}

type SearchParams = Record<string, string>;
async function page(module: Promise<{ default: (props: { searchParams: Promise<SearchParams> }) => Promise<ReactElement> }>, sp: SearchParams = {}) {
  const Page = (await module).default;
  render(await Page({ searchParams: Promise.resolve(sp) }));
}

const AIRPORT = "AUS"; // the airport the API-mode recordings were made for
const TAIL = full.tail.url.split("/").at(-1)!;

for (const mode of ["api", "snapshot"] as const) {
  describe(`pages in ${mode} mode`, () => {
    const fetchSpy = useMode(mode);

    afterEach(() => {
      // API mode reads the API at request time; snapshot mode reads files only and can be prerendered.
      if (mode === "api") {
        expect(fetchSpy).toHaveBeenCalled();
        expect(connection).toHaveBeenCalled();
      } else {
        expect(fetchSpy).not.toHaveBeenCalled();
        expect(connection).not.toHaveBeenCalled();
      }
    });

    it("Overview", async () => {
      await page(import("@/app/page"));
      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("January 11, 2023: the FAA stopped every domestic departure.");
      expect(document.querySelector("h2.incident-title")).toHaveTextContent("FAA NOTAM outage and nationwide ground stop, January 11, 2023");
      expect(document.querySelector(".baseline table.headline")).not.toBeNull();
      expect(screen.queryByRole("alert")).toBeNull();
      expect(unlabelledValues(document.body)).toEqual([]);
    });

    it("Evidence & Timeline", async () => {
      await page(import("@/app/evidence/page"));
      expect(document.querySelectorAll('[data-field="classification"]').length).toBeGreaterThan(5);
      expect(screen.queryByRole("alert")).toBeNull();
      expect(unlabelledValues(document.body)).toEqual([]);
    });

    it("Dependency Network with an airport drill-down and a tail chain", async () => {
      await page(import("@/app/network/page"), { airport: AIRPORT, tail: TAIL });
      expect(screen.queryByRole("alert")).toBeNull();
      expect(document.body).toHaveTextContent(TAIL);
      expect(document.body).not.toHaveTextContent("Not in the static snapshot");
      expect(document.body).not.toHaveTextContent("Not in this checkout");
      expect(unlabelledValues(document.body)).toEqual([]);
    });

    it("Simulation & Validation for the baseline", async () => {
      await page(import("@/app/validation/page"));
      expect(screen.queryByRole("alert")).toBeNull();
      expect(document.querySelectorAll("#states figure[data-states]")).toHaveLength(2);
      expect(document.querySelector('#mechanism [data-panel="observed"]')).not.toBeNull();
      const runs = document.getElementById("runs")!;
      if (mode === "api") {
        expect(within(runs).getAllByRole("button", { name: "Re-run and verify" }).length).toBe(2);
      } else {
        // No re-run without the API: the stored hashes, the frozen-record match and the one line instead.
        expect(within(runs).queryAllByRole("button")).toHaveLength(0);
        const stored = [...runs.querySelectorAll<HTMLElement>("[data-stored-verify]")];
        expect(stored).toHaveLength(10);
        const s = runs.querySelector(`[data-stored-verify="${BASELINE.no_outage.run_id}"]`)!;
        expect(s).toHaveTextContent(`Stored result ${BASELINE.no_outage.result_sha256.slice(0, 12)}…, frozen record ${BASELINE.no_outage.result_sha256.slice(0, 12)}…: matches the frozen record`);
        expect(stored.every((e) => e.querySelector("[data-matches-frozen-record]")?.getAttribute("data-matches-frozen-record") === "true")).toBe(true);
        expect(stored.every((e) => e.querySelector("[data-live-rerun-line]")?.textContent === LIVE_RERUN_LINE)).toBe(true);
        expect(runs.querySelector("thead")).toHaveTextContent("Verification (stored)");
      }
      expect(unlabelledValues(document.body)).toEqual([]);
    });
  });

  describe(`the footer in ${mode} mode`, () => {
    const fetchSpy = useMode(mode);
    it("says where the data comes from", () => {
      render(<Footer source={sourceText("http://api.test")} />);
      const footer = document.querySelector("footer")!;
      if (mode === "api") expect(footer).toHaveTextContent("API: http://api.test");
      else expect(footer).toHaveTextContent(`static snapshot · config ${FROZEN.config_hash.slice(0, 8)}…`);
      expect(fetchSpy).not.toHaveBeenCalled();
    });
  });
}

describe("snapshot mode beyond the defaults", () => {
  const fetchSpy = useMode("snapshot");
  afterEach(() => expect(fetchSpy).not.toHaveBeenCalled());

  it("has the airport states of every variant's two runs", async () => {
    for (const variant of FROZEN.runs.map((r) => r.variant)) {
      cleanup();
      await page(import("@/app/validation/page"), { variant, airport: "DEN" });
      const states = document.getElementById("states")!;
      expect(states.querySelectorAll("figure[data-states]")).toHaveLength(2);
      expect(within(states).queryByRole("status")).toBeNull();
      expect(screen.queryByRole("alert")).toBeNull();
    }
  });

  it("says when something is not in it", async () => {
    await page(import("@/app/validation/page"), { airport: "ZZZ" }); // not an airport of the incident day
    const states = document.getElementById("states")!;
    expect(states.querySelectorAll("figure[data-states]")).toHaveLength(0);
    for (const notice of within(states).getAllByRole("status")) {
      expect(notice).toHaveTextContent("Not in the static snapshot");
      expect(notice).toHaveTextContent(LIVE_RERUN_LINE);
    }
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("answers only GET requests for files it has", async () => {
    const fetcher = snapshotFetcher(SNAPSHOT);
    expect((await fetcher("http://x/incidents/faa-notam-2023-01-11")).status).toBe(200);
    const missing = await fetcher("http://x/incidents/faa-notam-2023-01-11/network/airport/XXX");
    expect(missing.status).toBe(404);
    expect(await missing.json()).toMatchObject({ snapshot_missing: true });
    expect((await fetcher(`http://x/runs/${BASELINE.outage.run_id}/verify`, { method: "POST" })).status).toBe(404);
    expect(snapshotFile("/incidents/x/network?level=airport")).toBe("incidents/x/network~level=airport.json.gz");
    expect(snapshotFile("/../secret")).toBeNull();
  });
});

describe("the snapshot files", () => {
  const manifest = readManifest(SNAPSHOT);
  const onDisk = (function walk(dir: string): string[] {
    return readdirSync(dir).flatMap((n) => (statSync(join(dir, n)).isDirectory() ? walk(join(dir, n)) : [relative(SNAPSHOT, join(dir, n)).split(sep).join("/")]));
  })(SNAPSHOT);

  it("every file matches its manifest SHA-256, and nothing is unlisted", () => {
    const listed = Object.keys(manifest.files);
    expect(onDisk.filter((f) => f !== "manifest.json").sort()).toEqual([...listed].sort());
    const wrong = listed.filter((f) => createHash("sha256").update(readFileSync(join(SNAPSHOT, f))).digest("hex") !== manifest.files[f]!.sha256);
    expect(wrong).toEqual([]);
    for (const [name, entry] of Object.entries(manifest.files)) expect(snapshotFile(entry.url)).toBe(name);
  }, 60_000); // reads and hashes every file (8,000+)

  it("is made from the frozen config, covers every airport and tail, and stays under 30 MB", () => {
    expect(manifest.frozen_config_sha256).toBe(FROZEN.config_hash);
    expect(manifest.counts).toMatchObject({ airports: 326, variants: 6, runs: 10 });
    const states = Object.keys(manifest.files).filter((f) => /^runs\/[^/]+\/states~airport=/.test(f));
    expect(states).toHaveLength(10 * 326); // every run x every airport
    const runIds = new Set(FROZEN.runs.flatMap((r) => [r.outage.run_id, r.no_outage.run_id]));
    expect(new Set(states.map((f) => f.split("/")[1]))).toEqual(runIds);
    const sum = Object.values(manifest.files).reduce((a, f) => a + f.bytes, 0);
    expect(manifest.total_bytes).toBe(sum);
    const total = onDisk.reduce((a, f) => a + statSync(join(SNAPSHOT, f)).size, 0);
    expect(total).toBeLessThan(30e6);
    const tails = Object.keys(manifest.files).filter((f) => f.includes("/network/tail/")).length;
    expect(tails).toBe(manifest.counts.tails);
  });
});
