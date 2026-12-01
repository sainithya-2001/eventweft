import type { ReactNode } from "react";

export const metadata = {
  title: "EVENTWEFT",
  description: "Evidence-grounded incident investigation and consequence simulation",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
