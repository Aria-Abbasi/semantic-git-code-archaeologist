import { describe, expect, it } from "vitest";
import {
  DEFAULT_PHYSICS,
  applyRepulsion,
  boundingBox,
  createLayout,
  integrate,
  nextAlpha,
  step,
} from "./physics";

function distanceBetween(
  bodies: Array<{ x: number; y: number }>,
  left: number,
  right: number,
): number {
  const first = bodies[left];
  const second = bodies[right];
  if (!first || !second) {
    return 0;
  }
  return Math.hypot(second.x - first.x, second.y - first.y);
}

describe("createLayout", () => {
  it("is deterministic and keeps bodies inside the viewport", () => {
    const ids = ["a", "b", "c", "d", "e", "f"];
    const first = createLayout(ids, 800, 600);
    const second = createLayout(ids, 800, 600);
    expect(first).toEqual(second);
    expect(first.map((body) => body.id)).toEqual(ids);
    for (const body of first) {
      expect(body.x).toBeGreaterThan(0);
      expect(body.x).toBeLessThan(800);
      expect(body.y).toBeGreaterThan(0);
      expect(body.y).toBeLessThan(600);
    }
  });

  it("reports the bounding box of the current positions", () => {
    const bodies = createLayout(["a", "b"], 400, 400);
    const box = boundingBox(bodies);
    expect(box.maxX).toBeGreaterThanOrEqual(box.minX);
    expect(box.maxY).toBeGreaterThanOrEqual(box.minY);
    expect(boundingBox([])).toEqual({ minX: 0, minY: 0, maxX: 0, maxY: 0 });
  });
});

describe("physics step", () => {
  it("pushes unlinked bodies apart", () => {
    const bodies = createLayout(["a", "b"], 400, 400);
    bodies[0]!.x = 195;
    bodies[0]!.y = 200;
    bodies[1]!.x = 205;
    bodies[1]!.y = 200;
    const before = distanceBetween(bodies, 0, 1);
    const options = { ...DEFAULT_PHYSICS, centerStrength: 0, damping: 0.9 };
    for (let index = 0; index < 6; index += 1) {
      applyRepulsion(bodies, options, 1);
      integrate(bodies, options, 400, 400);
    }
    expect(distanceBetween(bodies, 0, 1)).toBeGreaterThan(before);
  });

  it("pulls linked bodies toward the spring length", () => {
    const bodies = createLayout(["a", "b"], 800, 400);
    bodies[0]!.x = 150;
    bodies[0]!.y = 200;
    bodies[1]!.x = 450;
    bodies[1]!.y = 200;
    const before = distanceBetween(bodies, 0, 1);
    const options = {
      ...DEFAULT_PHYSICS,
      repulsion: 0,
      centerStrength: 0,
      springLength: 100,
      springStrength: 0.02,
    };
    for (let index = 0; index < 5; index += 1) {
      step(
        bodies,
        [{ source: "a", target: "b", weight: 1 }],
        options,
        1,
        800,
        400,
      );
    }
    expect(distanceBetween(bodies, 0, 1)).toBeLessThan(before);
  });

  it("cools the simulation down to a floor", () => {
    expect(nextAlpha(1)).toBeLessThan(1);
    expect(nextAlpha(0.001)).toBe(0.002);
  });
});
