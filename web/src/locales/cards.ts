// The asking cards as they are drawn in the Mac window's conversation (v0.1.68).
// `stop` joins two facts into sentences, `end` closes the last one.
export const cardMessages = {
  "en": {
    "timeLeft": "{{time}} left", "stop": ". ", "end": ".",
    "write": { "write": "Save “{{file}}”", "edit": "Edit “{{file}}”", "replace": "Replace “{{file}}”", "how": "Creates it, or replaces the old one.",
      "file": "File", "folder": "Folder" },
    "schedule": { "title": "Run “{{name}}” {{when}}", "titleCron": "Run “{{name}}” on a schedule", "titleOnce": "Run “{{name}}” once", "when": "When", "yes": "Create", "yesChat": "Create, don’t ask in this chat", "yesSub": "Create, don’t ask in this sub-session", "once": "Only this task", "onceLine": "Asks again for the next scheduled task." },
    "else": "Something else…",
    "question": { "own": "Something else…", "send": "Send" },
    "scope": { "once": "Just once", "task": "This task", "conversation": "This chat", "subSession": "This sub-session", "always": "Always", "onceLine": "Asks again next time." },
    "yes": { "once": "Allow once", "task": "Allow for this task", "conversation": "Allow in this chat", "subSession": "Allow in this sub-session", "always": "Always allow" },
    "script": { "will": "This script will {{what}}", "at": "{{what}} (line {{lines}})", "also": "Part of it Arslan can’t read: go through the code before allowing" }
  },
  "zh": {
    "timeLeft": "还剩 {{time}}", "stop": "。", "end": "。",
    "write": { "write": "写入“{{file}}”", "edit": "修改“{{file}}”", "replace": "覆盖“{{file}}”", "how": "新建，或者盖掉旧的。",
      "file": "文件", "folder": "文件夹" },
    "schedule": { "title": "{{when}}运行一次“{{name}}”", "titleCron": "定时运行“{{name}}”", "titleOnce": "只运行一次“{{name}}”", "when": "时间", "yes": "创建", "yesChat": "创建，这个对话里不再问", "yesSub": "创建，这个子会话里不再问", "once": "只建这一个", "onceLine": "下次建定时任务还会问你。" },
    "else": "换个做法…",
    "question": { "own": "都不是，我自己说…", "send": "发送" },
    "scope": { "once": "就这一次", "task": "这个任务", "conversation": "这个对话", "subSession": "这个子会话", "always": "以后都行", "onceLine": "下次还会问你。" },
    "yes": { "once": "允许这一次", "task": "这个任务里允许", "conversation": "这个对话里都允许", "subSession": "这个子会话里都允许", "always": "以后都允许" },
    "script": { "will": "这段脚本会{{what}}", "at": "{{what}}（第 {{lines}} 行）", "also": "还有 Arslan 读不出来的部分，允许前请读一遍代码" }
  },
  "ja": {
    "timeLeft": "残り {{time}}", "stop": "。", "end": "。",
    "write": { "write": "「{{file}}」を保存", "edit": "「{{file}}」を編集", "replace": "「{{file}}」を置き換え", "how": "新しく作るか、古いものを置き換えます。",
      "file": "ファイル", "folder": "フォルダ" },
    "schedule": { "title": "「{{name}}」を{{when}}実行", "titleCron": "「{{name}}」を定期実行", "titleOnce": "「{{name}}」を 1 回だけ実行", "when": "時刻", "yes": "作成", "yesChat": "作成（この会話ではもう聞かない）", "yesSub": "作成（このサブセッションではもう聞かない）", "once": "このタスクだけ", "onceLine": "次の定期タスクではまた確認します。" },
    "else": "別のやり方で…",
    "question": { "own": "どれでもない、自分で書く…", "send": "送信" },
    "scope": { "once": "今回だけ", "task": "このタスク", "conversation": "この会話", "subSession": "このサブセッション", "always": "今後ずっと", "onceLine": "次回はまた確認します。" },
    "yes": { "once": "今回だけ許可", "task": "このタスクで許可", "conversation": "この会話で許可", "subSession": "このサブセッションで許可", "always": "常に許可" },
    "script": { "will": "このスクリプトは{{what}}", "at": "{{what}}（{{lines}} 行目）", "also": "Arslan に読み取れない部分もあります。許可する前にコードを読んでください" }
  },
  "es": {
    "timeLeft": "Quedan {{time}}", "stop": ". ", "end": ".",
    "write": { "write": "Guardar «{{file}}»", "edit": "Editar «{{file}}»", "replace": "Reemplazar «{{file}}»", "how": "Lo crea o reemplaza el anterior.",
      "file": "Archivo", "folder": "Carpeta" },
    "schedule": { "title": "Ejecutar «{{name}}» {{when}}", "titleCron": "Ejecutar «{{name}}» de forma programada", "titleOnce": "Ejecutar «{{name}}» una sola vez", "when": "Cuándo", "yes": "Crear", "yesChat": "Crear y no preguntar en este chat", "yesSub": "Crear y no preguntar en esta subsesión", "once": "Solo esta tarea", "onceLine": "Volverá a preguntar con la próxima tarea programada." },
    "else": "Otra cosa…",
    "question": { "own": "Otra cosa…", "send": "Enviar" },
    "scope": { "once": "Solo una vez", "task": "Esta tarea", "conversation": "Este chat", "subSession": "Esta subsesión", "always": "Siempre", "onceLine": "La próxima vez volverá a preguntar." },
    "yes": { "once": "Permitir una vez", "task": "Permitir en esta tarea", "conversation": "Permitir en este chat", "subSession": "Permitir en esta subsesión", "always": "Permitir siempre" },
    "script": { "will": "Este script va a {{what}}", "at": "{{what}} (línea {{lines}})", "also": "Hay una parte que Arslan no puede leer: revisa el código antes de permitirlo" }
  },
  "de": {
    "timeLeft": "Noch {{time}}", "stop": ". ", "end": ".",
    "write": { "write": "„{{file}}“ speichern", "edit": "„{{file}}“ bearbeiten", "replace": "„{{file}}“ ersetzen", "how": "Legt sie an oder ersetzt die alte.",
      "file": "Datei", "folder": "Ordner" },
    "schedule": { "title": "„{{name}}“ {{when}} ausführen", "titleCron": "„{{name}}“ nach Zeitplan ausführen", "titleOnce": "„{{name}}“ einmal ausführen", "when": "Wann", "yes": "Erstellen", "yesChat": "Erstellen, in diesem Chat nicht fragen", "yesSub": "Erstellen, in dieser Unter-Sitzung nicht fragen", "once": "Nur diese Aufgabe", "onceLine": "Fragt bei der nächsten geplanten Aufgabe wieder." },
    "else": "Etwas anderes…",
    "question": { "own": "Etwas anderes…", "send": "Senden" },
    "scope": { "once": "Nur einmal", "task": "Diese Aufgabe", "conversation": "Dieser Chat", "subSession": "Diese Unter-Sitzung", "always": "Immer", "onceLine": "Fragt beim nächsten Mal wieder." },
    "yes": { "once": "Einmal erlauben", "task": "In dieser Aufgabe erlauben", "conversation": "In diesem Chat erlauben", "subSession": "In dieser Unter-Sitzung erlauben", "always": "Immer erlauben" },
    "script": { "will": "Dieses Skript wird {{what}}", "at": "{{what}} (Zeile {{lines}})", "also": "Einen Teil kann Arslan nicht lesen: Geh den Code durch, bevor du es erlaubst" }
  },
  "fr": {
    "timeLeft": "Encore {{time}}", "stop": ". ", "end": ".",
    "write": { "write": "Enregistrer « {{file}} »", "edit": "Modifier « {{file}} »", "replace": "Remplacer « {{file}} »", "how": "Le crée ou remplace l’ancien.",
      "file": "Fichier", "folder": "Dossier" },
    "schedule": { "title": "Exécuter « {{name}} » {{when}}", "titleCron": "Exécuter « {{name}} » de façon planifiée", "titleOnce": "Exécuter « {{name}} » une seule fois", "when": "Quand", "yes": "Créer", "yesChat": "Créer sans redemander dans ce chat", "yesSub": "Créer sans redemander dans cette sous-session", "once": "Cette tâche seulement", "onceLine": "Redemandera pour la prochaine tâche planifiée." },
    "else": "Autre chose…",
    "question": { "own": "Autre chose…", "send": "Envoyer" },
    "scope": { "once": "Une seule fois", "task": "Cette tâche", "conversation": "Ce chat", "subSession": "Cette sous-session", "always": "Toujours", "onceLine": "Redemandera la prochaine fois." },
    "yes": { "once": "Autoriser une fois", "task": "Autoriser pour cette tâche", "conversation": "Autoriser dans ce chat", "subSession": "Autoriser dans cette sous-session", "always": "Toujours autoriser" },
    "script": { "will": "Ce script va {{what}}", "at": "{{what}} (ligne {{lines}})", "also": "Arslan ne peut pas en lire une partie : lis le code avant d’autoriser" }
  }
};
