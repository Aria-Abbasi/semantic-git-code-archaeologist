import { describe, expect, it } from "vitest";
import {
  detectTransitions,
  groupByCommit,
  recordSpan,
  summariseLineage,
  type LineageRecordLike,
} from "./lineage";

const records: LineageRecordLike[] = [
  {
    sha: "aaa",
    name: "compute",
    file: "src/core.py",
    start_line: 1,
    end_line: 5,
    lines_added: 5,
    lines_deleted: 0,
    complexity: 2,
  },
  {
    sha: "bbb",
    name: "aggregate",
    file: "src/core.py",
    start_line: 8,
    end_line: 12,
    lines_added: 2,
    lines_deleted: 1,
    complexity: 3,
  },
  {
    sha: "ccc",
    name: "aggregate",
    file: "src/math.py",
    start_line: 3,
    end_line: 7,
    lines_added: 1,
    lines_deleted: 0,
    complexity: 4,
  },
];

describe("summariseLineage", () => {
  it("counts commits, churn peaks, renames and moves", () => {
    const summary = summariseLineage(records);
    expect(summary.commits).toBe(3);
    expect(summary.linesAdded).toBe(8);
    expect(summary.linesDeleted).toBe(1);
    expect(summary.peakComplexity).toBe(4);
    expect(summary.renames).toBe(1);
    expect(summary.moves).toBe(1);
  });

  it("handles an empty lineage", () => {
    expect(summariseLineage([])).toEqual({
      commits: 0,
      linesAdded: 0,
      linesDeleted: 0,
      peakComplexity: 0,
      renames: 0,
      moves: 0,
    });
  });
});

describe("lineage transitions", () => {
  it("reports a rename and a move in commit order", () => {
    const transitions = detectTransitions(records);
    expect(transitions).toEqual([
      {
        sha: "bbb",
        kind: "rename",
        before: "compute",
        after: "aggregate",
      },
      {
        sha: "ccc",
        kind: "move",
        before: "src/core.py",
        after: "src/math.py",
      },
    ]);
  });

  it("formats spans and groups records by commit", () => {
    expect(recordSpan(records[0]!)).toBe("L1-L5");
    const grouped = groupByCommit([
      records[0]!,
      { ...records[1]!, sha: "bbb" },
      { ...records[2]!, sha: "bbb" },
    ]);
    expect(grouped.map((group) => [group.sha, group.records.length])).toEqual([
      ["aaa", 1],
      ["bbb", 2],
    ]);
  });
});
