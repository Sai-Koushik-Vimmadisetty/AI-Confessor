/** The /ws/chat wire format. The server's side of it is backend/app/protocol.py. */

export const PROTOCOL_VERSION = 2;
export const MIC_SAMPLE_RATE = 16_000;

export type ClientMessage =
  | { type: 'hello'; resume?: string; access_code?: string; voice_replies: boolean }
  | { type: 'text'; text: string }
  | { type: 'voice.start'; mode: 'handsfree' | 'push' }
  | { type: 'voice.stop' }
  | { type: 'interrupt' }
  | { type: 'retry' }
  | { type: 'playback'; turn: number; seq: number; done?: boolean }
  | { type: 'preferences'; voice_replies: boolean }
  | { type: 'erase' }
  | { type: 'ping' };

export interface SupportLines {
  emergency: string;
  lines: { name: string; how: string; href: string }[];
}

export type Timings = Partial<
  Record<'transcript' | 'first_token' | 'first_sentence' | 'first_audio', number>
>;

export type ServerMessage =
  | {
      type: 'ready';
      protocol: number;
      session: string;
      resumed: boolean;
      history: { role: 'user' | 'assistant'; text: string }[];
      can_retry: boolean;
    }
  | { type: 'speech.start' }
  | { type: 'mic.off' }
  | { type: 'transcript'; text: string; final: boolean }
  | { type: 'turn.start'; turn: number; spoken: boolean }
  | { type: 'token'; turn: number; text: string }
  | { type: 'speak'; turn: number; seq: number; text: string; say: string }
  | { type: 'turn.done'; turn: number; text: string; timings_ms: Timings }
  | { type: 'turn.interrupted'; turn: number; text: string }
  | { type: 'turn.failed'; turn: number; code: string; message: string; retryable: boolean }
  | ({ type: 'support' } & SupportLines)
  | { type: 'erased' }
  | { type: 'pong' }
  | { type: 'error'; code: string; message: string };

export interface AudioHeader {
  turn: number;
  seq: number;
  text: string;
  format: 'pcm_s16le' | 'mp3';
  sample_rate: number;
}

export interface ServerConfig {
  protocol: number;
  demo: boolean;
  model: string;
  needs_access_code: boolean;
  voice_input: boolean;
  max_text_chars: number;
  privacy: {
    replies: string;
    backup: string | null;
    own_model_server: boolean;
    voice: 'server' | 'microsoft' | 'device';
    keep_minutes: number;
  };
  support: SupportLines;
}

/** Close codes that mean "don't just reconnect". */
export const CLOSE = {
  unauthorized: 4401,
  badOrigin: 4403,
  idle: 4408,
  replaced: 4409,
  busy: 4429,
} as const;

export function decodeAudioFrame(frame: ArrayBuffer): { header: AudioHeader; audio: ArrayBuffer } {
  const size = new DataView(frame).getUint32(0, true);
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(frame, 4, size)));
  return { header, audio: frame.slice(4 + size) };
}
