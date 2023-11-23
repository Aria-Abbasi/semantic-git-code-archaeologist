import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  DEFAULT_PHYSICS,
  createLayout,
  nextAlpha,
  step,
  type Body,
  type Link,
} from "../lib/physics";
import { moduleColor, nodeRadius, riskBand } from "../lib/scale";
import type { GraphEdge, GraphNode } from "../types";

const EDGE_COLORS: Record<GraphEdge["kind"], string> = {
  import: "#6ea8fe",
  call: "#f0a35e",
  "co-change": "#a78bfa",
};

const RISK_COLORS: Record<string, string> = {
  low: "#3fb950",
  moderate: "#d29922",
  high: "#f0883e",
  critical: "#f85149",
};

const EMPTY_SIZE = { width: 0, height: 0 };

interface ForceGraphProps {
  nodes: GraphNode[];
  edges: GraphEdge[];
  selectedId: string | null;
  onSelect: (nodeId: string) => void;
}

export function ForceGraph({
  nodes,
  edges,
  selectedId,
  onSelect,
}: ForceGraphProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const bodiesRef = useRef<Body[]>([]);
  const linksRef = useRef<Link[]>([]);
  const alphaRef = useRef(1);
  const frameRef = useRef<number | null>(null);
  const sizeRef = useRef(EMPTY_SIZE);
  const selectedRef = useRef<string | null>(selectedId);
  const hoveredRef = useRef<string | null>(null);
  const selectRef = useRef(onSelect);
  const drawRef = useRef<() => void>(() => undefined);
  const [size, setSize] = useState(EMPTY_SIZE);
  const [restartKey, setRestartKey] = useState(0);

  selectRef.current = onSelect;

  const nodeIndex = useMemo(
    () => new Map(nodes.map((node) => [node.id, node])),
    [nodes],
  );

  useEffect(() => {
    const container = containerRef.current;
    if (!container) {
      return;
    }
    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (!entry) {
        return;
      }
      const width = Math.max(0, Math.round(entry.contentRect.width));
      const height = Math.max(0, Math.round(entry.contentRect.height));
      setSize((current) =>
        current.width === width && current.height === height
          ? current
          : { width, height },
      );
    });
    observer.observe(container);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (nodes.length === 0) {
      bodiesRef.current = [];
      linksRef.current = [];
      return;
    }
    const width = sizeRef.current.width || 800;
    const height = sizeRef.current.height || 520;
    const existing = new Map(
      bodiesRef.current.map((body) => [body.id, body]),
    );
    const fresh = createLayout(
      nodes.map((node) => node.id),
      width,
      height,
    );
    bodiesRef.current = fresh.map((body) => {
      const node = nodeIndex.get(body.id);
      const radius = Math.max(6, nodeRadius(node?.risk ?? 0));
      const previous = existing.get(body.id);
      return previous ? { ...previous, radius } : { ...body, radius };
    });
    linksRef.current = edges.map((edge) => ({
      source: edge.source,
      target: edge.target,
      weight: edge.weight,
    }));
    alphaRef.current = 1;
  }, [nodes, edges, nodeIndex]);

  useEffect(() => {
    selectedRef.current = selectedId;
    drawRef.current();
  }, [selectedId]);

  useEffect(() => {
    if (size.width < 10 || size.height < 10) {
      return;
    }
    const canvas = canvasRef.current;
    if (!canvas) {
      return;
    }
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(size.width * ratio);
    canvas.height = Math.round(size.height * ratio);
    const context = canvas.getContext("2d");
    if (!context) {
      return;
    }
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    sizeRef.current = size;

    const draw = (): void => {
      const bodies = bodiesRef.current;
      const byId = new Map(bodies.map((body) => [body.id, body]));
      context.clearRect(0, 0, size.width, size.height);
      context.lineCap = "round";

      for (const edge of edges) {
        const source = byId.get(edge.source);
        const target = byId.get(edge.target);
        if (!source || !target) {
          continue;
        }
        const active =
          selectedRef.current === edge.source ||
          selectedRef.current === edge.target;
        context.globalAlpha = active ? 0.85 : 0.16;
        context.strokeStyle = EDGE_COLORS[edge.kind] ?? "#8b949e";
        context.lineWidth = active ? 2.4 : 1;
        context.beginPath();
        context.moveTo(source.x, source.y);
        context.lineTo(target.x, target.y);
        context.stroke();
      }
      context.globalAlpha = 1;

      for (const body of bodies) {
        const node = nodeIndex.get(body.id);
        if (!node) {
          continue;
        }
        const selected = selectedRef.current === node.id;
        const hovered = hoveredRef.current === node.id;
        context.beginPath();
        context.arc(body.x, body.y, body.radius, 0, Math.PI * 2);
        context.fillStyle =
          node.kind === "module" ? "#2f3640" : moduleColor(node.file);
        context.fill();
        context.lineWidth = selected ? 3 : 1.6;
        context.strokeStyle = selected
          ? "#f0f6fc"
          : (RISK_COLORS[riskBand(node.risk)] ?? "#8b949e");
        context.stroke();

        if (hovered || selected) {
          context.beginPath();
          context.arc(body.x, body.y, body.radius + 4, 0, Math.PI * 2);
          context.strokeStyle = "rgba(240, 246, 252, 0.5)";
          context.lineWidth = 1;
          context.stroke();
        }

        const showLabel =
          selected ||
          hovered ||
          (node.kind === "function" && (node.risk >= 20 || node.degree >= 3));
        if (showLabel) {
          const label =
            node.kind === "module" ? node.file : node.label;
          context.font =
            "11px ui-sans-serif, system-ui, -apple-system, sans-serif";
          context.textAlign = "center";
          context.textBaseline = "top";
          context.lineWidth = 3;
          context.strokeStyle = "rgba(9, 12, 17, 0.85)";
          context.strokeText(label, body.x, body.y + body.radius + 4);
          context.fillStyle = selected ? "#f0f6fc" : "#b7c0cc";
          context.fillText(label, body.x, body.y + body.radius + 4);
        }
      }
    };

    drawRef.current = draw;
    draw();

    const tick = (): void => {
      step(
        bodiesRef.current,
        linksRef.current,
        DEFAULT_PHYSICS,
        alphaRef.current,
        size.width,
        size.height,
      );
      alphaRef.current = nextAlpha(alphaRef.current);
      draw();
      if (alphaRef.current > 0.0035) {
        frameRef.current = window.requestAnimationFrame(tick);
      } else {
        frameRef.current = null;
      }
    };
    if (frameRef.current !== null) {
      window.cancelAnimationFrame(frameRef.current);
    }
    alphaRef.current = 1;
    frameRef.current = window.requestAnimationFrame(tick);

    return () => {
      if (frameRef.current !== null) {
        window.cancelAnimationFrame(frameRef.current);
        frameRef.current = null;
      }
    };
  }, [size, nodes, edges, restartKey, nodeIndex]);

  const locate = useCallback((clientX: number, clientY: number): Body | null => {
    const canvas = canvasRef.current;
    if (!canvas) {
      return null;
    }
    const rect = canvas.getBoundingClientRect();
    const x = clientX - rect.left;
    const y = clientY - rect.top;
    let closest: Body | null = null;
    let closestDistance = Number.POSITIVE_INFINITY;
    for (const body of bodiesRef.current) {
      const distance = Math.hypot(body.x - x, body.y - y);
      if (distance < closestDistance && distance <= Math.max(body.radius + 7, 13)) {
        closest = body;
        closestDistance = distance;
      }
    }
    return closest;
  }, []);

  const handleClick = (event: React.MouseEvent<HTMLCanvasElement>): void => {
    const body = locate(event.clientX, event.clientY);
    if (body) {
      selectRef.current(body.id);
    }
  };

  const handleMove = (event: React.MouseEvent<HTMLCanvasElement>): void => {
    const body = locate(event.clientX, event.clientY);
    const next = body ? body.id : null;
    const canvas = canvasRef.current;
    if (canvas) {
      canvas.style.cursor = next ? "pointer" : "default";
    }
    if (next !== hoveredRef.current) {
      hoveredRef.current = next;
      drawRef.current();
    }
  };

  const reheat = (): void => {
    alphaRef.current = 1;
    setRestartKey((value) => value + 1);
  };

  return (
    <section className="panel graph-panel" aria-labelledby="graph-heading">
      <div className="panel-header">
        <div>
          <h2 id="graph-heading">Dependency graph</h2>
          <p className="muted">
            {nodes.length} nodes and {edges.length} edges at HEAD
          </p>
        </div>
        <button type="button" className="button ghost" onClick={reheat}>
          Re-layout
        </button>
      </div>
      <div className="graph-canvas-wrap" ref={containerRef}>
        <canvas
          ref={canvasRef}
          onClick={handleClick}
          onMouseMove={handleMove}
          onMouseLeave={() => {
            hoveredRef.current = null;
            drawRef.current();
          }}
          role="img"
          aria-label="Force directed graph of modules and functions sized by risk"
        />
        {nodes.length === 0 ? (
          <p className="empty">No parsable functions were found at this revision.</p>
        ) : null}
      </div>
      <ul className="graph-legend" aria-label="Edge types">
        <li>
          <span className="swatch import" /> import
        </li>
        <li>
          <span className="swatch call" /> call
        </li>
        <li>
          <span className="swatch cochange" /> co-change
        </li>
        <li className="legend-note">Node colour follows the module, ring follows risk</li>
      </ul>
    </section>
  );
}
