import {
  useCallback,
  useState,
  type FormEvent,
  type ReactElement,
} from "react";
import { AuthorBars } from "./components/AuthorBars";
import { ForceGraph } from "./components/ForceGraph";
import { HotspotList } from "./components/HotspotList";
import { LineageTimeline } from "./components/LineageTimeline";
import { ApiError, analysisClient } from "./lib/api";
import { formatNumber } from "./lib/scale";
import type { AnalysisDetail, Hotspot, LineageDetail } from "./types";

type Status = "idle" | "analyzing" | "ready" | "error";
type LineageStatus = "idle" | "loading" | "error";

interface DisplayError {
  code: string;
  message: string;
}

export default function App(): ReactElement {
  const [repoPath, setRepoPath] = useState("");
  const [depth, setDepth] = useState("500");
  const [status, setStatus] = useState<Status>("idle");
  const [analysis, setAnalysis] = useState<AnalysisDetail | null>(null);
  const [error, setError] = useState<DisplayError | null>(null);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [lineage, setLineage] = useState<LineageDetail | null>(null);
  const [lineageStatus, setLineageStatus] = useState<LineageStatus>("idle");
  const [lineageError, setLineageError] = useState("");
  const [lastLineageId, setLastLineageId] = useState<string | null>(null);

  const openLineage = useCallback(
    async (analysisId: string, lineageId: string): Promise<void> => {
      setLastLineageId(lineageId);
      setLineageStatus("loading");
      setLineageError("");
      try {
        const detail = await analysisClient.getLineage(analysisId, lineageId);
        setLineage(detail);
        setLineageStatus("idle");
      } catch (caught) {
        const message =
          caught instanceof ApiError ? caught.message : "Lineage lookup failed";
        setLineageError(message);
        setLineageStatus("error");
      }
    },
    [],
  );

  const selectNode = useCallback(
    (nodeId: string): void => {
      setSelectedNodeId(nodeId);
      if (!analysis) {
        return;
      }
      const node = analysis.nodes.find((item) => item.id === nodeId);
      if (node?.lineage_id) {
        void openLineage(analysis.id, node.lineage_id);
      }
    },
    [analysis, openLineage],
  );

  const handleHotspot = (hotspot: Hotspot): void => {
    setSelectedNodeId(hotspot.node_id);
    if (analysis && hotspot.lineage_id) {
      void openLineage(analysis.id, hotspot.lineage_id);
    }
  };

  async function handleAnalyze(
    event: FormEvent<HTMLFormElement>,
  ): Promise<void> {
    event.preventDefault();
    const target = repoPath.trim();
    if (!target) {
      setError({
        code: "missing_repo_path",
        message: "Enter a repository path relative to the analysis root.",
      });
      setStatus("error");
      return;
    }
    const parsedDepth = Number.parseInt(depth, 10);
    setStatus("analyzing");
    setError(null);
    setLineage(null);
    setLineageStatus("idle");
    setLastLineageId(null);
    try {
      const summary = await analysisClient.analyze(
        target,
        Number.isFinite(parsedDepth) ? parsedDepth : undefined,
      );
      const detail = await analysisClient.getAnalysis(summary.id);
      setAnalysis(detail);
      setStatus("ready");
      setSelectedNodeId(detail.hotspots[0]?.node_id ?? null);
    } catch (caught) {
      const apiError =
        caught instanceof ApiError
          ? caught
          : new ApiError("Analysis failed", 0, "unknown_error");
      setError({ code: apiError.code, message: apiError.message });
      setStatus("error");
    }
  }

  const closeLineage = (): void => {
    setLineage(null);
    setLineageStatus("idle");
    setLineageError("");
    setLastLineageId(null);
  };

  const retryLineage = (): void => {
    if (analysis && lastLineageId) {
      void openLineage(analysis.id, lastLineageId);
    }
  };

  return (
    <div className="app">
      <header className="hero">
        <div className="hero-copy">
          <p className="eyebrow">structural history forensics</p>
          <h1>Code Archaeologist</h1>
          <p className="lede">
            Follow a Python function through renames, moves and rewrites. Every
            revision is parsed, fingerprinted by AST shape, linked into a
            lineage, then scored for churn, complexity, bug fixes and ownership.
          </p>
        </div>
        <form className="analyze-form" onSubmit={handleAnalyze}>
          <label htmlFor="repo-path">Repository path</label>
          <input
            id="repo-path"
            name="repo-path"
            type="text"
            value={repoPath}
            onChange={(event) => setRepoPath(event.target.value)}
            autoComplete="off"
            spellCheck={false}
            aria-describedby="repo-path-hint"
          />
          <p id="repo-path-hint" className="hint">
            Relative to ARCHAEOLOGIST_ANALYSIS_ROOT, or absolute when allowed.
          </p>
          <div className="form-row">
            <div className="field">
              <label htmlFor="depth">History depth</label>
              <input
                id="depth"
                name="depth"
                type="number"
                min={1}
                max={20000}
                value={depth}
                onChange={(event) => setDepth(event.target.value)}
              />
            </div>
            <button
              type="submit"
              className="button primary"
              disabled={status === "analyzing"}
            >
              {status === "analyzing" ? "Walking history..." : "Analyze repository"}
            </button>
          </div>
        </form>
      </header>

      {status === "error" && error ? (
        <section className="panel error-panel" role="alert">
          <h2>Analysis did not run</h2>
          <p>
            <span className="error-code">{error.code}</span> {error.message}
          </p>
          <button
            type="button"
            className="button ghost"
            onClick={() => setError(null)}
          >
            Dismiss
          </button>
        </section>
      ) : null}

      {status === "idle" ? (
        <section className="panel intro-panel">
          <h2>What this run does</h2>
          <ol className="steps">
            <li>
              <strong>Walk</strong> the newest commits with git plumbing and parse
              every Python blob up to the configured size limit.
            </li>
            <li>
              <strong>Fingerprint</strong> each function by its normalised AST
              structure, ignoring names, literals, docstrings and annotations.
            </li>
            <li>
              <strong>Link</strong> identities across commits by fingerprint,
              rename detection and token similarity, producing stable lineage ids.
            </li>
            <li>
              <strong>Score</strong> complexity, churn, bug-fix density and author
              concentration into a bounded 0 to 100 risk value.
            </li>
            <li>
              <strong>Rank</strong> hotspots by risk times log1p(degree) and draw
              the module, call and co-change graph.
            </li>
          </ol>
          <p className="muted">
            Nothing is executed from the analysed repository: sources are only
            parsed. Start with a path such as <code>.</code> when the service
            root is already the target repository.
          </p>
        </section>
      ) : null}

      {status === "analyzing" ? (
        <section className="panel loading-panel" aria-live="polite">
          <span className="spinner" aria-hidden="true" />
          <div>
            <h2>Walking history</h2>
            <p className="muted">
              Reading revisions, parsing functions and scoring lineages. Large
              histories take longer; reduce the depth to shorten a run.
            </p>
          </div>
        </section>
      ) : null}

      {status === "ready" && analysis ? (
        <main className="workspace">
          <section className="overview panel" aria-labelledby="overview-heading">
            <div className="panel-header">
              <div>
                <h2 id="overview-heading">Analysis {analysis.id}</h2>
                <p className="muted">
                  {analysis.repo_path} at {analysis.head_sha.slice(0, 10)} /{" "}
                  {analysis.created_at}
                </p>
              </div>
              <span className="pill">
                {formatNumber(analysis.stats.elapsed_ms)} ms
              </span>
            </div>
            <dl className="stat-grid">
              <div>
                <dt>commits</dt>
                <dd>{analysis.stats.commits}</dd>
              </div>
              <div>
                <dt>functions</dt>
                <dd>{analysis.stats.functions}</dd>
              </div>
              <div>
                <dt>modules</dt>
                <dd>{analysis.stats.modules}</dd>
              </div>
              <div>
                <dt>edges</dt>
                <dd>{analysis.stats.edges}</dd>
              </div>
              <div>
                <dt>lineages</dt>
                <dd>{analysis.stats.lineages}</dd>
              </div>
              <div>
                <dt>skipped files</dt>
                <dd>{analysis.stats.unparsable}</dd>
              </div>
            </dl>
          </section>

          <div className="main-grid">
            <ForceGraph
              nodes={analysis.nodes}
              edges={analysis.edges}
              selectedId={selectedNodeId}
              onSelect={selectNode}
            />
            <div className="side-column">
              <HotspotList
                hotspots={analysis.hotspots}
                selectedId={selectedNodeId}
                onSelect={handleHotspot}
              />
              <AuthorBars
                authors={analysis.authors}
                busFactor={lineage?.metrics.bus_factor ?? null}
              />
            </div>
          </div>

          <div className="lower-grid">
            <section className="panel" aria-labelledby="history-heading">
              <div className="panel-header">
                <h2 id="history-heading">Commit timeline</h2>
              </div>
              <ol className="commit-list">
                {analysis.timeline.slice(-8).reverse().map((entry) => (
                  <li key={entry.sha}>
                    <div className="commit-head">
                      <span className="sha">{entry.sha.slice(0, 8)}</span>
                      <span className="commit-author">
                        {entry.author} / {entry.functions_touched} functions present
                      </span>
                    </div>
                    <p className="commit-subject">{entry.subject}</p>
                    <p className="commit-meta">
                      {entry.authored_at.slice(0, 10)} / {entry.files_changed} files
                      touched / {entry.functions_touched} functions live
                    </p>
                  </li>
                ))}
              </ol>
            </section>

            <section className="panel" aria-labelledby="refactor-heading">
              <div className="panel-header">
                <h2 id="refactor-heading">Refactor candidates</h2>
              </div>
              {analysis.refactor_candidates.length === 0 ? (
                <p className="empty">
                  No function currently combines complexity 8 or higher, at most
                  two touches and a single owner.
                </p>
              ) : (
                <ul className="candidate-list">
                  {analysis.refactor_candidates.map((candidate) => (
                    <li key={candidate.lineage_id}>
                      <button
                        type="button"
                        className="candidate-row"
                        onClick={() => {
                          setSelectedNodeId("fn:" + candidate.lineage_id);
                          void openLineage(analysis.id, candidate.lineage_id);
                        }}
                      >
                        <span>
                          <span className="candidate-name">{candidate.name}</span>
                          <span className="candidate-file">{candidate.file}</span>
                        </span>
                        <span className="candidate-meta">
                          complexity {candidate.complexity} / {candidate.touches}{" "}
                          touch{candidate.touches === 1 ? "" : "es"}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>

          {analysis.unparsable.length > 0 ? (
            <section className="panel warning-panel" aria-labelledby="skipped-heading">
              <div className="panel-header">
                <h2 id="skipped-heading">Skipped revisions</h2>
              </div>
              <p className="muted">
                These files could not be parsed and were recorded instead of
                aborting the run.
              </p>
              <ul className="skip-list">
                {analysis.unparsable.map((entry) => (
                  <li key={entry.sha + entry.file}>
                    <span className="sha">{entry.sha.slice(0, 8)}</span>{" "}
                    <strong>{entry.file}</strong> <span>{entry.reason}</span>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}

          <LineageTimeline
            lineage={lineage}
            loading={lineageStatus === "loading"}
            error={lineageStatus === "error" ? lineageError : ""}
            onClose={closeLineage}
            onRetry={retryLineage}
          />
        </main>
      ) : null}

      <footer className="footer">
        <p>
          Parses history only. No code from the analysed repository is imported,
          compiled or executed.
        </p>
      </footer>
    </div>
  );
}
