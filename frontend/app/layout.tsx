import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";

import { Footer } from "@/components/Footer";
import { Nav } from "@/components/Nav";
import { apiBaseUrl } from "@/lib/api";
import { sourceText } from "@/lib/snapshot";

import "./globals.css";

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
        <Footer source={sourceText(apiBaseUrl())} />
      </body>
    </html>
  );
}
