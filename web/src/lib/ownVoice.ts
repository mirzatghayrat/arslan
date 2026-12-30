/** The speech server of his own as Settings shows it. Only the Mac's window can look for it; a browser and the phone know no
 *  more than the name he said yes to. */
import { useEffect } from 'react';
import { create } from 'zustand';

import { speechServer, type SpeechServer } from './shell';

interface OwnVoice {
  server: SpeechServer | null;
  ask: (act: 'look' | 'use' | 'off') => Promise<void>;
}

let asked = 0;
export const useOwnVoice = create<OwnVoice>((set) => ({
  server: null,
  ask: async (act) => {
    const mine = ++asked;                                          // a look that began before his press doesn't undo what he sees
    const server = await speechServer(act).catch(() => speechServer('look')).catch(() => null);
    if (mine === asked) set({ server });
  },
}));

/** What is there now, and again whenever he comes back to the window: he may have started it meanwhile. */
export function useLookedFor(): SpeechServer | null {
  const { server, ask } = useOwnVoice();
  useEffect(() => {
    const look = () => void ask('look');
    look();
    window.addEventListener('focus', look);
    return () => window.removeEventListener('focus', look);
  }, [ask]);
  return server;
}
