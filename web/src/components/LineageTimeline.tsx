import { detectTransitions, recordSpan, summariseLineage } from "../lib/lineage";
import { formatPercent } from "../lib/scale";
import type { LineageDetail } from "../types";

interface LineageTimelineProps {
  lineage: LineageDetail | null;
  loading: boolean;
  error: string;
  onClose: () => void;
  onRetry: () => void;
}

export function LineageTimeline({
  lineage,
  loading,
  error,
  onClose,
  onRetry,
}: LineageTimelineProps) {
  if (loading) {
    return (
      <section className="panel lineage-panel" aria-live="polite">
        <p className="muted">Loading lineage history...</p>
      </section>
    );
  }

  if (error) {
    return (
      <section className="panel lineage-panel" role="alert">
        <div className="panel-header">
          <h2>Lineage unavailable</h2>
          <button type="button" className="button ghost" onClick={onClose}>
            Close
          </button>
        </div>
        <p className="error-text">{error}</p>
        <button type="button" className="button primary" onClick={onRetry}>
          Retry lookup
        </button>
      </section>
    );
  }

  if (!lineage) {
    return null;
  }

  const summary = summariseLineage(lineage.records);
  const transitions = detectTransitions(lineage.records);
  const eventsBySha = new Map<string, string[]>();
  for (const event of transitions) {
    const label = event.kind + ": " + event.before + " -> " + event.after;
    const bucket = eventsBySha.get(event.sha) ?? [];
    bucket.push(label);
    eventsBySha.set(event.sha, bucket);
  }

  return (
    <section className="panel lineage-panel" aria-labelledby="lineage-heading">
      <div className="panel-header">
        <div>
          <h2 id="lineage-heading">{lineage.name}</h2>
          <p className="muted">
            {lineage.origin_name === lineage.name
              ? lineage.file
              : lineage.origin_name + " in " + lineage.file}
          </p>
        </div>
        <button
          type="button"
          className="button ghost"
          onClick={onClose}
          aria-label="Close lineage timeline"
        >
          Close
        </button>
      </div>

      <dl className="metric-grid">
        <div>
          <dt>risk</dt>
          <dd>{lineage.metrics.risk.toFixed(1)}</dd>
        </div>
        <div>
          <dt>touches</dt>
          <dd>{lineage.metrics.touches}</dd>
        </div>
        <div>
          <dt>peak complexity</dt>
          <dd>{summary.peakComplexity}</dd>
        </div>
        <div>
          <dt>bug density</dt>
          <dd>{formatPercent(lineage.metrics.bug_density)}</dd>
        </div>
        <div>
          <dt>top author</dt>
          <dd>{formatPercent(lineage.metrics.top_share)}</dd>
        </div>
        <div>
          <dt>bus factor</dt>
          <dd>{lineage.metrics.bus_factor}</dd>
        </div>
      </dl>

      <p className="lineage-owner">
        Owner: {lineage.metrics.top_author || "unattributed"} / HHI{" "}
        {lineage.metrics.herfindahl.toFixed(2)} / churn{" "}
        {lineage.metrics.churn_rate.toFixed(1)} lines per touch
      </p>

      <ol className="timeline">
        {lineage.records.map((record) => (
          <li key={record.ordinal} className="timeline-entry">
            <span className="timeline-dot" aria-hidden="true" />
            <div className="timeline-content">
              <div className="timeline-head">
                <span className="sha">{record.sha.slice(0, 8)}</span>
                <span className="muted">
                  {record.file} / {recordSpan(record)}
                </span>
              </div>
              <div className="timeline-meta">
                {record.name} / complexity {record.complexity} / +
                {record.lines_added} -{record.lines_deleted} lines
              </div>
              {eventsBySha.get(record.sha)?.map((label) => (
                <span key={label} className="transition">
                  {label}
                </span>
              ))}
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
