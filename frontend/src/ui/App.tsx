import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import type { ConfessorClient } from '../client';
import type { State } from '../state';
import { Composer } from './Composer';
import { Lattice } from './Lattice';
import { Options } from './Options';
import { Gate, LinkNotice, Support, Welcome } from './Panels';

export function App({ client }: { client: ConfessorClient }) {
  const state = useSyncExternalStore(client.subscribe, client.getState);
  const started = state.lines.length > 0 || state.live !== '';

  return (
    <div className="booth" data-started={started}>
      <div className="wall">
        <Lattice client={client} />
        <p className="status" role="status">
          {statusText(state)}
        </p>
      </div>

      <div className="side">
        <header>
          <h1>AI Confessor</h1>
          <EraseButton client={client} shown={started} />
          <Options client={client} state={state} />
        </header>

        {state.link === 'locked' ? (
          <Gate client={client} wrong={state.wrongCode} />
        ) : (
          <>
            <Conversation client={client} state={state} started={started} />
            {state.support && <Support {...state.support} />}
            <Composer client={client} state={state} />
          </>
        )}
      </div>
    </div>
  );
}

function statusText({ link, phase, mic, handsFree }: State): string {
  if (link === 'connecting') return 'Connecting';
  if (link === 'lost') return 'Connection lost. Trying again';
  if (link !== 'open') return '';
  if (phase === 'speaking') return mic === 'on' ? 'Speaking. Talk over it to cut in' : 'Speaking';
  if (phase === 'thinking') return 'Thinking';
  if (mic === 'on') return phase === 'hearing' || !handsFree ? 'Hearing you' : 'Listening';
  return '';
}

function Conversation({
  client,
  state,
  started,
}: {
  client: ConfessorClient;
  state: State;
  started: boolean;
}) {
  const box = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  const { lines, live, problem } = state;

  // Follow the conversation, unless they have scrolled up to reread something.
  useEffect(() => {
    if (pinned.current) box.current?.scrollTo({ top: box.current.scrollHeight });
  }, [lines, live, problem, state.support]);

  return (
    <main
      ref={box}
      className="talk"
      onScroll={({ currentTarget: b }) => {
        pinned.current = b.scrollHeight - b.scrollTop - b.clientHeight < 60;
      }}
    >
      {!started && <Welcome config={state.config} />}
      <div role="log" aria-label="Conversation">
        {lines.map((line) => (
          <p key={line.id} className={line.who} data-cut={line.cut || undefined}>
            <span className="unseen">{line.who === 'you' ? 'You: ' : 'AI Confessor: '}</span>
            {line.text}
          </p>
        ))}
      </div>
      {live && (
        <p className="you live" aria-hidden="true">
          {live}
        </p>
      )}
      {problem && (
        <div className="problem" role="alert">
          <p>{problem.message}</p>
          {problem.retryable && state.link === 'open' && (
            <button type="button" onClick={() => client.retry()}>
              Try again
            </button>
          )}
        </div>
      )}
      <LinkNotice client={client} link={state.link} />
    </main>
  );
}

function EraseButton({ client, shown }: { client: ConfessorClient; shown: boolean }) {
  const [sure, setSure] = useState(false);
  useEffect(() => {
    if (!sure) return;
    const timer = setTimeout(() => setSure(false), 4000);
    return () => clearTimeout(timer);
  }, [sure]);

  if (!shown) return null;
  return (
    <button
      type="button"
      className="quiet"
      onClick={() => {
        if (sure) client.erase();
        setSure(!sure);
      }}
    >
      {sure ? 'Tap again to erase' : 'Erase'}
    </button>
  );
}
