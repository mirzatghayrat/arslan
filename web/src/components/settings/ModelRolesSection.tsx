/**
 * "Model roles" — which task uses which model.
 *
 * A section of its own rather than part of `automation`, deliberately. That section's
 * whole narrative is a spend warning (each control there carries honest copy about
 * what its cap does and does not bound), and these slots do not
 * spend on their own — they only change which model handles a call that was going to
 * happen anyway. Mixing them in dilutes the warning, and collecting the spending
 * controls in one place is the entire reason that section exists.
 *
 * The empty-slot sentence is computed by `slotFallback`, not written per slot here:
 * the two slots have different empty meanings, and duplicating that judgement
 * in the view is how one of them would quietly drift into a false line on screen.
 *
 * v0.1.64 ROUTE1: when migration 0086 cleared the old roles it set `model_roles_reset_notice` to "pending"; this
 * section says so once, and writes "seen" when the note is dismissed.
 */
import { useTranslation } from 'react-i18next';

import { api } from '../../api/client';
import { useSettingsStore } from '../../stores/settingsStore';

import RolePicker from '../models/RolePicker';
import { SettingRow } from './Row';
import type { ProviderConfig } from '../../api/client.types';
import {
  MODEL_SLOTS,
  modelKeyOf,
  slotFallback,
  type SlotConfig,
  type SlotFallback,
} from '../../lib/modelSlots';

export interface ModelRolesSectionProps {
  /** settingsKey -> provider config id, "" when the slot is unset. */
  values: Record<string, string>;
  onChange: (settingsKey: string, value: string) => void;
  providerConfigs: SlotConfig[];
  /** 0.1.58 §6: the main model (the default for new conversations) — any model of any config. */
  onMainChange?: (configId: number, model: string) => void;
}

export default function ModelRolesSection({
  values,
  onChange,
  providerConfigs,
  onMainChange,
}: ModelRolesSectionProps) {
  const { t } = useTranslation();

  const fallbackText = (f: SlotFallback): string => {
    switch (f.kind) {
      case 'follows-primary':
        return t('settings.slotFallbackFollowsPrimary').replace('{model}', f.modelLabel);
      case 'follows-conversation':
        return t('settings.slotFallbackFollowsConversation');
      default:
        return t('settings.slotFallbackNoConfigs');
    }
  };

  const configs = providerConfigs as ProviderConfig[];
  const primary = configs.find((c) => c.is_primary) ?? configs[0];
  const resetNotice = useSettingsStore((s) => s.settings?.model_roles_reset_notice);
  const dismissResetNotice = () => {
    const store = useSettingsStore.getState();
    if (store.settings) store.setSettings({ ...store.settings, model_roles_reset_notice: 'seen' });
    void api.updateSettings({ model_roles_reset_notice: 'seen' }).catch(() => { /* hidden now; at worst once more */ });
  };

  return <>
    {resetNotice === 'pending' && (
      <div role="status" data-testid="model-roles-reset-notice" className="my-2 flex items-start gap-3 rounded-lg bg-fill px-3 py-2 text-[12px] text-foreground">
        <span className="flex-1">{t('settings.modelRolesResetNotice')}</span>
        <button type="button" onClick={dismissResetNotice} data-testid="model-roles-reset-notice-ok" className="shrink-0 font-medium">
          {t('settings.modelRolesResetOk')}</button>
      </div>
    )}
    {/* 0.1.58 §6: the main model first, the default every new conversation starts on. */}
    {primary && onMainChange && <SettingRow name={<label htmlFor="settings-slot-main">{t('models.main')}</label>} full={t('models.mainPurpose')}>
      <RolePicker id="settings-slot-main" configs={configs} need="tools"
        current={{ configId: primary.id, model: primary.model }} onPick={(c) => onMainChange(c.configId, c.model)} />
    </SettingRow>}
    {MODEL_SLOTS.map((slot) => {
      const f = slotFallback(slot.id, { configs: providerConfigs });
      return (
        <SettingRow key={slot.id} name={<label htmlFor={`settings-slot-${slot.id}`}>{t(slot.labelKey)}</label>}
          short={!values[slot.settingsKey] && <span data-testid={`slot-fallback-${slot.id}`} data-kind={f.kind}>{fallbackText(f)}</span>}
          full={<><p data-testid={`slot-purpose-${slot.id}`}>{t(slot.purposeKey)}</p><p>{t('settings.modelRolesLede')}</p></>}>
          {/* 0.1.58 §6: a slot names a config AND (optionally) one model of it. */}
          <div data-testid={`slot-${slot.id}`} className="min-w-0">
            <RolePicker id={`settings-slot-${slot.id}`} configs={configs} need={slot.id === 'vision' ? 'vision' : null}
              current={values[slot.settingsKey] ? (() => {
                const cfg = configs.find((c) => String(c.id) === values[slot.settingsKey]);
                return cfg ? { configId: cfg.id, model: values[modelKeyOf(slot.settingsKey)] || cfg.model } : null;
              })() : null}
              unsetLabel={t('models.unset')}
              onUnset={() => { onChange(slot.settingsKey, ''); onChange(modelKeyOf(slot.settingsKey), ''); }}
              onPick={(c) => {
                const cfg = configs.find((x) => x.id === c.configId);
                onChange(slot.settingsKey, String(c.configId));
                onChange(modelKeyOf(slot.settingsKey), cfg && cfg.model === c.model ? '' : c.model);
              }} />
          </div>
        </SettingRow>
      );
    })}
  </>;
}
