// Visual highlighting of query words inside a result snippet. Display only: ranking is done
// entirely by the backend's hybrid search.

const STOPWORDS = new Set([
  "the", "and", "for", "are", "but", "not", "you", "all", "any", "can", "had", "her", "was", "one", "our",
  "out", "has", "have", "how", "its", "what", "when", "where", "which", "who", "why", "with", "this", "that",
  "from", "into", "than", "then", "them", "they", "were", "will", "your", "about", "does", "did",
]);

export function queryTerms(query: string): string[] {
  const terms = query
    .toLowerCase()
    .split(/[^\p{L}\p{N}]+/u)
    .filter((t) => t.length >= 3 && !STOPWORDS.has(t));
  return [...new Set(terms)].sort((a, b) => b.length - a.length);
}

export interface Segment {
  text: string;
  match: boolean;
}

function escapeRegExp(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** Split text into matched / unmatched segments for the given query (case-insensitive, word starts). */
export function highlightSegments(text: string, query: string): Segment[] {
  const terms = queryTerms(query);
  if (terms.length === 0 || !text) return [{ text, match: false }];
  const re = new RegExp(`(?<![\\p{L}\\p{N}])(${terms.map(escapeRegExp).join("|")})`, "giu");
  const out: Segment[] = [];
  let last = 0;
  for (const m of text.matchAll(re)) {
    const start = m.index ?? 0;
    if (start > last) out.push({ text: text.slice(last, start), match: false });
    out.push({ text: m[0], match: true });
    last = start + m[0].length;
  }
  if (last < text.length) out.push({ text: text.slice(last), match: false });
  return out;
}
