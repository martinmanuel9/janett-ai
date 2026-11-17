import React from "react";

import { BentoGrid as MagicBentoGrid } from "@/magicui/bento-grid";
import { cn } from "@/lib/utils";

type Props = {
  /** The ID used to identify this component in Dash callbacks. */
  id?: string;
  /** Extra CSS classes for the grid, for example column counts. */
  className?: string;
  /** The cards, usually `BentoCard` components. */
  children?: React.ReactNode;
  /** Dash-assigned callback that updates props. */
  setProps?: (props: Record<string, unknown>) => void;
};

/**
 * Magic UI's bento grid. Rows size to their content, and the grid has one
 * column until `className` sets more, for example `md:grid-cols-3`.
 */
const BentoGrid = ({ id, className, children }: Props) => (
  <MagicBentoGrid id={id} className={cn("auto-rows-auto grid-cols-1", className)}>
    {children}
  </MagicBentoGrid>
);

export default BentoGrid;
