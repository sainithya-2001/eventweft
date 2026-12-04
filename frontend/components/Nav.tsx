"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const VIEWS = [
  { href: "/", text: "Overview" },
  { href: "/evidence", text: "Evidence & Timeline" },
  { href: "/network", text: "Dependency Network" },
  { href: "/validation", text: "Simulation & Validation" },
  { href: "/trace", text: "Trace a flight" },
] as const;

export function Nav() {
  const path = usePathname() ?? "/";
  return (
    <nav className="nav" aria-label="Views">
      <ul>
        {VIEWS.map((view) => {
          const current = view.href === "/" ? path === "/" : path.startsWith(view.href);
          return (
            <li key={view.href}>
              <Link href={view.href} aria-current={current ? "page" : undefined} className={current ? "nav-link nav-current" : "nav-link"}>
                {view.text}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
