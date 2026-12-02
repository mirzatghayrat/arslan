/**
 * ASK1-a (v0.1.64): "Ask only for risky commands" is the default again. v0.1.63's known-issue sheet, 0070's notice and
 * the markers that named "S2a-3 and #406" are gone. v0.1.66: the one-time note itself is gone too (its
 * `DELETE-BY: v0.1.65`), with its settings key and its strings in six languages.
 */
import { describe, it, expect } from "vitest";
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";

import en from "../locales/en.json";
import zh from "../locales/zh.json";
import ja from "../locales/ja.json";
import es from "../locales/es.json";
import de from "../locales/de.json";
import fr from "../locales/fr.json";

const repo = (path: string) => readFileSync(resolve(__dirname, "../../..", path), "utf8");
const LOCALES = { en, zh, ja, es, de, fr } as const;
const GONE = ["askRiskyConfirmTitle", "askRiskyConfirmBody", "askRiskyConfirmAction", "askRiskyConfirmCancel",
  "shellPolicyAskRiskyNote", "policyNoticeTitle", "policyNoticeBody",
  // S5a-2: the old "When to ask" control's strings.
  "labelShellConfirmPolicy", "shellPolicyAskAll", "shellPolicyAskRisky", "shellPolicyAskAllNote",
  // v0.1.66: the one-time note's.
  "policyNoticeRiskyTitle", "policyNoticeRiskyBody", "policyNoticeAllTitle", "policyNoticeAllBody", "policyNoticeOk"];

describe("ASK1-a: the old sheet and markers are gone", () => {
  it.each([
    "web/src/components/settings/AdvancedSection.tsx",
    "server/services/settings_service.py",
    "server/db/migrations/versions/_0070_ask_every_command.py",
  ])("%s no longer waits on S2a-3 and #406", (path) => {
    const text = repo(path);
    expect(text).not.toContain("DELETE-BY: v0.1.64");
    expect(text).not.toContain("#406");
    expect(text).not.toMatch(/askRiskyConfirm|shellPolicyAskRiskyNote|confirmSheet/);
  });

  it("the note and its settings key are gone (v0.1.66)", () => {
    expect(existsSync(resolve(__dirname, "../../..", "web/src/components/ShellPolicySwitchNotice.tsx"))).toBe(false);
    expect(repo("web/src/App.tsx")).not.toContain("ShellPolicySwitchNotice");
    for (const path of ["server/services/settings_service.py", "server/schemas.py", "web/src/api/client.types.ts"]) {
      expect(repo(path)).not.toContain("shell_policy_switch_notice");
    }
  });
});

describe.each(Object.entries(LOCALES))("ASK1-a strings in %s", (_lang, data) => {
  const s = data.settings as unknown as Record<string, string>;
  it("drops the old strings", () => {
    for (const key of GONE) expect(s[key]).toBeUndefined();
  });
});
