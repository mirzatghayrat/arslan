/**
 * A table column of numbers lines up on the right, so its figures can be compared down the page. Markdown has a mark for that
 * and models seldom write it, so a column with no alignment of its own and nothing but numbers under its heading gets it here.
 */
type Node = { type: string; value?: string; align?: (string | null)[] | null; children?: Node[] };

/** One amount: a sign or currency before it and one short unit after it are fine. A date, a range or a version is not one. */
const AMOUNT = /^[~≈<>]?\s?[+\-−]?[$€£¥]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:\s?[^\s\d.,:/\-]{1,6})?$/;
const NOTHING = /^[-–—]?$/;

const text = (node: Node): string => node.value ?? (node.children ?? []).map(text).join('');

function alignTable(table: Node) {
  const rows = (table.children ?? []).slice(1).map((row) => (row.children ?? []).map((cell) => text(cell).trim()));
  const columns = table.children?.[0]?.children?.length ?? 0;
  table.align = Array.from({ length: columns }, (_, i) => {
    const asked = table.align?.[i];
    if (asked) return asked;
    const filled = rows.map((row) => row[i] ?? '').filter((cell) => !NOTHING.test(cell));
    return filled.length > 0 && filled.every((cell) => AMOUNT.test(cell)) ? 'right' : null;
  });
}

function walk(node: Node) {
  if (node.type === 'table') alignTable(node);
  else node.children?.forEach(walk);
}

export function remarkNumberColumns() {
  return (tree: unknown) => walk(tree as Node);
}
