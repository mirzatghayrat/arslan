import i18n from "i18next";
import LanguageDetector from "i18next-browser-languagedetector";
import { initReactI18next } from "react-i18next";

import de from "./locales/de.json";
import en from "./locales/en.json";
import es from "./locales/es.json";
import fr from "./locales/fr.json";
import ja from "./locales/ja.json";
import zh from "./locales/zh.json";
import { companionMessages } from "./locales/companion";
import { memoryPageMessages } from "./locales/memoryPage";
import { capabilityListMessages } from "./locales/capabilityList";
import { projectsMessages } from "./locales/projects";
import { projectMaterialsMessages } from "./locales/projectMaterials";
import { discoverMessages } from "./locales/discover";
import { progressPageMessages } from "./locales/progressPage";
import { eraseRunMessages } from "./locales/eraseRun";
import { taskMessages } from "./locales/tasks";
import { validationMessages } from "./locales/validation";
import { dockMessages } from "./locales/dock";
import { inputMessages } from "./locales/inputs";
import { runningMessages } from "./locales/running";
import { scheduledOnceMessages } from "./locales/scheduledOnce";
import { modelKeysMessages } from "./locales/modelKeys";
import { pagesReadMessages } from "./locales/pagesRead";
import { workspaceMessages } from "./locales/workspace";
import { jobMessages } from "./locales/jobs";
import { railMessages } from "./locales/rail";
import { lookMessages } from "./locales/look";
import { desktopCatMessages } from "./locales/desktopCat";
import { handsMessages } from "./locales/hands";
import { proactiveMessages } from "./locales/proactive";
import { panelMessages, activityMessages } from "./locales/panel";
import { processMessages } from "./locales/process";
import { workbenchMessages } from "./locales/workbench";
import { modelsMessages } from "./locales/models";
import { connectionMessages } from "./locales/connections";
import { cardMessages } from "./locales/cards";
import { backgroundMessages } from "./locales/background";
import { panelHomeMessages } from "./locales/panelHome";
import { uiMessages } from "./locales/ui";
import { designMessages } from "./locales/design";
import { settingsPageMessages } from "./locales/settingsPage";
import { catalogDisplayMessages as catalogMessages } from "./locales/catalog";

export const SUPPORTED_LANGUAGES = ["en", "zh", "ja", "es", "de", "fr"] as const;
export type Lang = (typeof SUPPORTED_LANGUAGES)[number];

void i18n
  .use(LanguageDetector)
  .use(initReactI18next)
  .init({
    resources: {
      en: { translation: { ...en, cards: cardMessages.en, background: backgroundMessages.en, panelHome: panelHomeMessages.en, design: designMessages.en, settingsPage: settingsPageMessages.en, eraseRun: eraseRunMessages.en, catalogUI: catalogMessages.en, companion: companionMessages.en, memoryPage: memoryPageMessages.en, capabilityList: capabilityListMessages.en, projectsUI: projectsMessages.en, projectMaterials: projectMaterialsMessages.en, progressPage: progressPageMessages.en, discover: discoverMessages.en, tasks: taskMessages.en, validation: validationMessages.en, dock: dockMessages.en, inputs: inputMessages.en, workspace: workspaceMessages.en, jobs: jobMessages.en, rail: railMessages.en, look: lookMessages.en, hands: handsMessages.en, proactive: proactiveMessages.en, panel: panelMessages.en, activityPage: activityMessages.en, process: processMessages.en, workbench: workbenchMessages.en, models: modelsMessages.en, connectionsUI: connectionMessages.en, ui: uiMessages.en, running: runningMessages.en, scheduledOnce: scheduledOnceMessages.en, modelKeys: modelKeysMessages.en, pagesRead: pagesReadMessages.en, desktopCat: desktopCatMessages.en } },
      zh: { translation: { ...zh, cards: cardMessages.zh, background: backgroundMessages.zh, panelHome: panelHomeMessages.zh, design: designMessages.zh, settingsPage: settingsPageMessages.zh, eraseRun: eraseRunMessages.zh, catalogUI: catalogMessages.zh, companion: companionMessages.zh, memoryPage: memoryPageMessages.zh, capabilityList: capabilityListMessages.zh, projectsUI: projectsMessages.zh, projectMaterials: projectMaterialsMessages.zh, progressPage: progressPageMessages.zh, discover: discoverMessages.zh, tasks: taskMessages.zh, validation: validationMessages.zh, dock: dockMessages.zh, inputs: inputMessages.zh, workspace: workspaceMessages.zh, jobs: jobMessages.zh, rail: railMessages.zh, look: lookMessages.zh, hands: handsMessages.zh, proactive: proactiveMessages.zh, panel: panelMessages.zh, activityPage: activityMessages.zh, process: processMessages.zh, workbench: workbenchMessages.zh, models: modelsMessages.zh, connectionsUI: connectionMessages.zh, ui: uiMessages.zh, running: runningMessages.zh, scheduledOnce: scheduledOnceMessages.zh, modelKeys: modelKeysMessages.zh, pagesRead: pagesReadMessages.zh, desktopCat: desktopCatMessages.zh } },
      ja: { translation: { ...ja, cards: cardMessages.ja, background: backgroundMessages.ja, panelHome: panelHomeMessages.ja, design: designMessages.ja, settingsPage: settingsPageMessages.ja, eraseRun: eraseRunMessages.ja, catalogUI: catalogMessages.ja, companion: companionMessages.ja, memoryPage: memoryPageMessages.ja, capabilityList: capabilityListMessages.ja, projectsUI: projectsMessages.ja, projectMaterials: projectMaterialsMessages.ja, progressPage: progressPageMessages.ja, discover: discoverMessages.ja, tasks: taskMessages.ja, validation: validationMessages.ja, dock: dockMessages.ja, inputs: inputMessages.ja, workspace: workspaceMessages.ja, jobs: jobMessages.ja, rail: railMessages.ja, look: lookMessages.ja, hands: handsMessages.ja, proactive: proactiveMessages.ja, panel: panelMessages.ja, activityPage: activityMessages.ja, process: processMessages.ja, workbench: workbenchMessages.ja, models: modelsMessages.ja, connectionsUI: connectionMessages.ja, ui: uiMessages.ja, running: runningMessages.ja, scheduledOnce: scheduledOnceMessages.ja, modelKeys: modelKeysMessages.ja, pagesRead: pagesReadMessages.ja, desktopCat: desktopCatMessages.ja } },
      es: { translation: { ...es, cards: cardMessages.es, background: backgroundMessages.es, panelHome: panelHomeMessages.es, design: designMessages.es, settingsPage: settingsPageMessages.es, eraseRun: eraseRunMessages.es, catalogUI: catalogMessages.es, companion: companionMessages.es, memoryPage: memoryPageMessages.es, capabilityList: capabilityListMessages.es, projectsUI: projectsMessages.es, projectMaterials: projectMaterialsMessages.es, progressPage: progressPageMessages.es, discover: discoverMessages.es, tasks: taskMessages.es, validation: validationMessages.es, dock: dockMessages.es, inputs: inputMessages.es, workspace: workspaceMessages.es, jobs: jobMessages.es, rail: railMessages.es, look: lookMessages.es, hands: handsMessages.es, proactive: proactiveMessages.es, panel: panelMessages.es, activityPage: activityMessages.es, process: processMessages.es, workbench: workbenchMessages.es, models: modelsMessages.es, connectionsUI: connectionMessages.es, ui: uiMessages.es, running: runningMessages.es, scheduledOnce: scheduledOnceMessages.es, modelKeys: modelKeysMessages.es, pagesRead: pagesReadMessages.es, desktopCat: desktopCatMessages.es } },
      de: { translation: { ...de, cards: cardMessages.de, background: backgroundMessages.de, panelHome: panelHomeMessages.de, design: designMessages.de, settingsPage: settingsPageMessages.de, eraseRun: eraseRunMessages.de, catalogUI: catalogMessages.de, companion: companionMessages.de, memoryPage: memoryPageMessages.de, capabilityList: capabilityListMessages.de, projectsUI: projectsMessages.de, projectMaterials: projectMaterialsMessages.de, progressPage: progressPageMessages.de, discover: discoverMessages.de, tasks: taskMessages.de, validation: validationMessages.de, dock: dockMessages.de, inputs: inputMessages.de, workspace: workspaceMessages.de, jobs: jobMessages.de, rail: railMessages.de, look: lookMessages.de, hands: handsMessages.de, proactive: proactiveMessages.de, panel: panelMessages.de, activityPage: activityMessages.de, process: processMessages.de, workbench: workbenchMessages.de, models: modelsMessages.de, connectionsUI: connectionMessages.de, ui: uiMessages.de, running: runningMessages.de, scheduledOnce: scheduledOnceMessages.de, modelKeys: modelKeysMessages.de, pagesRead: pagesReadMessages.de, desktopCat: desktopCatMessages.de } },
      fr: { translation: { ...fr, cards: cardMessages.fr, background: backgroundMessages.fr, panelHome: panelHomeMessages.fr, design: designMessages.fr, settingsPage: settingsPageMessages.fr, eraseRun: eraseRunMessages.fr, catalogUI: catalogMessages.fr, companion: companionMessages.fr, memoryPage: memoryPageMessages.fr, capabilityList: capabilityListMessages.fr, projectsUI: projectsMessages.fr, projectMaterials: projectMaterialsMessages.fr, progressPage: progressPageMessages.fr, discover: discoverMessages.fr, tasks: taskMessages.fr, validation: validationMessages.fr, dock: dockMessages.fr, inputs: inputMessages.fr, workspace: workspaceMessages.fr, jobs: jobMessages.fr, rail: railMessages.fr, look: lookMessages.fr, hands: handsMessages.fr, proactive: proactiveMessages.fr, panel: panelMessages.fr, activityPage: activityMessages.fr, process: processMessages.fr, workbench: workbenchMessages.fr, models: modelsMessages.fr, connectionsUI: connectionMessages.fr, ui: uiMessages.fr, running: runningMessages.fr, scheduledOnce: scheduledOnceMessages.fr, modelKeys: modelKeysMessages.fr, pagesRead: pagesReadMessages.fr, desktopCat: desktopCatMessages.fr } },
    },
    fallbackLng: "en",
    supportedLngs: [...SUPPORTED_LANGUAGES],
    load: "languageOnly",
    interpolation: { escapeValue: false },
    detection: { order: ["localStorage", "navigator"], caches: ["localStorage"] },
  });

export default i18n;
