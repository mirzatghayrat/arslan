import React from "react";
import RailIcon, { type RailIconName } from "./RailIcon";

interface Props {
  id: string; icon: RailIconName; name: string; current: boolean; onClick: () => void;
  /** Said to a screen reader instead of the name, when there is more to say than the name. */
  spoken?: string;
  waiting?: boolean;
  /** Whether its list is out, for a button that has one. The name then stands on the list, and no tip shows. */
  expanded?: boolean;
  describedBy?: string;
  onPointerEnter?: (event: React.PointerEvent) => void;
  onDragEnter?: (event: React.DragEvent) => void;
}

export default function RailButton({ id, icon, name, current, onClick, spoken, waiting, expanded, describedBy, onPointerEnter, onDragEnter }: Props) {
  return <button id={id} type="button" data-rail-button aria-label={spoken ?? name} aria-current={current ? "page" : undefined}
    aria-expanded={expanded} aria-controls={expanded === undefined ? undefined : "rail-panel"} aria-describedby={describedBy}
    onClick={onClick} onPointerEnter={onPointerEnter} onDragEnter={onDragEnter}
    className={`rail-button group relative grid h-9 w-9 shrink-0 place-items-center rounded-[10px] hover:text-foreground ${current ? "text-foreground" : "text-muted-foreground"}`}>
    <RailIcon name={icon} waiting={waiting} />
    {expanded === undefined && <span aria-hidden className="rail-tip">{spoken ?? name}</span>}
  </button>;
}
