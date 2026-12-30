/** A picture or a video shown large over the window (components/look). One line a text: en, zh, ja, es, de, fr. */
type Six = [en: string, zh: string, ja: string, es: string, de: string, fr: string];

const TEXTS: Record<string, Six> = {
  previous: ["Previous", "上一个", "前へ", "Anterior", "Vorheriges", "Précédent"],
  next: ["Next", "下一个", "次へ", "Siguiente", "Nächstes", "Suivant"],
};

const pick = (at: number) => Object.fromEntries(Object.entries(TEXTS).map(([key, six]) => [key, six[at]!]));
export const lookMessages = { en: pick(0), zh: pick(1), ja: pick(2), es: pick(3), de: pick(4), fr: pick(5) };
