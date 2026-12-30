/** Dev-only preview of a call, against a stand-in for the shell: no microphone, no server. `#call-gallery&chat&dark`. */
import { useState } from 'react';
import i18n from '../../i18n';
import CallEnded from '../../call/CallEnded';
import { CallStrip, CallWindow } from '../../call/CallWindow';
import { useCall } from '../../call/store';
import AskSlot from '../../components/AskSlot';
import { CardHostsProvider, CardsEnd } from '../../components/cards/placement';
import PushToTalk from '../../components/PushToTalk';
import { fakeShell } from '../fakeShell';
import { useArslanStore } from '../../stores/arslanStore';

let sound = { peak: 0, out: 0 };
const shell = fakeShell(async (command) => { if (command === 'voice_conversation_stop') line({ t: 'ended' }); });
const line = (o: object) => shell.emit('voice://conv', JSON.stringify({ call: useCall.getState().call?.id, ...o }));
setInterval(() => line({ t: 'level', peak: sound.peak * Math.random(), out: sound.out * Math.random() }), 100);

const frame = (f: object) => useArslanStore.getState().handleFrame(f as never);
let n = 0;
const say = (text: string, screen?: 'code' | 'held') => {
  n += 1;
  sound = { peak: 0, out: 0.35 };
  line({ t: 'words', n, s: 1, text, screen });
  line({ t: 'speaking', n, s: 1 });
};
const STATES: Record<string, () => void> = {
  connect: () => {},
  listen: () => { sound = { peak: 0.02, out: 0 }; line({ t: 'ready' }); },
  hear: () => { sound = { peak: 0.35, out: 0 }; line({ t: 'partial', text: 'Why did last night’s build fail' }); },
  work: () => {
    sound = { peak: 0, out: 0 };
    line({ t: 'final', text: 'Why did last night’s build fail?' });
    frame({ type: 'stream_start', run_id: 1 });
    frame({ type: 'tool_call', tool: 'read_file', args_summary: 'build.log' });
  },
  say: () => say('One test failed, a timeout. Shall I run it again?'),
  quiet: () => { sound = { peak: 0.02, out: 0 }; line({ t: 'quiet' }); },
  card: () => frame({ type: 'propose_run_command', call_id: 'k', pretty: 'npm test -- db', why: 'Run the failed test once more', options: ['once'] }),
  answered: () => useArslanStore.getState().clearPendingCommand('k'),
  unspoken: () => {
    frame({ type: 'stream_start', run_id: 2 });
    frame({ type: 'stream_chunk', content: 'The new one:\n\n```\nwren-lamp-38-tide\n```\n' });
    say('That part is on the screen.', 'code');
  },
  mute: () => line({ t: 'state', muted: true }),
  unmute: () => line({ t: 'state', muted: false }),
  unclear: () => { for (let i = 0; i < 3; i++) line({ t: 'error', code: 'recognition-failed', msg: '' }); },
  deaf: () => line({ t: 'state', hearing: false }),
  google: () => line({ t: 'notice', code: 'google_failed' }),
  limit: () => line({ t: 'notice', code: 'google_limit' }),
  server: () => line({ t: 'notice', code: 'server_failed' }),
  window: () => line({ t: 'hangup', why: 'window' }),
  denied: () => line({ t: 'error', code: 'mic-denied', msg: '' }),
};
const call = () => void useCall.getState().start({ conversationId: 'c', locale: 'zh-CN', silenceMs: 900 });
Object.assign(window, { callState: (name: string) => (name === 'start' ? call() : STATES[name]?.()) });

export default function CallGallery() {
  const place = useCall((s) => s.place);
  const on = useCall((s) => !!s.call);
  const [, again] = useState(0);
  return (
    <CardHostsProvider>
      <div className="flex min-h-screen flex-col bg-background p-10 text-foreground">
        <div className="flex flex-wrap gap-2 text-xs">
          {['zh', 'en', 'de', 'fr', 'es', 'ja'].map((l) => <button key={l} onClick={() => void i18n.changeLanguage(l).then(() => again((x) => x + 1))}>{l}</button>)}
          {Object.keys(STATES).map((name) => <button key={name} className="underline" onClick={STATES[name]}>{name}</button>)}
        </div>
        <AskSlot send={() => {}} /><CardsEnd conversationId="c" />
        <div className="mx-auto mt-auto w-full max-w-3xl">
          <CallEnded conversationId="c" locale="zh-CN" onAgain={call} />
          {on && place === 'chat' ? <CallStrip /> : (
            <div className="composer-box"><div className="composer-row"><PushToTalk locale="zh-CN" onPartial={() => {}} onFinal={() => {}} onError={() => {}} onCall={call} /></div></div>)}
        </div>
      </div>
      <CallWindow />
    </CardHostsProvider>
  );
}
