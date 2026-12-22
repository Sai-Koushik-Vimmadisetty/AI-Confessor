import { describe, expect, it } from 'vitest';
import { Resampler, toPcm16 } from '../src/audio/resampler';

const tone = (hz: number, rate: number, seconds: number) =>
  Float32Array.from({ length: rate * seconds }, (_, i) => Math.sin((2 * Math.PI * hz * i) / rate));

const rms = (x: Float32Array) => Math.sqrt(x.reduce((sum, s) => sum + s * s, 0) / x.length);

/** Feed it the way the browser does: 128 samples at a time. */
function convert(input: Float32Array, from: number, to = 16_000) {
  const resampler = new Resampler(from, to);
  const out: number[] = [];
  for (let i = 0; i < input.length; i += 128) {
    out.push(...resampler.push(input.subarray(i, i + 128)));
  }
  return Float32Array.from(out);
}

describe.each([48_000, 44_100, 16_000, 8_000])('from %i Hz', (from) => {
  it('loses no time', () => {
    // Version 1 dropped 1.6% of the audio at 48 kHz.
    const out = convert(tone(440, from, 2), from);
    expect(Math.abs(out.length - 32_000)).toBeLessThan(60);
  });

  it('keeps speech frequencies intact', () => {
    const out = convert(tone(1000, from, 1), from);
    const want = tone(1000, 16_000, 1);
    const middle = [4000, 12_000] as const;
    expect(rms(out.slice(...middle))).toBeCloseTo(rms(want.slice(...middle)), 1);
  });
});

it('removes sounds too high to represent instead of folding them into speech', () => {
  const out = convert(tone(11_000, 48_000, 1), 48_000);
  expect(rms(out.slice(4000, 12_000))).toBeLessThan(0.01);
});

it('joins blocks without clicks', () => {
  const out = convert(tone(440, 48_000, 1), 48_000).slice(2000, 14_000);
  const steepest = Math.max(...out.slice(1).map((s, i) => Math.abs(s - (out[i] ?? 0))));
  expect(steepest).toBeLessThan((2 * Math.PI * 440) / 16_000 + 0.01);
});

it('clips instead of wrapping around', () => {
  expect([...toPcm16(Float32Array.of(2, -2, 0))]).toEqual([32767, -32767, 0]);
});
