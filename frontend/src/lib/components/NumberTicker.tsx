import React from "react";
import { useReducedMotion } from "motion/react";

import { NumberTicker as MagicNumberTicker } from "@/magicui/number-ticker";
import { cn } from "@/lib/utils";

type Props = {
  /** The ID used to identify this component in Dash callbacks. */
  id?: string;
  /** Extra CSS classes for the outer element. */
  className?: string;
  /** The number to show. `None` shows a dash and doesn't animate. */
  value?: number | null;
  /** Text after the number, for example " %". */
  suffix?: string;
  /** How many decimal places to show. */
  decimals?: number;
  /** Dash-assigned callback that updates props. */
  setProps?: (props: Record<string, unknown>) => void;
};

function format(value: number, decimals: number): string {
  return Intl.NumberFormat("en-US", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  }).format(value);
}

/**
 * A number that counts up to its value with Magic UI's number ticker.
 * Reduced motion shows the value at once.
 */
const NumberTicker = ({ id, className, value = null, suffix = "", decimals = 0 }: Props) => {
  const reduce = useReducedMotion();
  const missing = value === null || value === undefined || Number.isNaN(value);

  let number: React.ReactNode;
  if (missing) {
    number = <span aria-label="No value">—</span>;
  } else if (reduce) {
    number = <span className="tabular-nums">{format(value, decimals)}</span>;
  } else {
    number = (
      <MagicNumberTicker
        value={value}
        decimalPlaces={decimals}
        className="tracking-normal text-inherit dark:text-inherit"
      />
    );
  }

  return (
    <span id={id} className={cn("inline-block tabular-nums", className)}>
      {number}
      {!missing && suffix ? <span className="whitespace-pre">{suffix}</span> : null}
    </span>
  );
};

export default NumberTicker;
