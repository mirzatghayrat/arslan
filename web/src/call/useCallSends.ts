import { useEffect } from 'react';
import { rememberSend } from '../lib/lastSend';
import type { SendOpts } from '../lib/quote';
import { callSends, useCall } from './store';

/**
 * What he says in a call goes out as his message, as it was heard, and says that it was spoken (server: `came_in`).
 * The window's connection belongs to the open conversation, so when he opens another the call ends: his next sentence
 * would land there.
 */
export function useCallSends(open: string, send: (text: string, attached: undefined, opts: SendOpts) => void) {
  useEffect(() => {
    callSends(({ n, text }) => {
      const cameIn = { came_in: 'spoken', sentence: n } as const;
      rememberSend(open, text, undefined, cameIn);
      send(text, undefined, { cameIn });
    });
    const { call, hangUp } = useCall.getState();
    if (call && call.conversationId !== open) hangUp('moved');
  }, [open, send]);
}
