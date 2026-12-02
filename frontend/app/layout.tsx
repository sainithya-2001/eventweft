import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";

import { Nav } from "@/components/Nav";
import { apiBaseUrl } from "@/lib/api";

import "./globals.css";

// The footer shows the API URL of the running server, so nothing is fixed at build time.
export const dynamic = "force-dynamic";

export const metadata: Metadata = {
  title: "EVENTWEFT",
  description: "Evidence-grounded incident investigation and consequence simulation",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <a href="#main" className="sr-only">
          Skip to content
        </a>
        <header className="shell-header">
          <div className="shell-header-inner">
            <Link href="/" className="wordmark">
              EVENTWEFT
              <span className="wordmark-sub">v0.1 · investigation archive</span>
            </Link>
            <Nav />
          </div>
        </header>
        <main id="main" className="shell-main">
          {children}
        </main>
        <footer className="shell-footer">
          <div className="shell-footer-inner">
            Every number carries a label: observed, modelled, attributed (model), attributed (data), not attributed, or residual. API:{" "}
            <code>{apiBaseUrl()}</code>
          </div>
        </footer>
      </body>
    </html>
  );
}
