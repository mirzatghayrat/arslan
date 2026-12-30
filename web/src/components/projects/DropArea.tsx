import { useRef, useState, type DragEvent, type ReactNode } from "react";

const carriesFiles = (event: DragEvent) => Array.from(event.dataTransfer?.types ?? []).includes("Files");

/** The page as a place to drop files on: a sheet of glass lies over it while they are held. */
export default function DropArea({ on, title, note, onFiles, children }: {
  on: boolean; title: string; note: string; onFiles: (files: File[]) => void; children: ReactNode;
}) {
  const [held, setHeld] = useState(false);
  const depth = useRef(0);          // enter and leave come for every element underneath too
  const end = () => { depth.current = 0; setHeld(false); };
  return <div className="relative h-full min-h-0"
    onDragEnter={event => { if (on && carriesFiles(event)) { event.preventDefault(); depth.current += 1; setHeld(true); } }}
    onDragOver={event => { if (on && carriesFiles(event)) event.preventDefault(); }}
    onDragLeave={() => { if (held && --depth.current <= 0) end(); }}
    onDrop={event => { if (!on || !carriesFiles(event)) return; event.preventDefault(); end(); onFiles(Array.from(event.dataTransfer.files)); }}>
    {children}
    {on && held && <div className="drop-glass" data-testid="drop-glass"><b className="text-[15px]">{title}</b>
      <span className="text-[12px] text-muted-foreground">{note}</span></div>}
  </div>;
}
