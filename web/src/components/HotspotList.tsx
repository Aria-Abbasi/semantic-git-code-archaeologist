import { formatPercent, riskBand } from "../lib/scale";
import type { Hotspot } from "../types";

interface HotspotListProps {
  hotspots: Hotspot[];
  selectedId: string | null;
  onSelect: (hotspot: Hotspot) => void;
}

export function HotspotList({
  hotspots,
  selectedId,
  onSelect,
}: HotspotListProps) {
  const ranked = hotspots.slice(0, 10);
  return (
    <section className="panel" aria-labelledby="hotspot-heading">
      <div className="panel-header">
        <div>
          <h2 id="hotspot-heading">Hotspot leaderboard</h2>
          <p className="muted">risk x log1p(degree)</p>
        </div>
      </div>
      {ranked.length === 0 ? (
        <p className="empty">No scored functions yet.</p>
      ) : (
        <ol className="hotspot-list">
          {ranked.map((hotspot, index) => {
            const active = hotspot.node_id === selectedId;
            return (
              <li key={hotspot.node_id}>
                <button
                  type="button"
                  className={"hotspot-row" + (active ? " active" : "")}
                  onClick={() => onSelect(hotspot)}
                  aria-pressed={active}
                >
                  <span className="rank">{index + 1}</span>
                  <span className="hotspot-body">
                    <span className="hotspot-title">
                      {hotspot.label}
                      <span className={"badge " + riskBand(hotspot.risk)}>
                        {hotspot.risk.toFixed(1)}
                      </span>
                    </span>
                    <span className="hotspot-file">{hotspot.file}</span>
                    <span className="bar-track" aria-hidden="true">
                      <span
                        className="bar-fill risk"
                        style={{ width: Math.min(100, hotspot.score) + "%" }}
                      />
                    </span>
                    <span className="hotspot-factors">
                      complexity {hotspot.complexity} / churn{" "}
                      {hotspot.churn_commits} / bug{" "}
                      {formatPercent(hotspot.bug_density)} / owner risk{" "}
                      {formatPercent(hotspot.author_risk)}
                    </span>
                  </span>
                  <span className="hotspot-score">{hotspot.score.toFixed(1)}</span>
                </button>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
