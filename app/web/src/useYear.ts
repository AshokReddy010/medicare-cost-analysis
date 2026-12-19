import { useSearchParams } from "react-router-dom";
import { useMeta } from "./api";

/** The selected data year lives in the URL (?year=2023) so every view is linkable. */
export function useYear(): [number | undefined, (y: number) => void] {
  const [params, setParams] = useSearchParams();
  const meta = useMeta();
  const raw = Number(params.get("year"));
  const years = meta.data?.years ?? [];
  const year = years.includes(raw) ? raw : years[years.length - 1];
  const set = (y: number) => {
    const next = new URLSearchParams(params);
    next.set("year", String(y));
    next.delete("page");
    setParams(next);
  };
  return [year, set];
}
