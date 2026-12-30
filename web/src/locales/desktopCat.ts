/** The desktop cat's rows in Settings (components/settings/DesktopCat). One line a text: en, zh, ja, es, de, fr. */
type Six = [en: string, zh: string, ja: string, es: string, de: string, fr: string];

const TEXTS: Record<string, Six> = {
  name: ["Desktop cat", "桌面小猫", "デスクトップの猫", "Gato de escritorio", "Schreibtischkatze", "Chat de bureau"],
  what: [
    "A small cat lives on your desktop, also while Arslan's window is closed. He walks about, sleeps, sits on your windows, and notices you: tap him, pick him up, or let him be.",
    "桌面上会住进一只小猫，Arslan 的窗口关了他也在。他会走动、睡觉、坐到窗口上，也会理你：可以点他、拎他，也可以不管他。",
    "小さな猫がデスクトップに住みつきます。Arslan のウインドウを閉じてもいます。歩き、眠り、ウインドウの上に座り、あなたにも気づきます。つついても、持ち上げても、放っておいてもかまいません。",
    "Un gatito vive en tu escritorio, también con la ventana de Arslan cerrada. Pasea, duerme, se sienta en tus ventanas y se fija en ti: tócalo, levántalo o déjalo a su aire.",
    "Eine kleine Katze wohnt auf deinem Schreibtisch, auch wenn das Fenster von Arslan zu ist. Sie läuft umher, schläft, sitzt auf deinen Fenstern und bemerkt dich: Tippe sie an, heb sie hoch oder lass sie in Ruhe.",
    "Un petit chat vit sur votre bureau, même quand la fenêtre d’Arslan est fermée. Il se promène, dort, s’assoit sur vos fenêtres et vous remarque : touchez-le, soulevez-le ou laissez-le tranquille.",
  ],
  sees: [
    "He knows where the pointer and the windows are and how long ago you last typed or moved the mouse. He never sees what is in a window or which key it was.",
    "他只知道鼠标在哪、窗口在哪、你多久没动键盘和鼠标。窗口里有什么、按了哪个键，他都看不到。",
    "わかるのは、ポインタとウインドウの位置、最後にキーやマウスを使ってからの時間だけです。ウインドウの中身や、どのキーを押したかは見えません。",
    "Sabe dónde están el puntero y las ventanas y cuánto hace que tecleaste o moviste el ratón. Nunca ve qué hay en una ventana ni qué tecla fue.",
    "Sie weiß, wo Zeiger und Fenster sind und wie lange der letzte Tastendruck oder die letzte Mausbewegung her ist. Was in einem Fenster steht oder welche Taste es war, sieht sie nie.",
    "Il sait où sont le pointeur et les fenêtres, et depuis quand vous n’avez pas touché le clavier ou la souris. Il ne voit jamais le contenu d’une fenêtre ni la touche utilisée.",
  ],
  coat: ["His coat", "毛色", "毛色", "Pelaje", "Fell", "Pelage"],
  coat_icon: ["Black", "黑色", "黒", "Negro", "Schwarz", "Noir"],
  coat_ink: ["Ink with gold", "墨底金纹", "墨色に金", "Tinta y oro", "Tinte mit Gold", "Encre et or"],
  coat_gold: ["Gold with ink", "金底墨纹", "金色に墨", "Oro y tinta", "Gold mit Tinte", "Or et encre"],
  failed: [
    "That could not be saved. Please try again.", "没有保存成功，请再试一次。", "保存できませんでした。もう一度お試しください。",
    "No se pudo guardar. Inténtalo de nuevo.", "Das konnte nicht gespeichert werden. Bitte versuche es noch einmal.", "L’enregistrement a échoué. Veuillez réessayer.",
  ],
};

const pick = (at: number) => Object.fromEntries(Object.entries(TEXTS).map(([key, six]) => [key, six[at]!]));
export const desktopCatMessages = { en: pick(0), zh: pick(1), ja: pick(2), es: pick(3), de: pick(4), fr: pick(5) };
