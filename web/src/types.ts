export interface Stats {
  commits: number;
  functions: number;
  modules: number;
  lineages: number;
  edges: number;
  unparsable: number;
  elapsed_ms: number;
  max_commits: number | null;
}

export interface AnalysisSummary {
  id: string;
  repo_path: string;
  head_sha: string;
  created_at: string;
  stats: Stats;
}

export interface TimelineEntry {
  sha: string;
  parents: string[];
  author: string;
  email: string;
  authored_at: string;
  subject: string;
  is_merge: boolean;
  files_changed: number;
  functions_touched: number;
}

export interface AuthorEntry {
  email: string;
  name: string;
  commits: number;
  share: number;
}

export type NodeKind = "module" | "function";
export type EdgeKind = "import" | "call" | "co-change";

export interface GraphNode {
  id: string;
  kind: NodeKind;
  label: string;
  file: string;
  lineage_id: string;
  risk: number;
  degree: number;
}

export interface GraphEdge {
  source: string;
  target: string;
  kind: EdgeKind;
  weight: number;
}

export interface Hotspot {
  node_id: string;
  kind: NodeKind;
  label: string;
  file: string;
  lineage_id: string;
  risk: number;
  degree: number;
  score: number;
  complexity: number;
  churn_lines: number;
  churn_commits: number;
  bug_density: number;
  author_risk: number;
}

export interface RefactorCandidate {
  lineage_id: string;
  name: string;
  file: string;
  complexity: number;
  touches: number;
  author: string;
  risk: number;
}

export interface UnparsableEntry {
  sha: string;
  file: string;
  reason: string;
}

export interface AnalysisDetail extends AnalysisSummary {
  timeline: TimelineEntry[];
  authors: AuthorEntry[];
  nodes: GraphNode[];
  edges: GraphEdge[];
  hotspots: Hotspot[];
  refactor_candidates: RefactorCandidate[];
  unparsable: UnparsableEntry[];
}

export interface LineageRecord {
  ordinal: number;
  sha: string;
  file: string;
  name: string;
  qualname: string;
  fingerprint: string;
  start_line: number;
  end_line: number;
  complexity: number;
  param_count: number;
  calls: string[];
  lines_added: number;
  lines_deleted: number;
}

export interface LineageEvent {
  sha: string;
  kind: "rename" | "move";
  before: string;
  after: string;
}

export interface LineageMetrics {
  complexity: number;
  touches: number;
  lines_added: number;
  lines_deleted: number;
  churn_rate: number;
  bug_density: number;
  top_author: string;
  top_share: number;
  herfindahl: number;
  bus_factor: number;
  entropy_norm: number;
  risk: number;
}

export interface LineageDetail {
  analysis_id: string;
  lineage_id: string;
  origin_name: string;
  name: string;
  qualname: string;
  file: string;
  first_sha: string;
  last_sha: string;
  active: boolean;
  metrics: LineageMetrics;
  events: LineageEvent[];
  records: LineageRecord[];
}
