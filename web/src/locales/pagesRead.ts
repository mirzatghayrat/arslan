/** The web pages opened for a reply (components/reply/PagesRead). `note` keeps what the old "Source links" lines said: a page
 *  that was opened is not a claim that was checked. */
export const pagesReadMessages = {
  en: { read_one: "{{count}} page read", read_other: "{{count}} pages read", list: "Pages read", partial: "read in part",
    note: "The pages Arslan opened. It doesn't mean the answer was verified." },
  zh: { read_one: "读过 {{count}} 个网页", read_other: "读过 {{count}} 个网页", list: "读过的网页", partial: "只读了一部分",
    note: "这些是 Arslan 打开过的网页，不等于结论已核实。" },
  ja: { read_one: "{{count}} ページを閲覧", read_other: "{{count}} ページを閲覧", list: "閲覧したページ", partial: "一部のみ",
    note: "Arslan が開いたページです。結論を検証したという意味ではありません。" },
  es: { read_one: "{{count}} página leída", read_other: "{{count}} páginas leídas", list: "Páginas leídas", partial: "leída en parte",
    note: "Las páginas que abrió Arslan. No significa que la respuesta esté verificada." },
  de: { read_one: "{{count}} Seite gelesen", read_other: "{{count}} Seiten gelesen", list: "Gelesene Seiten", partial: "nur teilweise gelesen",
    note: "Die Seiten, die Arslan geöffnet hat. Das heißt nicht, dass die Antwort geprüft ist." },
  fr: { read_one: "{{count}} page lue", read_other: "{{count}} pages lues", list: "Pages lues", partial: "lue en partie",
    note: "Les pages ouvertes par Arslan. Cela ne veut pas dire que la réponse est vérifiée." },
};
