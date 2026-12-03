/**
 * The label rule as a check on rendered DOM (requirement 10.1). Every number on screen carries its label, either:
 *  - on itself: a `.labelled` element with its own chip (single-value displays: banner, headline, inspector, hover card), or
 *  - on its column: a table cell whose column header carries a chip with the same label (multi-row tables).
 * A header's chip must match the label the header declares, so a column cannot claim a label it does not show.
 */

function columnLabel(cell: HTMLTableCellElement): string | null {
  const table = cell.closest("table");
  const header = table?.tHead?.rows[0]?.cells[cell.cellIndex];
  if (!header) return null;
  const declared = header.getAttribute("data-column-label") ?? header.querySelector("[data-column-label]")?.getAttribute("data-column-label") ?? null;
  const chip = header.querySelector(".chip")?.getAttribute("data-label") ?? null;
  return declared && chip === declared ? declared : null;
}

/** Descriptions of the numbers that carry no label, on themselves or on their column. Empty when the rule holds. */
export function unlabelledValues(root: ParentNode): string[] {
  const problems: string[] = [];
  for (const el of root.querySelectorAll<HTMLElement>(".labelled")) {
    if (el.querySelector(".chip")) continue;
    const cell = el.closest("td") as HTMLTableCellElement | null;
    const label = el.getAttribute("data-label");
    if (cell && label && columnLabel(cell) === label) continue;
    problems.push(`${label ?? "?"}: "${el.textContent}"`);
  }
  return problems;
}

/** The table cells that carry their own chip: a value whose label differs from its column's. */
export function cellsWithOwnChip(root: ParentNode): HTMLElement[] {
  return [...root.querySelectorAll<HTMLElement>("td .labelled")].filter((el) => el.querySelector(".chip"));
}
