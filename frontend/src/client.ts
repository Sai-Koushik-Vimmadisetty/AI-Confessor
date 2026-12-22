/** Runs the conversation: the socket, the microphone, the player and the state. */

import { type Microphone, openMicrophone } from './audio/mic';
import { Player } from './audio/player';
import {
  CLOSE,
  type ClientMessage,
  decodeAudioFrame,
  type ServerConfig,
  type ServerMessage,
} from './protocol';
import { type Event, initialState, reduce, type State } from './state';

const SESSION_KEY = 'confessor.session';
const PREFS_KEY = 'confessor.prefs';

/** Storage can be missing or blocked. The app works without it. */
const store = {
  get(area: 'sessionStorage' | 'localStorage', key: string): string | null {
    try {
      return window[area].getItem(key);
    } catch {
      return null;
    }
  },
  set(area: 'sessionStorage' | 'localStorage', key: string, value: string) {
    try {
      window[area].setItem(key, value);
    } catch {
      /* private browsing */
    }
  },
};

export class ConfessorClient {
  private state: State;
  private listeners = new Set<() => void>();
  private socket: WebSocket | null = null;
  private retries = 0;
  private retryTimer: ReturnType<typeof setTimeout> | undefined;
  private accessCode: string | undefined;

  private context: AudioContext | null = null;
  private player: Player | null = null;
  private microphone: Microphone | null = null;
  private micWanted = false;
  private wakeLock: WakeLockSentinel | null = null;

  /** The reply being delivered, and whether the server has sent all of it. */
  private turn: { number: number; lastSeq: number; complete: boolean } | null = null;

  constructor() {
    this.state = { ...initialState, ...this.loadPrefs() };
  }

  // --- for React ---------------------------------------------------------------

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getState = () => this.state;

  /** Loudness of each side right now, for the lattice. */
  levels = () => ({ you: this.microphone?.level() ?? 0, them: this.player?.level() ?? 0 });

  private dispatch(event: Event) {
    this.state = reduce(this.state, event);
    for (const listener of this.listeners) listener();
  }

  // --- connection ----------------------------------------------------------------

  async start() {
    try {
      const response = await fetch('/api/config');
      if (!response.ok) throw new Error(String(response.status));
      const config = (await response.json()) as ServerConfig;
      this.dispatch({ type: 'config', config });
      if (config.needs_access_code && !this.accessCode) {
        this.dispatch({ type: 'link', link: 'locked' });
        return;
      }
      this.connect();
    } catch {
      this.dispatch({ type: 'link', link: 'lost' });
      this.retryLater(() => void this.start());
    }
  }

  unlock(code: string) {
    this.accessCode = code;
    this.connect();
  }

  connect = () => {
    clearTimeout(this.retryTimer);
    this.dispatch({ type: 'link', link: 'connecting' });
    const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
    const socket = new WebSocket(`${scheme}://${location.host}/ws/chat`);
    socket.binaryType = 'arraybuffer';
    this.socket = socket;

    let heartbeat: ReturnType<typeof setInterval>;
    socket.onopen = () => {
      this.send({
        type: 'hello',
        resume: store.get('sessionStorage', SESSION_KEY) ?? undefined,
        access_code: this.accessCode,
        voice_replies: this.state.readAloud,
      });
      heartbeat = setInterval(() => this.send({ type: 'ping' }), 25_000);
    };
    socket.onmessage = ({ data }) => {
      if (socket !== this.socket) return;
      if (typeof data === 'string') this.receive(JSON.parse(data) as ServerMessage);
      else this.receiveAudio(data as ArrayBuffer);
    };
    socket.onclose = ({ code }) => {
      clearInterval(heartbeat);
      if (socket === this.socket) this.disconnected(code);
    };
  };

  close() {
    clearTimeout(this.retryTimer);
    const socket = this.socket;
    this.socket = null;
    socket?.close();
    this.closeMicrophone();
    this.player?.stop();
  }

  private disconnected(code: number) {
    this.player?.stop();
    this.turn = null;
    const final = {
      [CLOSE.unauthorized]: 'locked',
      [CLOSE.badOrigin]: 'refused',
      [CLOSE.busy]: 'busy',
      [CLOSE.idle]: 'idle',
      [CLOSE.replaced]: 'replaced',
    } as const;
    const link = final[code as keyof typeof final];
    if (link) {
      this.stopListening();
      this.dispatch({ type: 'link', link, wrongCode: link === 'locked' });
      return;
    }
    this.dispatch({ type: 'link', link: 'lost' });
    this.retryLater(this.connect);
  }

  private retryLater(action: () => void) {
    const wait = Math.min(15_000, 500 * 2 ** this.retries++) * (0.7 + Math.random() * 0.6);
    this.retryTimer = setTimeout(action, wait);
  }

  private send(message: ClientMessage) {
    if (this.socket?.readyState === WebSocket.OPEN) this.socket.send(JSON.stringify(message));
  }

  // --- from the server -------------------------------------------------------------

  private receive(message: ServerMessage) {
    this.dispatch(message);
    switch (message.type) {
      case 'ready':
        this.retries = 0;
        store.set('sessionStorage', SESSION_KEY, message.session);
        if (this.microphone && this.micWanted) this.send({ type: 'voice.start', mode: this.mode });
        break;
      case 'turn.start':
        this.turn = { number: message.turn, lastSeq: -1, complete: false };
        break;
      case 'speak':
        if (this.turn) this.turn.lastSeq = message.seq;
        this.play((player) => player.addSpoken(message, message.say), message);
        break;
      case 'turn.done':
        if (this.turn) this.turn.complete = true;
        if (!this.player?.playing) this.replyDelivered();
        break;
      case 'turn.interrupted':
      case 'turn.failed':
      case 'erased':
        this.player?.stop();
        this.turn = null;
        break;
      case 'mic.off':
        this.closeMicrophone();
        break;
    }
  }

  private receiveAudio(frame: ArrayBuffer) {
    const { header, audio } = decodeAudioFrame(frame);
    if (this.turn) this.turn.lastSeq = header.seq;
    this.play((player) => player.addAudio(header, audio), header);
  }

  private play(
    add: (player: Player) => void,
    sentence: { turn: number; seq: number; text: string },
  ) {
    const player = this.state.readAloud ? this.audio()?.player : undefined;
    if (player && this.context?.state === 'running') add(player);
    else this.delivered(sentence); // Can't be played, so just show it.
  }

  private delivered(sentence: { turn: number; seq: number; text: string }) {
    this.dispatch({ type: 'heard', turn: sentence.turn, text: sentence.text });
    this.send({ type: 'playback', turn: sentence.turn, seq: sentence.seq });
  }

  private replyDelivered() {
    if (!this.turn?.complete) return;
    if (this.turn.lastSeq >= 0) {
      this.send({
        type: 'playback',
        turn: this.turn.number,
        seq: this.turn.lastSeq,
        done: true,
      });
    }
    this.turn = null;
    this.dispatch({ type: 'silent' });
  }

  // --- what you can do ---------------------------------------------------------------

  sendText(text: string) {
    this.unlockAudio();
    this.player?.stop();
    this.dispatch({ type: 'you.typed', text });
    this.send({ type: 'text', text });
  }

  interrupt() {
    this.player?.stop();
    this.send({ type: 'interrupt' });
  }

  retry() {
    this.unlockAudio();
    this.dispatch({ type: 'retrying' });
    this.send({ type: 'retry' });
  }

  erase() {
    this.player?.stop();
    this.send({ type: 'erase' });
  }

  async startListening() {
    if (this.micWanted) return;
    this.micWanted = true;
    this.dispatch({ type: 'mic', mic: 'starting' });
    const audio = this.unlockAudio();
    try {
      if (!audio || !navigator.mediaDevices) throw new DOMException('', 'NotSupportedError');
      const microphone = await openMicrophone(audio.context, (pcm) => {
        if (this.socket?.readyState === WebSocket.OPEN) this.socket.send(pcm);
      });
      if (!this.micWanted) {
        microphone.close(); // They let go before the browser was ready.
        return;
      }
      this.player?.stop();
      this.microphone = microphone;
      this.send({ type: 'voice.start', mode: this.mode });
      this.dispatch({ type: 'mic', mic: 'on' });
      if (this.state.handsFree) void this.keepScreenOn();
    } catch (error) {
      this.micWanted = false;
      this.dispatch({ type: 'mic.problem', message: micProblem(error) });
    }
  }

  stopListening() {
    if (!this.micWanted) return;
    this.closeMicrophone();
    this.send({ type: 'voice.stop' });
    this.dispatch({ type: 'mic', mic: 'off' });
  }

  setReadAloud(readAloud: boolean) {
    this.dispatch({ type: 'prefer', readAloud });
    this.send({ type: 'preferences', voice_replies: readAloud });
    this.savePrefs();
    if (readAloud) this.unlockAudio();
    else this.player?.finishSilently();
  }

  setHandsFree(handsFree: boolean) {
    this.stopListening();
    this.dispatch({ type: 'prefer', handsFree });
    this.savePrefs();
  }

  // --- audio -----------------------------------------------------------------------------

  private get mode() {
    return this.state.handsFree ? 'handsfree' : 'push';
  }

  private audio() {
    if (!this.context && 'AudioContext' in window) {
      this.context = new AudioContext();
      const player = new Player(this.context);
      player.onStart = (sentence) => this.delivered(sentence);
      player.onIdle = () => this.replyDelivered();
      this.player = player;
    }
    return this.context && this.player ? { context: this.context, player: this.player } : null;
  }

  /** Browsers only allow sound after a tap, so call this from one. */
  private unlockAudio() {
    const audio = this.audio();
    if (audio && audio.context.state !== 'running') void audio.context.resume();
    return audio;
  }

  private closeMicrophone() {
    this.micWanted = false;
    this.microphone?.close();
    this.microphone = null;
    void this.wakeLock?.release();
    this.wakeLock = null;
  }

  private async keepScreenOn() {
    try {
      this.wakeLock = (await navigator.wakeLock?.request('screen')) ?? null;
    } catch {
      /* low battery, or not supported */
    }
  }

  private loadPrefs(): Partial<State> {
    try {
      const saved = JSON.parse(store.get('localStorage', PREFS_KEY) ?? '{}');
      return {
        ...(typeof saved.readAloud === 'boolean' ? { readAloud: saved.readAloud } : {}),
        ...(typeof saved.handsFree === 'boolean' ? { handsFree: saved.handsFree } : {}),
      };
    } catch {
      return {};
    }
  }

  private savePrefs() {
    const { readAloud, handsFree } = this.state;
    store.set('localStorage', PREFS_KEY, JSON.stringify({ readAloud, handsFree }));
  }
}

function micProblem(error: unknown): string {
  switch (error instanceof DOMException ? error.name : '') {
    case 'NotAllowedError':
      return 'The microphone is blocked. Allow it for this site in your browser settings, or type.';
    case 'NotFoundError':
      return 'No microphone was found. Plug one in, or type.';
    case 'NotSupportedError':
      return 'This browser only allows the microphone on a secure (https) page. You can still type.';
    default:
      return 'The microphone could not be opened. Another app may be using it. You can still type.';
  }
}
