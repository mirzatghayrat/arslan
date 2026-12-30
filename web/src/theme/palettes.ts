import type { Palette } from "../stores/themeStore";

export interface ResolvedTokens { background: string; surface: string; foreground: string; mutedForeground: string; primary: string; primaryForeground: string; }
export const PALETTE_TOKENS: Record<Palette, { light: ResolvedTokens; dark: ResolvedTokens }> = {
  current:  { light: { background:"#FFFFFF", surface:"#FFFFFF", foreground:"#171717", mutedForeground:"#6B6B6B", primary:"#D9741A", primaryForeground:"#1F0F00" }, dark: { background:"#161616", surface:"#1C1C1C", foreground:"#F5F5F5", mutedForeground:"#A3A3A3", primary:"#D9741A", primaryForeground:"#1F0F00" } },
};
