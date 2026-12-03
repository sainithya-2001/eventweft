/**
 * Server only. In API mode a page must render at request time (it reads the live API), so it calls `connection()`; in
 * snapshot mode it reads committed files and can be prerendered at build time.
 */
import { connection } from "next/server";

import { dataMode } from "@/lib/snapshot";

export async function renderAtRequestTimeInApiMode(env: Record<string, string | undefined> = process.env): Promise<void> {
  if (dataMode(env) === "api") await connection();
}
