/**
 * "What if?": the frozen runs of a different response, each compared with the baseline using the same model. Every
 * value is modelled and carries its chip; the wording says "modelled", never "caused" (evidence-integrity steering).
 */
import { Labelled, LabelledText } from "@/components/Labelled";
import { formatEastern, formatUtcTime } from "@/lib/format";
import type { WhatIf, WhatIfCard } from "@/lib/whatif";

function Minutes({ v }: { v: WhatIfCard["minutes"] }) {
  if (!v) return null;
  return <LabelledText label={v.label}>{`${v.value} minutes`}</LabelledText>;
}

function Card({ card }: { card: WhatIfCard }) {
  const diff = card.difference.value;
  const less = diff !== null && diff >= 0;
  const abs = (v: WhatIfCard["difference"]) => ({ ...v, value: v.value === null ? null : Math.abs(v.value) });
  return (
    <li className="what-if-card" data-what-if={card.variant}>
      <h3 className="what-if-title">
        {card.before}
        <Minutes v={card.minutes} />
        {card.after}
        {card.time ? (
          <>
            {" "}(<time dateTime={card.time} title={formatEastern(card.time)}>{formatUtcTime(card.time)}</time>
            {card.timeNote ? `, ${card.timeNote}` : ""})
          </>
        ) : null}
      </h3>
      <p className="muted small"><code>{card.variant}</code></p>
      <p className="what-if-m" data-field="M">M in this variant: <Labelled v={card.M} /></p>
      <p className="what-if-diff" data-field="difference">
        <Labelled v={abs(card.difference)} /> (<Labelled v={abs(card.differenceShare)} />) {less ? "less" : "more"} modelled excess delay than the baseline
      </p>
      {card.perMinute ? (
        <p className="what-if-rate" data-field="per-minute">
          ≈ <Labelled v={card.perMinute} hideUnit /> modelled delay minutes per minute of ground stop
        </p>
      ) : null}
    </li>
  );
}

export function WhatIfPanel({ whatIf }: { whatIf: WhatIf }) {
  return (
    <>
      <p>The frozen runs include alternative versions of the response. Each is compared with the baseline using the same model.</p>
      {whatIf.cards.length ? (
        <ul className="what-if-cards">
          {whatIf.cards.map((c) => (
            <Card key={c.variant} card={c} />
          ))}
        </ul>
      ) : (
        <p className="muted">No frozen variant changes the response.</p>
      )}
      <p className="small" data-field="caveat">
        Modelled values. The baseline model reproduces <Labelled v={whatIf.share} hideUnit /> of the observed excess (M ÷ D), so differences are
        estimates of direction and scale.
      </p>
    </>
  );
}
