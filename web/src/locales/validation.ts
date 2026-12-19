const baseMessages = {
  en: { artifacts: "Deliverables", open: "Open saved file", failedReason: "Some checks failed. Review the evidence and remaining work before continuing.", changedReason: "A saved file changed or is no longer available. Check it again before accepting." },
  zh: { artifacts: "交付物", open: "打开已保存文件", failedReason: "部分检查未通过。请先查看证据与未完成事项，再决定是否继续。", changedReason: "已保存文件发生变化或无法找到，请重新检查后再验收。" },
  ja: { artifacts: "成果物", open: "保存したファイルを開く", failedReason: "一部の検証に失敗しました。続行前に証拠と残りの作業を確認してください。", changedReason: "保存したファイルが変更されたか見つかりません。承認前に再確認してください。" },
  es: { artifacts: "Entregables", open: "Abrir archivo guardado", failedReason: "Algunas comprobaciones fallaron. Revisa las pruebas y el trabajo pendiente antes de continuar.", changedReason: "Un archivo guardado cambió o ya no está disponible. Revísalo antes de aceptar." },
  de: { artifacts: "Ergebnisse", open: "Gespeicherte Datei öffnen", failedReason: "Einige Prüfungen sind fehlgeschlagen. Prüfe Belege und offene Arbeit vor dem Fortsetzen.", changedReason: "Eine gespeicherte Datei wurde geändert oder ist nicht mehr verfügbar. Bitte vor der Abnahme erneut prüfen." },
  fr: { artifacts: "Livrables", open: "Ouvrir le fichier enregistré", failedReason: "Certaines vérifications ont échoué. Consultez les preuves et le travail restant avant de continuer.", changedReason: "Un fichier enregistré a changé ou n’est plus disponible. Vérifiez-le à nouveau avant d’accepter." },
} as const;

const stateMessages = {
  en: { ...baseMessages.en, notRunReason: "Required checks have not run. Review the missing verifier or evidence before continuing; this result is not accepted." },
  zh: { ...baseMessages.zh, notRunReason: "必要检查尚未执行。请先查看缺少的验证器或证据，再决定是否继续；本次结果尚未验收。" },
  ja: { ...baseMessages.ja, notRunReason: "必要な検証が未実施です。続行前に不足する検証機能や証拠を確認してください。結果は未承認です。" },
  es: { ...baseMessages.es, notRunReason: "Faltan comprobaciones necesarias. Revisa el verificador o las pruebas que faltan antes de continuar; el resultado no está aceptado." },
  de: { ...baseMessages.de, notRunReason: "Erforderliche Prüfungen wurden nicht ausgeführt. Prüfe fehlende Prüffunktionen oder Belege vor dem Fortsetzen; das Ergebnis ist nicht abgenommen." },
  fr: { ...baseMessages.fr, notRunReason: "Des vérifications requises n’ont pas été effectuées. Consultez les outils ou preuves manquants avant de continuer ; le résultat n’est pas accepté." },
} as const;

export const validationMessages = {
  en: { ...stateMessages.en },
  zh: { ...stateMessages.zh },
  ja: { ...stateMessages.ja },
  es: { ...stateMessages.es },
  de: { ...stateMessages.de },
  fr: { ...stateMessages.fr },
} as const;
