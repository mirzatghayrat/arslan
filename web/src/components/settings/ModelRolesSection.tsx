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
import React from 'react';
import { useTranslation } from 'react-i18next';
import { Cpu } from 'lucide-react';

import { api } from '../../api/client';
import { useSettingsStore } from '../../stores/settingsStore';

import RolePicker from '../models/RolePicker';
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
  onGoToProviders?: () => void;
  /** 0.1.58 §6: the main model (the default for new conversations) — any model of any config. */
  onMainChange?: (configId: number, model: string) => void;
}

export default function ModelRolesSection({
  values,
  onChange,
  providerConfigs,
  onGoToProviders,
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

  return (
    <div className="bg-surface/60 border border-border rounded-2xl p-6 space-y-6">
      <div className="flex items-center gap-2 pb-4 border-b border-border/50 select-none">
        <Cpu className="w-4.5 h-4.5 text-primary-text" />
        <h3 className="text-xs font-semibold font-mono uppercase tracking-widest text-foreground leading-none">
          {t('settings.navModelRoles')}
        </h3>
      </div>
      <p className="text-[11px] text-muted-foreground font-sans leading-relaxed">
        {t('settings.modelRolesLede')}
      </p>
      {resetNotice === 'pending' && (
        <div role="status" data-testid="model-roles-reset-notice"
          className="flex items-start gap-3 rounded-lg border border-border bg-fill px-3 py-2 text-[11.5px] text-foreground">
          <span className="flex-1">{t('settings.modelRolesResetNotice')}</span>
          <button type="button" onClick={dismissResetNotice} data-testid="model-roles-reset-notice-ok"
            className="shrink-0 rounded-md px-2 py-0.5 font-medium hover:bg-fill-strong">{t('settings.modelRolesResetOk')}</button>
        </div>
      )}

      {/* One way out, not five. Rendering it per slot stacked five identical
          links — noise, and noise is how a real prompt stops being read. */}
      {providerConfigs.length === 0 && onGoToProviders && (
        <button
          type="button"
          data-testid="slot-goto-providers"
          onClick={onGoToProviders}
          className="text-[11px] underline text-primary-text hover:text-foreground self-start"
        >
          {t('settings.slotGoToProviders')}
        </button>
      )}

      {/* 0.1.58 §6: the main model first — the default every new conversation starts on. */}
      {primary && onMainChange && <div className="space-y-2">
        <label htmlFor="settings-slot-main" className="block text-[10.5px] font-mono font-medium text-muted-foreground uppercase tracking-wide">
          {t('models.main')}</label>
        <p className="text-[10px] text-subtle-foreground font-sans leading-relaxed">{t('models.mainPurpose')}</p>
        <RolePicker id="settings-slot-main" configs={configs} need="tools"
          current={{ configId: primary.id, model: primary.model }}
          onPick={(c) => onMainChange(c.configId, c.model)} />
      </div>}

      {MODEL_SLOTS.map((slot) => {
        const f = slotFallback(slot.id, { configs: providerConfigs });
        return (
          <div key={slot.id} className="space-y-2">
            <label
              htmlFor={`settings-slot-${slot.id}`}
              className="block text-[10.5px] font-mono font-medium text-muted-foreground uppercase tracking-wide"
            >
              {t(slot.labelKey)}
            </label>
            <p
              data-testid={`slot-purpose-${slot.id}`}
              className="text-[10px] text-subtle-foreground font-sans leading-relaxed"
            >
              {t(slot.purposeKey)}
            </p>
            {/* The testid lives on a wrapper rather than on Select: Select has ten
                call sites and does not forward arbitrary props, and widening its
                API for a test hook would be the wrong direction. */}
            <div data-testid={`slot-${slot.id}`}>
              {/* 0.1.58 §6: a slot names a config AND (optionally) one model of it. */}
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
            <p
              data-testid={`slot-fallback-${slot.id}`}
              data-kind={f.kind}
              className="text-[10px] text-subtle-foreground font-sans leading-relaxed"
            >
              {fallbackText(f)}
            </p>
          </div>
        );
      })}

      <p
        data-testid="embedding-pointer"
        className="text-[10px] text-subtle-foreground font-sans leading-relaxed pt-2 border-t border-border/50"
      >
        {t('settings.modelRolesEmbeddingPointer')}
      </p>
    </div>
  );
}
