/** The shell footer: the label legend and where the data comes from (the API URL, or the static snapshot's config hash). */
export function Footer({ source }: { source: { label: string; value: string } }) {
  return (
    <footer className="shell-footer">
      <div className="shell-footer-inner" data-data-source={source.label}>
        Every number carries a label: observed, modelled, attributed (model), attributed (data), not attributed, or residual.{" "}
        {source.label === "API" ? (
          <>
            API: <code>{source.value}</code>
          </>
        ) : (
          <>
            {source.label} · <code>{source.value}</code>
          </>
        )}
      </div>
    </footer>
  );
}
