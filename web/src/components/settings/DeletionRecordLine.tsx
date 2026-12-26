import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { request } from "../../api/client";

interface RecordStatus { status?: string; database_epoch?: number | null; saved_epoch?: number | null }

/** The record of deletions kept beside the database, read when the page opens: nothing while it is right, one line when it is not.
 *  A request that fails says nothing about the record (the page says elsewhere that Arslan cannot be reached), so it draws nothing. */
export default function DeletionRecordLine() {
  const { t } = useTranslation();
  const [wrong, setWrong] = useState<"ahead" | "attention" | null>(null);
  useEffect(() => {
    let gone = false;
    Promise.resolve().then(() => request<RecordStatus>("/memory/deletion-record-status", { cache: "no-store" })).then((r) => {
      if (gone) return;
      const right = r?.status === "current" && Number.isSafeInteger(r.database_epoch) && (r.database_epoch ?? -1) >= 0
        && r.database_epoch === r.saved_epoch;
      setWrong(right ? null : r?.status === "ahead" ? "ahead" : "attention");
    }).catch(() => {});
    return () => { gone = true; };
  }, []);
  if (!wrong) return null;
  return <p role="status" className="py-2 text-[12px] text-danger">
    {t(wrong === "ahead" ? "companion.deletionRecordAhead" : "companion.deletionRecordAttention")}</p>;
}
