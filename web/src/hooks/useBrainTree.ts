import { useCallback, useEffect, useState } from "react";
import { api, type BrainBranch } from "../api/client";

export function useBrainTree() {
  const [branches, setBranches] = useState<BrainBranch[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true); setError(null);
    try { setBranches((await api.getBrainTree()).branches); }
    catch (e) { setError(e instanceof Error ? e.message : "failed to load brain"); }
    finally { setLoading(false); }
  }, []);

  useEffect(() => { load(); }, [load]);
  return { branches, loading, error, refresh: load };
}
