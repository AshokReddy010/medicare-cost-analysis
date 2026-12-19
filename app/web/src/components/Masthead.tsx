import { useEffect, useId, useRef, useState } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import { searchPrescribers, useMeta } from "../api";
import { useYear } from "../useYear";

type Hit = Awaited<ReturnType<typeof searchPrescribers>>[number];

function Search() {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<Hit[]>([]);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const nav = useNavigate();
  const listId = useId();
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const term = q.trim();
    if (term.replace(/^rx-/i, "").length < 3) {
      setHits([]);
      return;
    }
    const t = setTimeout(() => {
      searchPrescribers(term)
        .then((h) => {
          setHits(h);
          setActive(0);
          setOpen(true);
        })
        .catch(() => setHits([]));
    }, 180);
    return () => clearTimeout(t);
  }, [q]);

  useEffect(() => {
    const close = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key === "/" && !(e.target instanceof HTMLInputElement || e.target instanceof HTMLSelectElement)) {
        e.preventDefault();
        box.current?.querySelector("input")?.focus();
      }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, []);

  const go = (h: Hit) => {
    setOpen(false);
    setQ("");
    nav(`/prescriber/${h.prescriber_id}?year=${h.latest_year}`);
  };

  return (
    <div className="search" ref={box}>
      <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true">
        <circle cx="7" cy="7" r="5" fill="none" stroke="currentColor" strokeWidth="1.8" />
        <path d="M11 11l4 4" stroke="currentColor" strokeWidth="1.8" />
      </svg>
      <input
        type="search"
        role="combobox"
        aria-expanded={open && hits.length > 0}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-label="Find a prescriber by ID"
        placeholder="Find RX-… (press /)"
        value={q}
        onChange={(e) => setQ(e.target.value)}
        onFocus={() => hits.length && setOpen(true)}
        onKeyDown={(e) => {
          if (!open || !hits.length) return;
          if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(a + 1, hits.length - 1)); }
          if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
          if (e.key === "Enter") { e.preventDefault(); go(hits[active]); }
          if (e.key === "Escape") setOpen(false);
        }}
      />
      {open && hits.length > 0 && (
        <ul id={listId} role="listbox" aria-label="Matching prescribers">
          {hits.map((h, i) => (
            <li key={h.prescriber_id} role="presentation">
              <a
                role="option"
                aria-selected={i === active}
                href={`/prescriber/${h.prescriber_id}`}
                onClick={(e) => { e.preventDefault(); go(h); }}
              >
                <span className="mono">{h.prescriber_id}</span>
                <span className="num">{h.max_risk_score.toFixed(1)}</span>
                <span className="muted" style={{ fontSize: "0.8rem" }}>{h.specialty}, {h.state}</span>
              </a>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ThemeToggle() {
  const [theme, setTheme] = useState<string | null>(() => document.documentElement.getAttribute("data-theme"));
  const dark = theme ? theme === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches;
  return (
    <button
      className="icon-btn"
      aria-label={dark ? "Use light theme" : "Use dark theme"}
      onClick={() => {
        const next = dark ? "light" : "dark";
        document.documentElement.setAttribute("data-theme", next);
        setTheme(next);
      }}
    >
      <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
        {dark ? (
          <circle cx="8" cy="8" r="3.5" fill="currentColor" />
        ) : (
          <path d="M11.5 10.5A5 5 0 0 1 5.5 4.5a5 5 0 1 0 6 6z" fill="currentColor" />
        )}
      </svg>
    </button>
  );
}

export default function Masthead() {
  const meta = useMeta();
  const [year, setYear] = useYear();
  const loc = useLocation();
  const keep = (path: string) => (year ? `${path}?year=${year}` : path);
  const showYears = loc.pathname === "/" || loc.pathname.startsWith("/prescriber");
  return (
    <header className="mast">
      <div className="mast-in">
        <Link to={keep("/")} className="brand" aria-label="RxSentinel home">
          <b>Rx<span>Sentinel</span></b>
          <small>Part D prescriber review desk</small>
        </Link>
        <nav className="nav" aria-label="Main">
          <NavLink to={keep("/")} end>Desk</NavLink>
          <NavLink to={keep("/study")}>Payments study</NavLink>
          <NavLink to={keep("/method")}>Method</NavLink>
          <NavLink to={keep("/data")}>Data</NavLink>
        </nav>
        <div className="mast-tools">
          {showYears && meta.data && (
            <div className="years" role="group" aria-label="Data year">
              {meta.data.years.map((y) => (
                <button key={y} aria-pressed={y === year} onClick={() => setYear(y)}>{y}</button>
              ))}
            </div>
          )}
          <Search />
          <ThemeToggle />
        </div>
      </div>
    </header>
  );
}
