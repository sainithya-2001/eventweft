import Link from "next/link";

/** A view that is not built yet. It says what it will show instead of showing anything made up. */
export function Placeholder({ title, purpose }: { title: string; purpose: string }) {
  return (
    <section className="panel placeholder">
      <h1>{title}</h1>
      <p>This view is not built yet in this version of the interface.</p>
      <p className="muted">{purpose}</p>
      <p>
        <Link href="/">Back to the Incident Overview</Link>
      </p>
    </section>
  );
}
