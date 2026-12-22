import { useEffect, useRef } from 'react';
import type { ConfessorClient } from '../client';

/**
 * The pierced screen between you and the confessor.
 *
 * Light shows through the holes: pale from your side as you speak, warm from
 * the other side as it replies. Nothing is drawn behind it, because there is
 * nobody there.
 */
export function Lattice({ client }: { client: ConfessorClient }) {
  const ref = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = ref.current;
    const ink = canvas?.getContext('2d');
    if (!canvas || !ink) return;
    const still = matchMedia('(prefers-reduced-motion: reduce)');

    let width = 0;
    let height = 0;
    let holes: { x: number; y: number; big: boolean }[] = [];
    let quatrefoil = new Path2D();
    let bead = new Path2D();

    const layout = () => {
      const box = canvas.getBoundingClientRect();
      const scale = Math.min(2, devicePixelRatio || 1);
      width = box.width;
      height = box.height;
      canvas.width = Math.round(width * scale);
      canvas.height = Math.round(height * scale);
      ink.setTransform(scale, 0, 0, scale, 0, 0);

      // Whole holes only: fit the pattern to the panel, never slice it.
      const columns = Math.max(6, Math.round(width / 46));
      const pitch = width / columns;
      const rows = Math.max(3, Math.floor(height / pitch));
      const top = (height - rows * pitch) / 2;
      quatrefoil = quatrefoilPath(pitch * 0.4);
      bead = beadPath(pitch * 0.085);
      holes = [];
      for (let r = 0; r < rows; r++) {
        for (let c = 0; c < columns; c++) {
          holes.push({ x: (c + 0.5) * pitch, y: top + (r + 0.5) * pitch, big: true });
          if (c && r) holes.push({ x: c * pitch, y: top + r * pitch, big: false });
        }
      }
    };

    let you = 0;
    let them = 0;
    let thinking = 0;
    const paint = (time: number) => {
      const state = client.getState();
      const level = client.levels();
      you += (level.you - you) * (level.you > you ? 0.5 : 0.12);
      them += (level.them - them) * (level.them > them ? 0.5 : 0.12);
      const busy = state.phase === 'thinking' ? 1 : 0;
      thinking += (busy - thinking) * 0.06;

      const calm = still.matches;
      const t = calm ? 0 : time / 1000;
      const listening = state.mic === 'on' ? 0.12 : 0;

      // Each light has a place and a strength. Holes near it glow.
      const warmX = width * (0.5 + 0.1 * Math.sin(t * 0.31));
      const warmY = height * (0.36 + 0.05 * Math.sin(t * 0.47));
      const breath = calm ? 0.5 : 0.5 + 0.5 * Math.sin(t * 2.1);
      const warm = 0.42 + them * 0.75 + thinking * (0.12 + 0.16 * breath);
      const pale = listening + you * 0.95;
      const span = Math.hypot(width, height);

      ink.clearRect(0, 0, width, height);
      for (const hole of holes) {
        const toWarm = Math.hypot(hole.x - warmX, hole.y - warmY) / span;
        const toPale = Math.hypot((hole.x - width / 2) * 0.7, hole.y - height * 1.05) / span;
        const w = warm * Math.exp(-((toWarm / (0.24 + them * 0.2)) ** 2));
        const p = pale * Math.exp(-((toPale / (0.3 + you * 0.3)) ** 2));
        ink.save();
        ink.translate(hole.x, hole.y);
        const shape = hole.big ? quatrefoil : bead;
        ink.fillStyle = '#150a22';
        ink.fill(shape);
        if (w > 0.01) {
          ink.globalAlpha = Math.min(1, w);
          ink.fillStyle = '#ffc164';
          ink.fill(shape);
        }
        if (p > 0.01) {
          ink.globalAlpha = Math.min(1, p);
          ink.fillStyle = '#d3e4ff';
          ink.fill(shape);
        }
        ink.restore();
      }
    };

    let frame = 0;
    const loop = (time: number) => {
      paint(time);
      frame = requestAnimationFrame(loop);
    };
    const observer = new ResizeObserver(layout);
    observer.observe(canvas);
    layout();
    frame = requestAnimationFrame(loop);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, [client]);

  // biome-ignore lint/a11y/noAriaHiddenOnFocusable: a canvas isn't focusable, and this one is decoration
  return <canvas ref={ref} className="lattice" aria-hidden="true" />;
}

function quatrefoilPath(size: number): Path2D {
  const path = new Path2D();
  const lobe = size * 0.52;
  const out = size * 0.46;
  for (const [x, y] of [
    [0, -out],
    [out, 0],
    [0, out],
    [-out, 0],
  ] as const) {
    path.moveTo(x + lobe, y);
    path.arc(x, y, lobe, 0, Math.PI * 2);
  }
  return path;
}

function beadPath(radius: number): Path2D {
  const path = new Path2D();
  path.arc(0, 0, radius, 0, Math.PI * 2);
  return path;
}
