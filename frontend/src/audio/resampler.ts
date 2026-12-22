/**
 * Converts a live stream of samples to a lower rate.
 *
 * Phones and laptops record at 44.1 or 48 kHz and the recognizer wants 16.
 * Picking every third sample folds high sounds such as "s" down into the
 * speech band as noise, so this filters first (a windowed sinc). It also
 * carries its position between blocks, so no samples go missing at the joins.
 */
export class Resampler {
  private readonly step: number;
  private readonly reach: number; // input samples used on each side of an output
  private readonly cutoff: number;
  private tail: Float32Array<ArrayBufferLike>;
  private at: number; // where the next output falls, measured from tail[0]

  constructor(from: number, to: number, lobes = 12) {
    this.step = from / to;
    this.cutoff = Math.min(1, to / from) * 0.95;
    this.reach = Math.ceil(lobes / this.cutoff);
    this.tail = new Float32Array(this.reach);
    this.at = this.reach;
  }

  push(block: Float32Array): Float32Array {
    const input = new Float32Array(this.tail.length + block.length);
    input.set(this.tail);
    input.set(block, this.tail.length);

    const out: number[] = [];
    let at = this.at;
    for (; at + this.reach < input.length; at += this.step) out.push(this.sample(input, at));

    const used = Math.max(0, Math.floor(at) - this.reach);
    this.tail = input.slice(used);
    this.at = at - used;
    return Float32Array.from(out);
  }

  private sample(input: Float32Array, at: number): number {
    const from = Math.ceil(at - this.reach);
    const to = Math.floor(at + this.reach);
    let sum = 0;
    let weight = 0;
    for (let i = Math.max(0, from); i <= to; i++) {
      const x = i - at;
      const angle = Math.PI * x * this.cutoff;
      const sinc = x === 0 ? 1 : Math.sin(angle) / angle;
      const hann = 0.5 + 0.5 * Math.cos((Math.PI * x) / (this.reach + 1));
      const w = sinc * hann;
      sum += (input[i] ?? 0) * w;
      weight += w;
    }
    return sum / weight;
  }
}

export function toPcm16(samples: Float32Array): Int16Array<ArrayBuffer> {
  const out = new Int16Array(samples.length);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i] ?? 0));
    out[i] = Math.round(s * 32767);
  }
  return out;
}
