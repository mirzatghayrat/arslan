/**
 * The six sections of Settings, in the order of the page, and (via `FIELD_HOMES`) the contract that no existing control
 * is lost when sections move. "About" is the page's last line (AboutSection), not a section.
 */

export type SettingsSectionId = 'general' | 'models' | 'abilities' | 'background' | 'memory' | 'connections';

export interface SettingsSectionMeta { id: SettingsSectionId; labelKey: string }

export const SETTINGS_SECTIONS: SettingsSectionMeta[] = [
  { id: 'general', labelKey: 'settings.navGeneral' },
  { id: 'models', labelKey: 'settings.navModels' },
  { id: 'abilities', labelKey: 'settings.navAbilities' },
  { id: 'background', labelKey: 'settings.navBackground' },
  { id: 'memory', labelKey: 'settings.navMemoryPrivacy' },
  { id: 'connections', labelKey: 'settings.navConnections' },
];

/**
 * S6: a part of a section a deep link opens at (`openSection('settings', 'remembered')`): its section, and the element
 * brought to the top and briefly highlighted there. Not a tab.
 */
export const SECTION_ANCHORS: Record<string, { section: SettingsSectionId; elementId: string }> = {
  remembered: { section: 'abilities', elementId: 'settings-remembered-answers' },
  // SBX settings: the certificate card's "Turn it on in Settings" lands on the switch.
  sandbox_certificates: { section: 'abilities', elementId: 'settings-sandbox-certificates' },
};

export function resolveSection(id: string | undefined): SettingsSectionId | undefined {
  if (!id) return undefined;
  if (SETTINGS_SECTIONS.some((s) => s.id === id)) return id as SettingsSectionId;
  return SECTION_ANCHORS[id]?.section;
}

/**
 * Every control that exists, and the section it lives in — the "not one field is
 * lost" table as data, so a test checks it instead of a person re-reading screens.
 * 0.1.55 §11 rehomed every key that existed before; none was dropped.
 */
export const FIELD_HOMES: Record<string, SettingsSectionId> = {
  'provider.list': 'models',
  'provider.api_key': 'models',
  'provider.base_url': 'models',
  'provider.model': 'models',
  'provider.primary': 'models',
  'provider.add': 'models',
  'provider.delete': 'models',
  'provider.connection_test': 'models',
  'provider.capabilities': 'models',
  'slot.vision': 'models',
  'slot.router': 'models',
  'search.tools': 'connections',
  'appearance.display_name': 'general',
  'appearance.language': 'general',
  'appearance.theme': 'general',
  'appearance.ocr_languages': 'general',
  'memory.in_conversations': 'memory',
  'memory.learned_practices': 'memory',
  'memory.retention_days': 'memory',
  'memory.run_debug_retention_days': 'memory',
  'proactive.enabled': 'background',
  'proactive.sources': 'background',
  'proactive.quiet_hours': 'general',
  'proactive.watches': 'background',
  'proactive.muted': 'background',
  'proactive.diagnosis_cap': 'background',
  'desktop.keep_awake': 'general',
  'desktop.notifications': 'general',
  'desktop.island': 'general',
  'phone.enabled': 'connections',
  'phone.pairing': 'connections',
  'phone.requests': 'connections',
  'phone.devices': 'connections',
  'access.api_token': 'connections',
  'access.mcp_server_enabled': 'connections',
  'advanced.orchestrator_shell': 'abilities',
  'abilities.default_permission_mode': 'abilities',
  'advanced.background_job_budget': 'background',
  // S6: the old terminal-rules list (`advanced.terminal_rules`) and the outside-the-sandbox list fold into this one.
  'abilities.remembered_answers': 'abilities',
  'general.voice_mode': 'general',
  'general.voice_input_locale': 'general',
  'general.voice_silence': 'general',
  'general.call_language': 'general',
  'general.call_voice': 'general',
  'abilities.default_read': 'abilities',
  'abilities.workspace_dir': 'abilities',
  'abilities.sandbox': 'abilities',
  'abilities.sandbox_certificates': 'abilities',
  'abilities.trusted_devices': 'abilities',
  'abilities.lan_discovery': 'abilities',
  'abilities.ssh': 'abilities',
  'abilities.hands': 'abilities',
  'memory.index_health': 'memory',
  'memory.backup': 'memory',
  'memory.deletion_export': 'memory',
  'connections.github_token': 'connections',
};
