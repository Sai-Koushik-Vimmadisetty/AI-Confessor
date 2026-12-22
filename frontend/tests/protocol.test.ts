import { expect, it } from 'vitest';
import { decodeAudioFrame } from '../src/protocol';

it('reads an audio frame the way the server writes it', () => {
  const header = { turn: 3, seq: 1, text: 'Déjà vu.', format: 'pcm_s16le', sample_rate: 22050 };
  const head = new TextEncoder().encode(JSON.stringify(header));
  const frame = new Uint8Array(4 + head.length + 4);
  new DataView(frame.buffer).setUint32(0, head.length, true);
  frame.set(head, 4);
  frame.set([1, 0, 255, 255], 4 + head.length);
  const decoded = decodeAudioFrame(frame.buffer);
  expect(decoded.header).toEqual(header);
  expect([...new Int16Array(decoded.audio)]).toEqual([1, -1]);
});
