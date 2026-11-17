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
  /** A short label above the title, for example a use case ID. */
  eyebrow?: string;
  /**
   * Where the card's link goes. With a link, the card follows Magic UI's
   * layout: the children on top, the title below, and the link appearing on
   * hover or focus. The link is a plain `<a href>`, so it loads the page in
   * full. Without a link, the title comes first, the children sit at the
   * bottom, and the card has no link.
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
// theme colors, a smaller title, a readable description, and a link that
// shows on keyboard focus as well as on hover.
const THEMED = cn(
  "bg-surface",
  "[&_h3]:text-base [&_h3]:text-fg [&_h3]:dark:text-fg",
  "[&_p.text-neutral-400]:text-sm [&_p.text-neutral-400]:text-muted",
  "[&_[data-slot=button]]:text-violet-700 [&_[data-slot=button]]:dark:text-violet-300",
  "[&_[data-slot=button]]:focus-visible:outline-2 [&_[data-slot=button]]:focus-visible:outline-violet-500",
  "[&>div:focus-within]:translate-y-0 [&>div:focus-within]:opacity-100",
);

// Without a link: the title first, the children last, no link, and no lift on hover.
const UNLINKED = cn(
  "flex-col-reverse",
  "[&_[data-slot=button]]:hidden",
  "[&>.p-4>:first-child]:translate-y-0!",
);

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
      background={children ? <div className={linked ? "px-4 pt-4" : "px-4 pb-4"}>{children}</div> : null}
      className={cn("col-span-1", THEMED, !linked && UNLINKED, className)}
    />
  );
};

export default BentoCard;
