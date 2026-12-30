import type { ToolActivity } from "../../types";
import EChart from "../EChart";
import DeckDownloadCard from "../DeckDownloadCard";
import type { StoredArtifact } from "../../api/client.types";
import { useWorkbench } from "../../stores/workbenchStore";
import FileCard from "./FileCard";
import ToolPictures from "./ToolPictures";
import { useTranslation } from "react-i18next";

/** Cards shown inline; the rest are one click away in the workbench's 任务 tab. */
export const INLINE_FILES = 3;

/** One card per file: a file written twice in a turn shows its last version. Keyed by the
 *  server's `logical_key` (BR2: a write's snapshot and attach_file's copy share it but not the
 *  title), else by title. */
export function lastVersions(files: StoredArtifact[] = []): StoredArtifact[] {
  const byFile = new Map<string, StoredArtifact>();
  for (const f of files) byFile.set(f.logical_key ?? f.title, f);
  return [...byFile.values()];
}

/**
 * What the turn made, under the answer (0.1.58 §1): charts and SVG drawn inline, the deck
 * card, and files to download — kept exactly as the old tool card showed them, now without
 * the card around them. Files are cards that open in the reader (P2).
 *
 * 🔒 SECURITY: artifactSvg/artifactChart/artifactPptx are populated ONLY from the backend
 * render_chart/render_deck tool_result frame (arslanStore), NEVER from LLM message text.
 */
export default function ReplyArtifacts({ activity, files = [], pictures = [] }: { activity?: ToolActivity; files?: StoredArtifact[]; pictures?: StoredArtifact[] }) {
  const { t } = useTranslation();
  const show = useWorkbench((s) => s.show);
  const has = activity?.artifactChart || activity?.artifactSvg || activity?.artifactPptx || files.length || pictures.length;
  if (!has) return null;
  return (
    <div className="flex max-w-xl flex-col gap-2" data-testid="reply-artifacts">
      {activity?.artifactChart && <EChart option={activity.artifactChart} className="tool-chart" />}
      {activity?.artifactSvg && <div className="tool-chart" dangerouslySetInnerHTML={{ __html: activity.artifactSvg }} />}
      {activity?.artifactPptx && <DeckDownloadCard {...activity.artifactPptx} />}
      <ToolPictures pictures={pictures} />
      {files.length > 0 && <div className="flex flex-wrap gap-2" data-testid="reply-files">
        {files.slice(0, INLINE_FILES).map((f) => <FileCard key={`${f.run_id}-${f.filename}`} file={f} among={files} />)}
        {files.length > INLINE_FILES && <button type="button" onClick={() => show("overview")} data-testid="reply-more-files"
          className="self-center text-[12px] text-subtle-foreground hover:text-foreground">{t("workbench.moreFiles", { count: files.length - INLINE_FILES })} ›</button>}
      </div>}
    </div>
  );
}
