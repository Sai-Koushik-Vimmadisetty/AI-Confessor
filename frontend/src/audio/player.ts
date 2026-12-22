import type { AudioHeader } from '../protocol';
import { createMeter } from './mic';

export interface Sentence {
  turn: number;
  seq: number;
  text: string;
}

interface Queued extends Sentence {
  sound: Promise<AudioBuffer> | { say: string };
}

/**
 * Plays a reply one sentence at a time and says exactly when each one starts.
 *
 * That timing is what lets the screen show words as they are heard, and lets
 * the server know how far the listener got when they interrupt.
 */
export class Player {
  onStart: (sentence: Sentence) => void = () => {};
  onIdle: () => void = () => {};

  private queue: Queued[] = [];
  private stopCurrent: (() => void) | null = null;
  private run = 0; // goes up on every stop, so late callbacks can tell they're stale
  private busy = false;
  private readonly meter;
  private readonly out;

  constructor(private readonly context: AudioContext) {
    this.meter = createMeter(context);
    this.out = context.createGain();
    this.out.connect(this.meter.node);
    this.meter.node.connect(context.destination);
  }

  get playing() {
    return this.busy;
  }

  level = () => (this.busy ? this.meter.read() : 0);

  addAudio(header: AudioHeader, data: ArrayBuffer) {
    this.add({ ...header, sound: this.decode(header, data) });
  }

  /** Read this one with the device's own voice. */
  addSpoken(sentence: Sentence, say: string) {
    this.add({ ...sentence, sound: { say } });
  }

  /** Silence now. Anything not yet started is dropped. */
  stop() {
    this.run++;
    this.queue = [];
    this.busy = false;
    this.stopCurrent?.();
    this.stopCurrent = null;
  }

  /** Stop reading aloud, but report the rest as delivered so the text still appears. */
  finishSilently() {
    const rest = this.queue;
    const was = this.busy;
    this.stop();
    for (const sentence of rest) this.onStart(sentence);
    if (was) this.onIdle();
  }

  private add(item: Queued) {
    this.queue.push(item);
    if (!this.busy) void this.next();
  }

  private async next() {
    const run = this.run;
    const item = this.queue.shift();
    if (!item) {
      this.busy = false;
      this.onIdle();
      return;
    }
    this.busy = true;
    let started = false;
    const start = () => {
      if (!started) this.onStart(item);
      started = true;
    };
    try {
      if ('say' in item.sound) {
        start();
        await this.say(item.sound.say);
      } else {
        const buffer = await item.sound;
        if (run !== this.run) return;
        start();
        await this.play(buffer);
      }
    } catch {
      // This sentence can't be played. Its words are still shown, so go on.
      if (run === this.run) start();
    }
    if (run === this.run) void this.next();
  }

  private async decode(header: AudioHeader, data: ArrayBuffer): Promise<AudioBuffer> {
    if (header.format === 'mp3') return this.context.decodeAudioData(data);
    const pcm = new Int16Array(data);
    const buffer = this.context.createBuffer(1, pcm.length, header.sample_rate);
    const channel = buffer.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) channel[i] = (pcm[i] ?? 0) / 32768;
    return buffer;
  }

  private play(buffer: AudioBuffer): Promise<void> {
    return new Promise((resolve) => {
      const source = this.context.createBufferSource();
      const fade = this.context.createGain();
      source.buffer = buffer;
      source.connect(fade).connect(this.out);
      source.onended = () => resolve();
      source.start();
      this.stopCurrent = () => {
        // A few milliseconds of fade avoids a click.
        const now = this.context.currentTime;
        fade.gain.setValueAtTime(1, now);
        fade.gain.linearRampToValueAtTime(0, now + 0.03);
        source.stop(now + 0.04);
        resolve();
      };
    });
  }

  private say(text: string): Promise<void> {
    const synth = window.speechSynthesis;
    if (!synth || !text) return Promise.resolve();
    return new Promise((resolve) => {
      const utterance = new SpeechSynthesisUtterance(text);
      const english = synth.getVoices().filter((v) => v.lang.startsWith('en'));
      // Some browser voices send text to the cloud. Use one that stays on the device.
      const local = english.find((v) => v.localService);
      if (local) utterance.voice = local;
      // Some phones never report the end of an utterance, so don't wait forever.
      const limit = setTimeout(resolve, 2000 + text.length * 120);
      const done = () => {
        clearTimeout(limit);
        resolve();
      };
      utterance.onend = done;
      utterance.onerror = done;
      synth.speak(utterance);
      if (synth.paused) synth.resume();
      this.stopCurrent = () => {
        synth.cancel();
        done();
      };
    });
  }
}
