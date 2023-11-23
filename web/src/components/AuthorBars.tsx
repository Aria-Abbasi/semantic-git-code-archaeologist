import { formatPercent } from "../lib/scale";
import type { AuthorEntry } from "../types";

interface AuthorBarsProps {
  authors: AuthorEntry[];
  busFactor: number | null;
}

export function AuthorBars({ authors, busFactor }: AuthorBarsProps) {
  const ranked = authors.slice(0, 6);
  return (
    <section className="panel" aria-labelledby="authors-heading">
      <div className="panel-header">
        <div>
          <h2 id="authors-heading">Author concentration</h2>
          <p className="muted">
            {busFactor === null
              ? "share of commits touching the repository"
              : "bus factor " + String(busFactor) + " on the selected lineage"}
          </p>
        </div>
      </div>
      {ranked.length === 0 ? (
        <p className="empty">No commits in the analysed window.</p>
      ) : (
        <ul className="author-list">
          {ranked.map((author) => (
            <li key={author.email}>
              <div className="author-line">
                <span className="author-name">{author.name}</span>
                <span className="author-share">{formatPercent(author.share)}</span>
              </div>
              <span className="bar-track" aria-hidden="true">
                <span
                  className="bar-fill author"
                  style={{ width: Math.max(2, author.share * 100) + "%" }}
                />
              </span>
              <span className="author-meta">
                {author.commits} commit{author.commits === 1 ? "" : "s"} /{" "}
                {author.email}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
