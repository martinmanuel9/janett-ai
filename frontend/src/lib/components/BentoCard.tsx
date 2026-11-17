import React, { useMemo } from "react";

import { BentoCard as MagicBentoCard } from "@/magicui/bento-grid";
import { cn } from "@/lib/utils";

type Props = {
  /** The ID used to identify this component in Dash callbacks. */
  id?: string;
  /** Extra CSS classes for the card, for example a column span. */
  className?: string;
  /** The card title. */
  name: string;
  /** One or two sentences under the title. */
  description?: string;
  /** A short label above the title, for example a requirement ID. */
  eyebrow?: string;
  /**
   * Where the card's link goes. The link shows under the description at all
   * times, so people see where the card leads. It is a plain `<a href>`, so
   * it loads the page in full. Without a link, the card has none.
   */
  href?: string;
  /** The link text. */
  cta?: string;
  /** Dash components inside the card, such as a list or a button. */
  children?: React.ReactNode;
  /** Dash-assigned callback that updates props. */
  setProps?: (props: Record<string, unknown>) => void;
};

// Restyles Magic UI's card for the Janett AI theme without editing its source:
// theme colors, a smaller title, and a readable description. The title comes
// first and the children last, the card doesn't lift on hover, and the link
// under the description shows at every width instead of only on hover.
const THEMED = cn(
  "flex-col-reverse justify-end bg-surface",
  "[&_h3]:text-base [&_h3]:text-fg [&_h3]:dark:text-fg",
  "[&_p.text-neutral-400]:text-sm [&_p.text-neutral-400]:text-muted",
  "[&_[data-slot=button]]:px-0 [&_[data-slot=button]]:text-violet-700 [&_[data-slot=button]]:dark:text-violet-300",
  "[&_[data-slot=button]]:focus-visible:outline-2 [&_[data-slot=button]]:focus-visible:outline-violet-500",
  "[&>.p-4>:first-child]:translate-y-0!",
  "[&>.p-4>:last-child]:mt-1 [&>.p-4>:last-child]:flex!",
  "[&>.bottom-0]:hidden!",
);

// Without a link: no link row, and the children sit at the bottom, so actions line up across a row of cards.
const UNLINKED = "justify-between [&>.p-4>:last-child]:hidden!";

/**
 * One card of Magic UI's bento grid, with Dash children inside.
 */
const BentoCard = ({ id, className, name, description = "", eyebrow, href, cta = "Open", children }: Props) => {
  // Magic UI draws its `Icon` above the title; the eyebrow takes that place.
  const Eyebrow = useMemo(
    () =>
      function Eyebrow() {
        return eyebrow ? (
          <span className="mb-1 font-mono text-xs font-medium text-violet-700 dark:text-violet-300">{eyebrow}</span>
        ) : null;
      },
    [eyebrow],
  );
  const linked = Boolean(href);
  return (
    <MagicBentoCard
      id={id}
      name={name}
      description={description}
      href={href || ""}
      cta={cta}
      Icon={Eyebrow}
      background={children ? <div className="px-4 pb-4">{children}</div> : null}
      className={cn("col-span-1", THEMED, !linked && UNLINKED, className)}
    />
  );
};

export default BentoCard;
