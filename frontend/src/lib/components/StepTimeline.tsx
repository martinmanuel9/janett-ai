import React, { useId, useRef, useState } from "react";
import { useReducedMotion } from "motion/react";

import { AnimatedListItem } from "@/magicui/animated-list";
import { ACTOR_LABELS, actorBadgeClass } from "@/lib/actors";
import { cn } from "@/lib/utils";

type Evidence = {
  /** What the value is, for example "PDU type". */
  label: string;
  /** The value, shown in the monospace font. */
  value: string;
};

type Step = {
  /** A stable key for the step. The timeline animates only keys it hasn't seen. */
  key: string;
  /** The kind of step. An error card is red. */
  kind: "model" | "tool" | "error";
  /** The plain-language headline. */
  headline: string;
  /** Who acted in this step. A card with an actor shows the actor badge. */
  actor?: "ai" | "code" | "human" | null;
  /** The model's own text, shown as "Agent's reasoning". */
  reasoning?: string | null;
  /** Evidence chips for packets, fields, and values. */
  evidence: Evidence[];
  /** The raw step, shown under **Show raw**. */
  raw?: string | null;
};

type Props = {
  /** The ID used to identify this component in Dash callbacks. */
  id?: string;
  /** Extra CSS classes for the list. */
  className?: string;
  /** The steps, oldest first. */
  steps?: Step[];
  /**
   * The keys whose **Show raw** expander is open. The timeline reads this
   * prop when it mounts, then keeps its own state and writes it back here.
   */
  open_keys?: string[];
  /** Dash-assigned callback that updates props. */
  setProps?: (props: Record<string, unknown>) => void;
};

/**
 * A timeline of agent step cards. Steps that arrive after the timeline mounts
 * enter with Magic UI's animated list item; steps already seen render as they
 * are, so polling never animates a card twice. Reduced motion turns the
 * entrance off.
 */
const StepTimeline = ({ id, className, steps = [], open_keys = [], setProps }: Props) => {
  const reduce = useReducedMotion();
  const [open, setOpen] = useState<Set<string>>(() => new Set(open_keys));
  // Mirrors of the latest open set and steps, so two clicks before a
  // re-render both count and the written-back keys are never stale.
  const openRef = useRef(open);
  const stepsRef = useRef(steps);
  stepsRef.current = steps;

  // Keys present at mount render statically. A key first seen later animates
  // in, and keeps the same wrapper afterward so it never remounts.
  const seen = useRef<Set<string> | null>(null);
  const animated = useRef<Set<string>>(new Set());
  if (seen.current === null) {
    seen.current = new Set(steps.map((step) => step.key));
  }
  for (const step of steps) {
    if (!seen.current.has(step.key)) {
      seen.current.add(step.key);
      animated.current.add(step.key);
    }
  }

  const toggle = (key: string) => {
    // Keep only keys whose steps are still in the timeline.
    const present = new Set(stepsRef.current.map((step) => step.key));
    const next = new Set(Array.from(openRef.current).filter((k) => present.has(k)));
    if (openRef.current.has(key)) {
      next.delete(key);
    } else {
      next.add(key);
    }
    openRef.current = next;
    setOpen(next);
    if (setProps) {
      setProps({ open_keys: Array.from(next) });
    }
  };

  return (
    <ol id={id} className={cn("flex flex-col gap-3", className)}>
      {steps.map((step) => {
        const card = <StepCard step={step} open={open.has(step.key)} onToggle={() => toggle(step.key)} />;
        if (animated.current.has(step.key) && !reduce) {
          return (
            <li key={step.key}>
              <AnimatedListItem>{card}</AnimatedListItem>
            </li>
          );
        }
        return <li key={step.key}>{card}</li>;
      })}
    </ol>
  );
};

type CardProps = { step: Step; open: boolean; onToggle: () => void };

const StepCard = ({ step, open, onToggle }: CardProps) => {
  const error = step.kind === "error";
  const evidence = step.evidence ?? [];
  const rawId = useId();
  return (
    <article
      className={cn(
        "rounded-xl border p-4 shadow-sm",
        error ? "border-red-500/50 bg-red-500/10" : "border-line bg-surface",
      )}
    >
      <header className="flex flex-wrap items-start justify-between gap-2">
        <h3 className={cn("text-sm font-semibold", error ? "text-red-700 dark:text-red-300" : "text-fg")}>
          {step.headline}
        </h3>
        {step.actor ? <span className={actorBadgeClass(step.actor)}>{ACTOR_LABELS[step.actor]}</span> : null}
      </header>
      {step.reasoning ? (
        <div className="mt-3">
          <p className="text-xs font-medium tracking-wide text-muted uppercase">Agent's reasoning</p>
          <p className="mt-1 text-sm whitespace-pre-wrap text-fg">{step.reasoning}</p>
        </div>
      ) : null}
      {evidence.length ? (
        <ul className="mt-3 flex flex-wrap gap-1.5" aria-label="Evidence">
          {evidence.map((item, index) => (
            <li
              key={`${item.label}-${index}`}
              className="inline-flex items-center gap-1 rounded-md border border-line bg-raised px-2 py-0.5 text-xs"
            >
              <span className="text-muted">{item.label}</span>
              <span className="font-mono text-fg">{item.value}</span>
            </li>
          ))}
        </ul>
      ) : null}
      {step.raw ? (
        <div className="mt-3">
          <button
            type="button"
            className="text-xs font-medium text-violet-600 hover:underline dark:text-violet-400"
            aria-expanded={open}
            aria-controls={rawId}
            onClick={onToggle}
          >
            {open ? "Hide raw" : "Show raw"}
          </button>
          {open ? (
            <pre
              id={rawId}
              className="mt-2 max-h-80 overflow-auto rounded-md border border-line bg-bg p-3 font-mono text-xs whitespace-pre-wrap text-fg"
            >
              {step.raw}
            </pre>
          ) : null}
        </div>
      ) : null}
    </article>
  );
};

export default StepTimeline;
