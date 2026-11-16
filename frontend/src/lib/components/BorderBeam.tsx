import React from "react";
import { useReducedMotion } from "motion/react";

import { BorderBeam as MagicBorderBeam } from "@/magicui/border-beam";
import { cn } from "@/lib/utils";

type Props = {
  /** The ID used to identify this component in Dash callbacks. */
  id?: string;
  /** Extra CSS classes for the wrapper. */
  className?: string;
  /** The content inside the border. */
  children?: React.ReactNode;
  /** Whether the beam runs around the border. */
  active?: boolean;
  /** Dash-assigned callback that updates props. */
  setProps?: (props: Record<string, unknown>) => void;
};

/**
 * A rounded box whose border shows Magic UI's moving beam while `active` is
 * true. Reduced motion shows a static accent border instead.
 */
const BorderBeam = ({ id, className, children, active = false }: Props) => {
  const reduce = useReducedMotion();
  return (
    <div
      id={id}
      className={cn(
        "relative rounded-xl border border-line bg-surface",
        active && reduce && "border-accent",
        className,
      )}
    >
      {children}
      {active && !reduce ? (
        <MagicBorderBeam size={80} duration={6} borderWidth={1.5} colorFrom="#8b5cf6" colorTo="#c4b5fd" />
      ) : null}
    </div>
  );
};

export default BorderBeam;
