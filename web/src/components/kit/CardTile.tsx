import type { LucideIcon } from "lucide-react";

/** A card's icon: a white glyph on one pane of dark grey frosted glass. Plain CSS gradients (`.card-tile`), no filter or
 *  backdrop blur, so a conversation with many cards scrolls as fast as one with none. Decoration: the title says it. */
export function CardTile({ icon: Icon }: { icon: LucideIcon }) {
  return <span aria-hidden="true" data-testid="card-tile" className="card-tile"><Icon size={19} strokeWidth={2} /></span>;
}
