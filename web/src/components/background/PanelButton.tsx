import { PanelRight } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useArslanStore } from "../../stores/arslanStore";
import { useWorkbench } from "../../stores/workbenchStore";
import DotMark from "../kit/DotMark";
import { runningCount } from "./BackgroundPage";
import { useBackgroundTasks } from "./useBackgroundTasks";

/**
 * The title bar's one button for the side panel. While something runs behind the conversation and the panel is shut, its
 * icon is the moving dots and a press opens the Background page (v0.1.69; before, a "Background N" pill stood beside it
 * and an "N running" chip above the composer). Open, the panel's own tab moves instead.
 */
export default function PanelButton({ conversationId }: { conversationId: string }) {
  const { t } = useTranslation();
  const open = useWorkbench((s) => s.open);
  const jobs = useArslanStore((s) => s.jobs);
  const busy = runningCount(Object.values(jobs), useBackgroundTasks(conversationId));
  const moving = !open && busy > 0;
  const name = moving ? t("workbench.bg", { count: busy }) : t("workbench.toggle");
  return <button id="toggle-control-panel" type="button" data-testid="workbench-toggle" aria-label={name} title={name} aria-expanded={open}
    onClick={() => { const panel = useWorkbench.getState(); if (moving) panel.show("progress"); else panel.toggle(); }}
    className={`flex h-7 w-8 items-center justify-center rounded-lg transition-colors ${
      open ? "bg-fill text-foreground" : "text-muted-foreground hover:bg-foreground/5 hover:text-foreground"}`}>
    {moving ? <DotMark mark="think" size={18} className="text-foreground" testId="workbench-toggle-busy" /> : <PanelRight size={16} strokeWidth={1.6} aria-hidden />}
  </button>;
}
