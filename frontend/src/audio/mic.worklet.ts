/** Runs on the audio thread: microphone in, 100 ms blocks of 16 kHz PCM out. */

import { Resampler, toPcm16 } from './resampler';

declare const sampleRate: number;
declare function registerProcessor(name: string, processor: unknown): void;
declare class AudioWorkletProcessor {
  readonly port: MessagePort;
}

const RATE = 16_000;
const BLOCK = RATE / 10;

class MicProcessor extends AudioWorkletProcessor {
  private readonly resampler = new Resampler(sampleRate, RATE);
  private block = new Float32Array(BLOCK);
  private filled = 0;

  process([input]: Float32Array[][]): boolean {
    const channel = input?.[0];
    if (!channel?.length) return true;
    for (const sample of this.resampler.push(channel)) {
      this.block[this.filled++] = sample;
      if (this.filled === BLOCK) {
        const pcm = toPcm16(this.block).buffer;
        this.port.postMessage(pcm, [pcm]);
        this.filled = 0;
      }
    }
    return true;
  }
}

registerProcessor('mic', MicProcessor);
