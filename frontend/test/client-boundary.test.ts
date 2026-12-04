/**
 * A "use client" module is a boundary: a server component that imports a value from it gets a client reference, not the
 * value. Calling such a function or mapping such an array on the server fails at runtime, and component tests do not see
 * it. So client modules export components (PascalCase functions) and types only; shared values live in lib/.
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

import { describe, expect, it } from "vitest";

const ROOT = join(__dirname, "..");

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return name === "node_modules" || name.startsWith(".") ? [] : files(path);
    return /\.(ts|tsx)$/.test(name) ? [path] : [];
  });
}

const sources = ["app", "components", "lib"].flatMap((d) => files(join(ROOT, d)));
const clientModules = sources.filter((p) => /^\s*["']use client["']/.test(readFileSync(p, "utf-8")));

describe("client module boundaries", () => {
  it("finds the client modules", () => {
    expect(clientModules.map((p) => relative(ROOT, p).replace(/\\/g, "/")).sort()).toEqual([
      "components/BaselineHeadline.tsx",
      "components/ClaimsBrowser.tsx",
      "components/Nav.tsx",
      "components/WovenStrands.tsx",
      "components/network/DataTables.tsx",
      "components/network/FlightsTable.tsx",
      "components/network/NetworkCanvas.tsx",
      "components/validation/SeriesChart.tsx",
      "components/validation/VerifyButton.tsx",
    ]);
  });

  it.each(clientModules.map((p) => [relative(ROOT, p).replace(/\\/g, "/"), p]))("%s exports components and types only", (_name, path) => {
    const text = readFileSync(path, "utf-8");
    const values = [...text.matchAll(/^export\s+(?:async\s+)?(const|let|var|function|class|enum)\s+([A-Za-z0-9_$]+)/gm)].map((m) => ({ kind: m[1], name: m[2]! }));
    const bad = values.filter((v) => v.kind !== "function" || !/^[A-Z]/.test(v.name));
    expect(bad).toEqual([]);
    expect(text).not.toMatch(/^export\s*\{/m); // no re-exports either
  });
});
