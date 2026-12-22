import workletUrl from './mic.worklet.ts?worker&url';

export interface Microphone {
  level: () => number;
  close: () => void;
}

const loaded = new WeakSet<AudioContext>();

/** Starts capturing. Throws a DOMException if the person or the browser says no. */
export async function openMicrophone(
  context: AudioContext,
  onAudio: (pcm: ArrayBuffer) => void,
): Promise<Microphone> {
  const stream = await navigator.mediaDevices.getUserMedia({
    // Echo cancellation keeps the app from hearing its own voice as an interruption.
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  try {
    if (!loaded.has(context)) {
      await context.audioWorklet.addModule(workletUrl);
      loaded.add(context);
    }
  } catch (error) {
    for (const track of stream.getTracks()) track.stop();
    throw error;
  }

  const source = context.createMediaStreamSource(stream);
  const meter = createMeter(context);
  const processor = new AudioWorkletNode(context, 'mic', { numberOfOutputs: 1 });
  processor.port.onmessage = (e: MessageEvent<ArrayBuffer>) => onAudio(e.data);
  source.connect(meter.node);
  source.connect(processor);
  // The worklet outputs silence, but Safari only runs nodes that lead somewhere.
  processor.connect(context.destination);

  return {
    level: meter.read,
    close: () => {
      processor.port.onmessage = null;
      processor.disconnect();
      source.disconnect();
      for (const track of stream.getTracks()) track.stop();
    },
  };
}

export function createMeter(context: AudioContext) {
  const node = context.createAnalyser();
  node.fftSize = 512;
  const samples = new Float32Array(node.fftSize);
  /** Loudness from 0 to 1, scaled so ordinary speech lands around the middle. */
  const read = () => {
    node.getFloatTimeDomainData(samples);
    let sum = 0;
    for (const s of samples) sum += s * s;
    return Math.min(1, Math.sqrt(sum / samples.length) * 5);
  };
  return { node, read };
}
