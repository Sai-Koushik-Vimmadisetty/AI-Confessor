/** Everything on screen, and how each event changes it. Pure, so it can be tested alone. */

import type { ServerConfig, ServerMessage, SupportLines, Timings } from './protocol';

export type Link =
  | 'connecting'
  | 'open'
  | 'lost' // retrying by itself
  | 'locked' // needs the access code
  | 'busy'
  | 'idle'
  | 'replaced'
  | 'refused';

export type Phase = 'quiet' | 'hearing' | 'thinking' | 'speaking';
export type Mic = 'off' | 'starting' | 'on';

export interface Line {
  id: number;
  who: 'you' | 'them';
  text: string;
  turn?: number;
  cut?: boolean; // they were interrupted
}

export interface State {
  link: Link;
  wrongCode: boolean;
  config: ServerConfig | null;
  lines: Line[];
  live: string; // your words as you say them
  phase: Phase;
  mic: Mic;
  support: SupportLines | null;
  problem: { message: string; retryable: boolean } | null;
  timings: Timings | null;
  readAloud: boolean;
  handsFree: boolean;
}

export type Event =
  | ServerMessage
  | { type: 'link'; link: Link; wrongCode?: boolean }
  | { type: 'config'; config: ServerConfig }
  | { type: 'you.typed'; text: string }
  | { type: 'heard'; turn: number; text: string } // a sentence started playing
  | { type: 'silent' } // the reply finished playing
  | { type: 'mic'; mic: Mic }
  | { type: 'mic.problem'; message: string }
  | { type: 'retrying' }
  | { type: 'prefer'; readAloud?: boolean; handsFree?: boolean };

export const initialState: State = {
  link: 'connecting',
  wrongCode: false,
  config: null,
  lines: [],
  live: '',
  phase: 'quiet',
  mic: 'off',
  support: null,
  problem: null,
  timings: null,
  readAloud: true,
  handsFree: true,
};

let nextId = 1;
const line = (who: Line['who'], text: string, turn?: number): Line => ({
  id: nextId++,
  who,
  text,
  turn,
});

function addToReply(lines: Line[], turn: number, text: string): Line[] {
  const last = lines.at(-1);
  if (last?.who === 'them' && last.turn === turn) {
    return [...lines.slice(0, -1), { ...last, text: last.text + text }];
  }
  return [...lines, line('them', text.trimStart(), turn)];
}

/** Set a reply to exactly this text, or remove it when nothing got through. */
function setReply(lines: Line[], turn: number, text: string, cut: boolean): Line[] {
  const at = lines.findIndex((l) => l.who === 'them' && l.turn === turn);
  const old = lines[at];
  if (!old) return text ? [...lines, { ...line('them', text, turn), cut }] : lines;
  const next = [...lines];
  if (text) next[at] = { ...old, text, cut };
  else next.splice(at, 1);
  return next;
}

export function reduce(state: State, event: Event): State {
  switch (event.type) {
    case 'link': {
      const gone = event.link !== 'open' && event.link !== 'connecting';
      return {
        ...state,
        link: event.link,
        wrongCode: event.wrongCode ?? false,
        ...(gone ? { phase: 'quiet' as const, live: '' } : {}),
      };
    }
    case 'config':
      return { ...state, config: event.config };
    case 'ready':
      return {
        ...state,
        link: 'open',
        wrongCode: false,
        phase: 'quiet',
        live: '',
        lines: event.history.map((m) => line(m.role === 'user' ? 'you' : 'them', m.text)),
        support: event.resumed ? state.support : null,
        problem: event.can_retry
          ? { message: 'The connection dropped before I could answer.', retryable: true }
          : null,
      };

    case 'you.typed':
      return {
        ...state,
        lines: [...state.lines, line('you', event.text)],
        problem: null,
        phase: 'thinking',
      };
    case 'speech.start':
      return { ...state, phase: 'hearing', live: '', problem: null };
    case 'transcript':
      if (!event.final) return { ...state, live: event.text };
      return event.text
        ? {
            ...state,
            live: '',
            lines: [...state.lines, line('you', event.text)],
            phase: 'thinking',
          }
        : { ...state, live: '', phase: 'quiet' };

    case 'turn.start':
      return { ...state, phase: 'thinking', problem: null };
    case 'token':
    case 'heard':
      return {
        ...state,
        phase: 'speaking',
        lines: addToReply(state.lines, event.turn, event.text),
      };
    case 'turn.done':
      return { ...state, timings: event.timings_ms };
    case 'silent':
      return state.phase === 'speaking' || state.phase === 'thinking'
        ? { ...state, phase: 'quiet' }
        : state;
    case 'turn.interrupted':
      return {
        ...state,
        phase: state.phase === 'hearing' ? 'hearing' : 'quiet',
        lines: setReply(state.lines, event.turn, event.text, true),
      };
    case 'turn.failed':
      return {
        ...state,
        phase: 'quiet',
        lines: setReply(state.lines, event.turn, '', false),
        problem: { message: event.message, retryable: event.retryable },
      };
    case 'retrying':
      return { ...state, problem: null, phase: 'thinking' };

    case 'support':
      return { ...state, support: { emergency: event.emergency, lines: event.lines } };
    case 'erased':
      return {
        ...state,
        lines: [],
        live: '',
        support: null,
        problem: null,
        timings: null,
        phase: 'quiet',
      };
    case 'error':
      return {
        ...state,
        problem: { message: event.message, retryable: false },
        phase: state.phase === 'thinking' ? 'quiet' : state.phase,
      };

    case 'mic':
      return {
        ...state,
        mic: event.mic,
        ...(event.mic === 'off' && state.phase === 'hearing' ? { phase: 'thinking' as const } : {}),
      };
    case 'mic.off':
      return { ...state, mic: 'off', phase: 'quiet', live: '' };
    case 'mic.problem':
      return { ...state, mic: 'off', problem: { message: event.message, retryable: false } };
    case 'prefer':
      return {
        ...state,
        readAloud: event.readAloud ?? state.readAloud,
        handsFree: event.handsFree ?? state.handsFree,
      };
    case 'speak':
    case 'pong':
      return state;
  }
}
