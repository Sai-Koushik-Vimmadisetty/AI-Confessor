import { useState } from 'react';
import type { ConfessorClient } from '../client';
import type { ServerConfig, SupportLines } from '../protocol';
import type { Link } from '../state';

const COMPANY: Record<string, string> = { anthropic: 'Anthropic', openai: 'OpenAI' };

/** The first thing anyone reads. It says who gets to know, from the server's real settings. */
export function Welcome({ config }: { config: ServerConfig | null }) {
  return (
    <div className="welcome">
      <h2>Say the thing you haven’t said.</h2>
      {config && (
        <ul>
          <li>You’re talking to an AI, not a person or a priest.</li>
          <li>{whoReads(config)}</li>
          {config.voice_input && (
            <li>Your voice is turned into text on this server. No recording is kept.</li>
          )}
          {config.privacy.voice === 'microsoft' && (
            <li>Replies are sent to Microsoft to be read aloud.</li>
          )}
          <li>{howLong(config.privacy.keep_minutes)}</li>
        </ul>
      )}
    </div>
  );
}

function whoReads({ demo, privacy }: ServerConfig): string {
  if (demo) return 'This is a demo. Replies are scripted, and no AI model is connected.';
  if (privacy.replies === 'openai' && privacy.own_model_server) {
    return 'What you say goes to the model server this site’s owner chose, which writes the reply.';
  }
  const names = [privacy.replies, privacy.backup].map((n) => COMPANY[n ?? '']).filter(Boolean);
  return `What you say is sent as text to ${names.join(' or ') || 'an AI provider'}, which writes the reply.`;
}

function howLong(minutes: number): string {
  if (minutes < 1) return 'The conversation is wiped from this server as soon as you leave.';
  const time = minutes === 1 ? 'a minute' : `${minutes} minutes`;
  return `This server forgets the conversation ${time} after you leave, or when you press Erase.`;
}

/** Stays put for the rest of the conversation. It can be folded, not dismissed. */
export function Support({ emergency, lines }: SupportLines) {
  return (
    <aside className="support" aria-label="People you can talk to">
      <details open>
        <summary>Talk to a person now</summary>
        <ul>
          {lines.map((line) => (
            <li key={line.name}>
              <a href={line.href} target={line.href.startsWith('http') ? '_blank' : undefined}>
                <strong>{line.name}</strong>
                <span>{line.how}</span>
              </a>
            </li>
          ))}
        </ul>
        <p>
          If anyone is in danger right now, call{' '}
          {/^\d+$/.test(emergency) ? <a href={`tel:${emergency}`}>{emergency}</a> : emergency}.
        </p>
      </details>
    </aside>
  );
}

const NOTICES: Partial<Record<Link, { text: string; action?: string }>> = {
  idle: { text: 'The line closed because it was quiet for a while.', action: 'Reconnect' },
  replaced: { text: 'This conversation is open in another tab.', action: 'Continue here' },
  busy: { text: 'Every seat is taken right now.', action: 'Try again' },
  refused: { text: 'This site isn’t allowed to connect to the server.' },
};

export function LinkNotice({ client, link }: { client: ConfessorClient; link: Link }) {
  const notice = NOTICES[link];
  if (!notice) return null;
  return (
    <div className="problem" role="alert">
      <p>{notice.text}</p>
      {notice.action && (
        <button type="button" onClick={client.connect}>
          {notice.action}
        </button>
      )}
    </div>
  );
}

export function Gate({ client, wrong }: { client: ConfessorClient; wrong: boolean }) {
  const [code, setCode] = useState('');
  return (
    <form
      className="gate"
      onSubmit={(e) => {
        e.preventDefault();
        if (code.trim()) client.unlock(code.trim());
      }}
    >
      <h2>This one is by invitation.</h2>
      <label htmlFor="code">Access code</label>
      <input
        id="code"
        type="password"
        autoComplete="off"
        value={code}
        onChange={(e) => setCode(e.target.value)}
        aria-describedby={wrong ? 'code-wrong' : undefined}
        aria-invalid={wrong}
      />
      {wrong && <p id="code-wrong">That code didn’t work. Check it and try again.</p>}
      <button type="submit" className="main">
        Enter
      </button>
    </form>
  );
}
