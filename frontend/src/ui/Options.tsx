import type { ConfessorClient } from '../client';
import type { State } from '../state';

const STAGES = [
  ['transcript', 'Your words understood'],
  ['first_token', 'First word written'],
  ['first_audio', 'First sound'],
] as const;

export function Options({ client, state }: { client: ConfessorClient; state: State }) {
  const { config, timings } = state;
  return (
    <>
      <button type="button" className="quiet" popoverTarget="options">
        Options
      </button>
      <div id="options" popover="auto" className="options">
        <Switch
          label="Read replies aloud"
          on={state.readAloud}
          set={(on) => client.setReadAloud(on)}
        />
        {config?.voice_input && (
          <Switch
            label="Hands-free"
            hint="It answers when you pause. Turn this off to hold a button while you talk."
            on={state.handsFree}
            set={(on) => client.setHandsFree(on)}
          />
        )}
        {timings && (
          <table>
            <caption>Last reply, from when you finished</caption>
            <tbody>
              {STAGES.map(([key, label]) => {
                const ms = timings[key];
                return ms === undefined ? null : (
                  <tr key={key}>
                    <th scope="row">{label}</th>
                    <td>{(ms / 1000).toFixed(2)} s</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
        {config && <p>{config.demo ? 'Demo mode, no AI model' : `Model: ${config.model}`}</p>}
      </div>
    </>
  );
}

function Switch(props: { label: string; hint?: string; on: boolean; set: (on: boolean) => void }) {
  return (
    <label className="switch">
      <span>
        {props.label}
        {props.hint && <small>{props.hint}</small>}
      </span>
      <input
        type="checkbox"
        role="switch"
        aria-checked={props.on}
        checked={props.on}
        onChange={(e) => props.set(e.target.checked)}
      />
    </label>
  );
}
