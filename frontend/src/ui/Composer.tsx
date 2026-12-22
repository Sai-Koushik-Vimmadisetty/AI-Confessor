import { type KeyboardEvent, useState } from 'react';
import type { ConfessorClient } from '../client';
import type { State } from '../state';

export function Composer({ client, state }: { client: ConfessorClient; state: State }) {
  const [text, setText] = useState('');
  const open = state.link === 'open';
  const replying = state.phase === 'speaking' || state.phase === 'thinking';

  const send = () => {
    const message = text.trim();
    if (!message || !open) return;
    client.sendText(message);
    setText('');
  };

  return (
    <footer>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          send();
        }}
      >
        <textarea
          rows={1}
          value={text}
          maxLength={state.config?.max_text_chars}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              send();
            }
          }}
          placeholder="Type it"
          aria-label="Your message"
        />
        {text.trim() ? (
          <button type="submit" disabled={!open}>
            Send
          </button>
        ) : (
          replying && (
            <button type="button" onClick={() => client.interrupt()}>
              Stop reply
            </button>
          )
        )}
      </form>
      {state.config?.voice_input && <TalkButton client={client} state={state} />}
    </footer>
  );
}

function TalkButton({ client, state }: { client: ConfessorClient; state: State }) {
  const { mic, handsFree } = state;
  const disabled = state.link !== 'open';
  if (handsFree) {
    return (
      <button
        type="button"
        className="main"
        disabled={disabled}
        aria-pressed={mic !== 'off'}
        onClick={() => (mic === 'off' ? client.startListening() : client.stopListening())}
      >
        {mic === 'off' ? 'Start talking' : 'Stop listening'}
      </button>
    );
  }

  const isPress = (e: KeyboardEvent) => e.key === ' ' || e.key === 'Enter';
  return (
    <button
      type="button"
      className="main hold"
      disabled={disabled}
      aria-pressed={mic !== 'off'}
      onPointerDown={(e) => {
        e.currentTarget.setPointerCapture(e.pointerId);
        void client.startListening();
      }}
      onPointerUp={() => client.stopListening()}
      onPointerCancel={() => client.stopListening()}
      onKeyDown={(e) => {
        if (!isPress(e)) return;
        e.preventDefault();
        if (!e.repeat) void client.startListening();
      }}
      onKeyUp={(e) => isPress(e) && client.stopListening()}
      onBlur={() => client.stopListening()}
      onContextMenu={(e) => e.preventDefault()}
    >
      {mic === 'off' ? 'Hold to talk' : 'Let go to send'}
    </button>
  );
}
