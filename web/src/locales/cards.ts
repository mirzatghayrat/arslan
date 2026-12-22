// The asking cards as they are drawn in the Mac window's conversation (v0.1.68).
// `stop` joins two facts into sentences, `end` closes the last one.
export const cardMessages = {
  "en": {
    "timeLeft": "{{time}} left", "stop": ". ", "end": ".",
    "write": { "write": "Save “{{file}}”", "edit": "Edit “{{file}}”", "replace": "Replace “{{file}}”", "how": "Creates it, or replaces the old one.",
      "file": "File", "folder": "Folder" },
    "schedule": { "title": "Run “{{name}}” {{when}}", "titleCron": "Run “{{name}}” on a schedule", "when": "When" }
  },
  "zh": {
    "timeLeft": "还剩 {{time}}", "stop": "。", "end": "。",
    "write": { "write": "写入“{{file}}”", "edit": "修改“{{file}}”", "replace": "覆盖“{{file}}”", "how": "新建，或者盖掉旧的。",
      "file": "文件", "folder": "文件夹" },
    "schedule": { "title": "{{when}}运行一次“{{name}}”", "titleCron": "定时运行“{{name}}”", "when": "时间" }
  },
  "ja": {
    "timeLeft": "残り {{time}}", "stop": "。", "end": "。",
    "write": { "write": "「{{file}}」を保存", "edit": "「{{file}}」を編集", "replace": "「{{file}}」を置き換え", "how": "新しく作るか、古いものを置き換えます。",
      "file": "ファイル", "folder": "フォルダ" },
    "schedule": { "title": "「{{name}}」を{{when}}実行", "titleCron": "「{{name}}」を定期実行", "when": "時刻" }
  },
  "es": {
    "timeLeft": "Quedan {{time}}", "stop": ". ", "end": ".",
    "write": { "write": "Guardar «{{file}}»", "edit": "Editar «{{file}}»", "replace": "Reemplazar «{{file}}»", "how": "Lo crea o reemplaza el anterior.",
      "file": "Archivo", "folder": "Carpeta" },
    "schedule": { "title": "Ejecutar «{{name}}» {{when}}", "titleCron": "Ejecutar «{{name}}» de forma programada", "when": "Cuándo" }
  },
  "de": {
    "timeLeft": "Noch {{time}}", "stop": ". ", "end": ".",
    "write": { "write": "„{{file}}“ speichern", "edit": "„{{file}}“ bearbeiten", "replace": "„{{file}}“ ersetzen", "how": "Legt sie an oder ersetzt die alte.",
      "file": "Datei", "folder": "Ordner" },
    "schedule": { "title": "„{{name}}“ {{when}} ausführen", "titleCron": "„{{name}}“ nach Zeitplan ausführen", "when": "Wann" }
  },
  "fr": {
    "timeLeft": "Encore {{time}}", "stop": ". ", "end": ".",
    "write": { "write": "Enregistrer « {{file}} »", "edit": "Modifier « {{file}} »", "replace": "Remplacer « {{file}} »", "how": "Le crée ou remplace l’ancien.",
      "file": "Fichier", "folder": "Dossier" },
    "schedule": { "title": "Exécuter « {{name}} » {{when}}", "titleCron": "Exécuter « {{name}} » de façon planifiée", "when": "Quand" }
  }
};
