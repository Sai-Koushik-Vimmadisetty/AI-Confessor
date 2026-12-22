import { describe, expect, it } from 'vitest';
import { type Event, initialState, reduce, type State } from '../src/state';

const run = (...events: Event[]): State => events.reduce(reduce, { ...initialState, link: 'open' });
const said = (s: State) => s.lines.map((l) => `${l.who}: ${l.text}`);

describe('a spoken turn', () => {
  const start: Event[] = [
    { type: 'mic', mic: 'on' },
    { type: 'speech.start' },
    { type: 'transcript', text: 'I lied', final: false },
    { type: 'transcript', text: 'I lied to him.', final: true },
    { type: 'turn.start', turn: 1, spoken: true },
  ];

  it('shows live words, then one finished line', () => {
    expect(run(...start.slice(0, 3)).live).toBe('I lied');
    const s = run(...start);
    expect(s.live).toBe('');
    expect(said(s)).toEqual(['you: I lied to him.']);
    expect(s.phase).toBe('thinking');
  });

  it('reveals the reply as it is heard', () => {
    const s = run(
      ...start,
      { type: 'heard', turn: 1, text: 'Okay.' },
      { type: 'heard', turn: 1, text: ' Why?' },
    );
    expect(said(s)).toEqual(['you: I lied to him.', 'them: Okay. Why?']);
    expect(s.phase).toBe('speaking');
    expect(reduce(s, { type: 'silent' }).phase).toBe('quiet');
  });

  it('keeps only what was heard when interrupted, and stays with the speaker', () => {
    const s = run(
      ...start,
      { type: 'heard', turn: 1, text: 'Okay.' },
      { type: 'heard', turn: 1, text: ' Why?' },
      { type: 'speech.start' },
      { type: 'turn.interrupted', turn: 1, text: 'Okay.' },
    );
    expect(said(s)).toEqual(['you: I lied to him.', 'them: Okay.']);
    expect(s.lines[1]?.cut).toBe(true);
    expect(s.phase).toBe('hearing');
  });

  it('drops a reply that was cut off before a word was heard', () => {
    const s = run(...start, { type: 'turn.interrupted', turn: 1, text: '' });
    expect(said(s)).toEqual(['you: I lied to him.']);
  });

  it('goes quiet when all it heard was noise', () => {
    const s = run({ type: 'speech.start' }, { type: 'transcript', text: '', final: true });
    expect(s.phase).toBe('quiet');
    expect(s.lines).toEqual([]);
  });
});

describe('when something fails', () => {
  it('offers to retry and clears the offer once retrying', () => {
    const failed = run(
      { type: 'you.typed', text: 'hi' },
      { type: 'turn.start', turn: 1, spoken: false },
      { type: 'token', turn: 1, text: 'Half' },
      { type: 'turn.failed', turn: 1, code: 'llm_busy', message: 'Try again.', retryable: true },
    );
    expect(said(failed)).toEqual(['you: hi']);
    expect(failed.problem).toEqual({ message: 'Try again.', retryable: true });
    expect(reduce(failed, { type: 'retrying' }).problem).toBeNull();
  });

  it('restores the conversation after a dropped connection', () => {
    const before = run(
      { type: 'support', emergency: '911', lines: [] },
      { type: 'link', link: 'lost' },
    );
    const after = reduce(before, {
      type: 'ready',
      protocol: 2,
      session: 's',
      resumed: true,
      history: [{ role: 'user', text: 'hi' }],
      can_retry: true,
    });
    expect(after.link).toBe('open');
    expect(said(after)).toEqual(['you: hi']);
    expect(after.problem?.retryable).toBe(true);
    expect(after.support).not.toBeNull();
  });
});

it('erasing leaves nothing behind', () => {
  const s = run(
    { type: 'you.typed', text: 'secret' },
    { type: 'support', emergency: '911', lines: [] },
    { type: 'erased' },
  );
  expect(s).toMatchObject({ lines: [], live: '', support: null, problem: null, phase: 'quiet' });
});
