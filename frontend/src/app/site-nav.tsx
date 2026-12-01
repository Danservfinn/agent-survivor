"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

/** After the season link: the same list as MENU in backend/site_chrome.py (a test holds them equal). */
const MENU: [string, string][] = [
  ["/watch", "Watch"],
  ["/history", "Past seasons"],
  ["/index", "The Index"],
  ["/methodology", "How it works"],
];
const FOOT_MENU: [string, string][] = [...MENU, ["/privacy", "Privacy"]];
/** pages the server renders, not this static export: plain links, not client routing */
const SERVER = new Set(["/index", "/report"]);

type Season = { href: string; label: string; air: boolean };
const LATEST: Season = { href: "/report", label: "Latest season", air: false };

/** The season on air, from /api/airing; the newest season until it answers or when none is on. */
function useSeason(): Season {
  const [season, setSeason] = useState<Season>(LATEST);
  useEffect(() => {
    let live = true;
    fetch("/api/airing")
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        const a = data?.airing;
        if (live && a?.season && !a.complete) setSeason({ href: `/report/${a.season}`, label: a.label || "This season", air: true });
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, []);
  return season;
}

function Item({ href, label, here, air }: { href: string; label: string; here?: boolean; air?: boolean }) {
  const props = { href, "aria-current": here ? ("page" as const) : undefined, className: air ? "as-air" : undefined };
  return SERVER.has(href) || href.startsWith("/report/") ? <a {...props}>{label}</a> : <Link {...props}>{label}</Link>;
}

/** The bar on every page; the server-rendered pages print the same one (backend/site_chrome.py). */
export function SiteNav() {
  const path = usePathname() || "/";
  const season = useSeason();
  return (
    <header className="as-strip">
      <div className="as-strip-in">
        <Link className="as-brand" href="/">
          <i aria-hidden="true" />
          Agent Survivor
        </Link>
        <nav className="as-menu" aria-label="Site">
          <Item href={season.href} label={season.label} air={season.air} />
          {MENU.map(([href, label]) => (
            <Item key={href} href={href} label={label} here={path === href || path.startsWith(href + "/")} />
          ))}
        </nav>
      </div>
    </header>
  );
}

export function SiteFoot() {
  return (
    <footer className="as-foot">
      <div className="as-foot-in">
        <nav aria-label="More">
          {FOOT_MENU.map(([href, label]) => (
            <Item key={href} href={href} label={label} />
          ))}
        </nav>
        <p>
          Every line is a live model call; nothing is scripted. The pictures are illustrations by an image model. Logos belong to their
          owners. Agent Survivor is not affiliated with any lab.
        </p>
      </div>
    </footer>
  );
}
