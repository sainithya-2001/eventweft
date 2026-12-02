/** A source's wording. It is quoted only when it does not already carry its own quotation marks. */
export function hasOwnQuotes(text: string): boolean {
  return /["\u201c\u201d]/.test(text);
}

export function Wording({ text }: { text: string }) {
  if (hasOwnQuotes(text)) return <span className="wording">{text}</span>;
  return <q className="wording">{text}</q>;
}
