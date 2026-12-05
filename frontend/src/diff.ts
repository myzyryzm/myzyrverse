/** Word-level diff of two short texts, for before/after cards. Same segment shape as the command bar's diffs. */
export type Seg = [text: string, highlighted: 0 | 1];

const tokens = (s: string) => s.match(/\s+|\w+|[^\w\s]/g) ?? [];

function push(segs: Seg[], text: string, hl: 0 | 1) {
  if (!text) return;
  const last = segs[segs.length - 1];
  if (last && last[1] === hl) last[0] += text;
  else segs.push([text, hl]);
}

/** Segments of the old and the new text, with the words that differ highlighted. */
export function wordDiff(a: string, b: string): [Seg[], Seg[]] {
  const ta = tokens(a), tb = tokens(b);
  const n = ta.length, m = tb.length;
  if (n * m > 4_000_000) return [[[a, 1]], [[b, 1]]]; // too long to diff by word: show both whole
  // LCS lengths from the end, so the walk below goes forward.
  const L = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1));
  for (let i = n - 1; i >= 0; i--)
    for (let j = m - 1; j >= 0; j--)
      L[i][j] = ta[i] === tb[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  const sa: Seg[] = [], sb: Seg[] = [];
  let i = 0, j = 0;
  while (i < n || j < m) {
    if (i < n && j < m && ta[i] === tb[j]) { push(sa, ta[i], 0); push(sb, tb[j], 0); i++; j++; }
    else if (j < m && (i === n || L[i][j + 1] >= L[i + 1][j])) push(sb, tb[j++], 1);
    else push(sa, ta[i++], 1);
  }
  return [joinGaps(sa), joinGaps(sb)];
}

/** Mark the spaces between two changed words too, so a changed phrase reads as one block. */
function joinGaps(segs: Seg[]): Seg[] {
  const out: Seg[] = [];
  segs.forEach(([t, hl], k) => {
    const gap = !hl && /^\s+$/.test(t) && segs[k - 1]?.[1] === 1 && segs[k + 1]?.[1] === 1;
    push(out, t, gap ? 1 : hl);
  });
  return out;
}
