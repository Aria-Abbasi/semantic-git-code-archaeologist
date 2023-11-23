export interface LineageRecordLike {
  sha: string;
  name: string;
  file: string;
  start_line: number;
  end_line: number;
  lines_added: number;
  lines_deleted: number;
  complexity: number;
}

export interface LineageSummary {
  commits: number;
  linesAdded: number;
  linesDeleted: number;
  peakComplexity: number;
  renames: number;
  moves: number;
}

export interface LineageTransition {
  sha: string;
  kind: "rename" | "move";
  before: string;
  after: string;
}

export interface CommitGroup<T extends LineageRecordLike> {
  sha: string;
  records: T[];
}

export function summariseLineage(
  records: readonly LineageRecordLike[],
): LineageSummary {
  let linesAdded = 0;
  let linesDeleted = 0;
  let peakComplexity = 0;
  let renames = 0;
  let moves = 0;
  let previous: LineageRecordLike | undefined;
  for (const record of records) {
    linesAdded += record.lines_added;
    linesDeleted += record.lines_deleted;
    peakComplexity = Math.max(peakComplexity, record.complexity);
    if (previous) {
      if (previous.name !== record.name) {
        renames += 1;
      }
      if (previous.file !== record.file) {
        moves += 1;
      }
    }
    previous = record;
  }
  return {
    commits: new Set(records.map((record) => record.sha)).size,
    linesAdded,
    linesDeleted,
    peakComplexity,
    renames,
    moves,
  };
}

export function detectTransitions(
  records: readonly LineageRecordLike[],
): LineageTransition[] {
  const transitions: LineageTransition[] = [];
  let previous: LineageRecordLike | undefined;
  for (const record of records) {
    if (previous) {
      if (previous.name !== record.name) {
        transitions.push({
          sha: record.sha,
          kind: "rename",
          before: previous.name,
          after: record.name,
        });
      }
      if (previous.file !== record.file) {
        transitions.push({
          sha: record.sha,
          kind: "move",
          before: previous.file,
          after: record.file,
        });
      }
    }
    previous = record;
  }
  return transitions;
}

export function groupByCommit<T extends LineageRecordLike>(
  records: readonly T[],
): CommitGroup<T>[] {
  const groups: CommitGroup<T>[] = [];
  for (const record of records) {
    const last = groups[groups.length - 1];
    if (last && last.sha === record.sha) {
      last.records.push(record);
    } else {
      groups.push({ sha: record.sha, records: [record] });
    }
  }
  return groups;
}

export function recordSpan(record: LineageRecordLike): string {
  return "L" + record.start_line + "-L" + record.end_line;
}
