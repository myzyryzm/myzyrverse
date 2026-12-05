import { wordDiff } from "../diff";

/** What canon says now and what it becomes, with the changed words marked. An empty `becomes` means removed. */
export default function BeforeAfter({ was, becomes }: { was: string; becomes: string }) {
  const removed = !becomes.trim();
  const [a, b] = removed ? [[[was, 0 as const]], []] : wordDiff(was, becomes);
  return (
    <div className="diff before-after">
      {was.trim() ? (
        <div className="diff-line del">
          <span className="diff-op" aria-label="was">−</span>
          <span className="diff-text">{a.map(([t, hl], k) => (hl ? <mark key={k}>{t}</mark> : <span key={k}>{t}</span>))}</span>
        </div>
      ) : (
        <div className="diff-line"><span className="diff-op" /><span className="diff-text muted">(what canon says now is not shown)</span></div>
      )}
      {removed ? (
        <div className="diff-line add"><span className="diff-op" aria-label="becomes">+</span><span className="diff-text muted">(removed)</span></div>
      ) : (
        <div className="diff-line add">
          <span className="diff-op" aria-label="becomes">+</span>
          <span className="diff-text">{b.map(([t, hl], k) => (hl ? <mark key={k}>{t}</mark> : <span key={k}>{t}</span>))}</span>
        </div>
      )}
    </div>
  );
}
