import { AppSettings } from './types';

// NOTE: The former hardcoded TOOLS/SKILLS catalogs (with invented capability
// names) were removed — equipped-capability chips now resolve keys against the
// REAL backend registry (see stores/registryStore.ts). Never re-introduce
// fabricated capability data here.

export const DEFAULT_SETTINGS: AppSettings = {
  searchProvider: 'tavily',
  searchBaseUrl: '',
  apiKeySearch: '••••••••••••••••••••••••',
  githubToken: '',
  workspaceDir: '',          // zero default, by user ruling: pick it explicitly
  heartbeatEnabled: false,   // default OFF
  heartbeatChecklist: '',
  lanDiscoveryEnabled: false,  // default OFF
  sshEnabled: false,           // default OFF — the highest-risk surface here
  defaultReadEnabled: true,    // default ON — reads of Desktop/Documents/Downloads
  voiceInputLocale: "",        // "" = follow the interface language
  voiceMode: 'push_to_talk',   // always-on listening is a choice, not a default
  voiceEndpointSilenceMs: 900, // measured default; see the V2 spec §3.1
  toolTimeoutS: 20,            // v0.1.66 (7): a tool that declares no limit of its own
  language: 'en',
  theme: 'dark',
  telemetry: false,
  orchestratorShellEnabled: true,
  defaultPermissionMode: 'ask',   // strict until the server says what the default is
  backgroundJobBudget: 'standard',
  taskUsdCap: 2,
  runDebugRetentionDays: 30,
  mcpServerEnabled: false
};
