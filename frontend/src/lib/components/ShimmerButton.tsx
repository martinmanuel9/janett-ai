import React from "react";
import { useReducedMotion } from "motion/react";

import { ShimmerButton as MagicShimmerButton } from "@/magicui/shimmer-button";
import { cn } from "@/lib/utils";

type Props = {
  /** The ID used to identify this component in Dash callbacks. */
  id?: string;
  /** Extra CSS classes for the button. */
  className?: string;
  /** The button label. */
  children?: React.ReactNode;
  /** How many times the button was clicked. */
  n_clicks?: number;
  /** Whether the button is turned off. */
  disabled?: boolean;
  /** Dash-assigned callback that updates props. */
  setProps?: (props: Record<string, unknown>) => void;
};

/**
 * The primary action button, Magic UI's shimmer button in the accent color.
 * Reduced motion and the disabled state stop the shimmer.
 */
const ShimmerButton = ({ id, className, children, n_clicks = 0, disabled = false, setProps }: Props) => {
  const reduce = useReducedMotion();
  const still = reduce || disabled;
  return (
    <MagicShimmerButton
      id={id}
      type="button"
      disabled={disabled}
      borderRadius="0.75rem"
      background="#7c3aed"
      shimmerColor={still ? "transparent" : "#ddd6fe"}
      className={cn(
        "px-5 py-2.5 text-sm font-semibold disabled:cursor-not-allowed disabled:opacity-50",
        still && "[&_.animate-shimmer-slide]:animate-none [&_.animate-spin-around]:animate-none",
        className,
      )}
      onClick={() => {
        if (!disabled && setProps) {
          setProps({ n_clicks: n_clicks + 1 });
        }
      }}
    >
      {children}
    </MagicShimmerButton>
  );
};

export default ShimmerButton;
