export interface Body {
  id: string;
  x: number;
  y: number;
  vx: number;
  vy: number;
  radius: number;
}

export interface Link {
  source: string;
  target: string;
  weight: number;
}

export interface PhysicsOptions {
  repulsion: number;
  springStrength: number;
  springLength: number;
  damping: number;
  centerStrength: number;
  maxVelocity: number;
}

export const DEFAULT_PHYSICS: PhysicsOptions = {
  repulsion: 2600,
  springStrength: 0.012,
  springLength: 110,
  damping: 0.86,
  centerStrength: 0.0015,
  maxVelocity: 14,
};

const GOLDEN_ANGLE = 2.399963229728653;

export function createLayout(
  ids: readonly string[],
  width: number,
  height: number,
): Body[] {
  const safeWidth = Math.max(1, width);
  const safeHeight = Math.max(1, height);
  const spacing = Math.min(safeWidth, safeHeight) * 0.045;
  return ids.map((id, index) => {
    const angle = index * GOLDEN_ANGLE;
    const radius = Math.sqrt(index + 0.5) * spacing;
    return {
      id,
      x: safeWidth / 2 + Math.cos(angle) * radius,
      y: safeHeight / 2 + Math.sin(angle) * radius,
      vx: 0,
      vy: 0,
      radius: 5,
    };
  });
}

export function applyRepulsion(
  bodies: readonly Body[],
  options: PhysicsOptions,
  alpha: number,
): void {
  for (let i = 0; i < bodies.length; i += 1) {
    for (let j = i + 1; j < bodies.length; j += 1) {
      const first = bodies[i];
      const second = bodies[j];
      if (!first || !second) {
        continue;
      }
      let dx = second.x - first.x;
      let dy = second.y - first.y;
      let distanceSq = dx * dx + dy * dy;
      if (distanceSq < 0.01) {
        dx = 0.5 + ((i * 31 + j * 17) % 10) / 10;
        dy = 0.5 - ((i * 13 + j * 7) % 10) / 10;
        distanceSq = dx * dx + dy * dy;
      }
      const distance = Math.sqrt(distanceSq);
      const force = (options.repulsion * alpha) / distanceSq;
      const fx = (dx / distance) * force;
      const fy = (dy / distance) * force;
      first.vx -= fx;
      first.vy -= fy;
      second.vx += fx;
      second.vy += fy;
    }
  }
}

export function applySprings(
  bodies: readonly Body[],
  links: readonly Link[],
  options: PhysicsOptions,
): void {
  const index = new Map(bodies.map((body) => [body.id, body]));
  for (const link of links) {
    const first = index.get(link.source);
    const second = index.get(link.target);
    if (!first || !second) {
      continue;
    }
    const dx = second.x - first.x;
    const dy = second.y - first.y;
    const distance = Math.sqrt(dx * dx + dy * dy) || 0.001;
    const weight = Math.min(3, Math.max(1, link.weight));
    const force =
      (distance - options.springLength) * options.springStrength * weight;
    const fx = (dx / distance) * force;
    const fy = (dy / distance) * force;
    first.vx += fx;
    first.vy += fy;
    second.vx -= fx;
    second.vy -= fy;
  }
}

export function integrate(
  bodies: readonly Body[],
  options: PhysicsOptions,
  width: number,
  height: number,
): void {
  const centerX = width / 2;
  const centerY = height / 2;
  for (const body of bodies) {
    body.vx += (centerX - body.x) * options.centerStrength;
    body.vy += (centerY - body.y) * options.centerStrength;
    const speed = Math.hypot(body.vx, body.vy);
    if (speed > options.maxVelocity) {
      body.vx = (body.vx / speed) * options.maxVelocity;
      body.vy = (body.vy / speed) * options.maxVelocity;
    }
    body.vx *= options.damping;
    body.vy *= options.damping;
    body.x += body.vx;
    body.y += body.vy;
    const pad = body.radius + 4;
    body.x = Math.min(Math.max(body.x, pad), Math.max(pad, width - pad));
    body.y = Math.min(Math.max(body.y, pad), Math.max(pad, height - pad));
  }
}

export function step(
  bodies: readonly Body[],
  links: readonly Link[],
  options: PhysicsOptions,
  alpha: number,
  width: number,
  height: number,
): void {
  applyRepulsion(bodies, options, alpha);
  applySprings(bodies, links, options);
  integrate(bodies, options, width, height);
}

export function nextAlpha(alpha: number, decay = 0.985, floor = 0.002): number {
  return Math.max(floor, alpha * decay);
}

export function boundingBox(bodies: readonly Body[]): {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
} {
  if (bodies.length === 0) {
    return { minX: 0, minY: 0, maxX: 0, maxY: 0 };
  }
  let minX = Number.POSITIVE_INFINITY;
  let minY = Number.POSITIVE_INFINITY;
  let maxX = Number.NEGATIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;
  for (const body of bodies) {
    minX = Math.min(minX, body.x);
    minY = Math.min(minY, body.y);
    maxX = Math.max(maxX, body.x);
    maxY = Math.max(maxY, body.y);
  }
  return { minX, minY, maxX, maxY };
}
