import React from "react";
import { motion, useReducedMotion } from "motion/react";

import { cn } from "@/lib/utils";

type Step = {
  /** The step's ID, for example "capture". */
  id: string;
  /** The label under the step's number, for example "Capture". */
  label: string;
};

type Props = {
  /** The ID used to identify this component in Dash callbacks. */
  id?: string;
  /** Extra CSS classes for the list. */
  className?: string;
  /** The steps, in order. */
  steps?: Step[];
  /** The ID of the step you're on. Clicking a done step sets it. */
  active?: string | null;
  /** The IDs of the finished steps. They show a check mark and are clickable. */
  done?: string[];
  /** Dash-assigned callback that updates props. */
  setProps?: (props: Record<string, unknown>) => void;
};

/**
 * A horizontal progress stepper in Magic UI's style: zinc surfaces, a violet
 * accent, and a glowing ring on the active step. A done step is a button that
 * sets `active`; the others are plain labels. Reduced motion turns the ring's
 * pulse and the connector fill off.
 */
const Stepper = ({ id, className, steps = [], active = null, done = [], setProps }: Props) => {
  const reduce = useReducedMotion();
  const finished = new Set(done);
  return (
    <ol id={id} className={cn("flex w-full items-start gap-0 overflow-x-auto", className)} aria-label="Progress">
      {steps.map((step, i) => {
        const isActive = step.id === active;
        const isDone = finished.has(step.id) && !isActive;
        const clickable = isDone && Boolean(setProps);
        const marker = (
          <span
            className={cn(
              "relative flex size-8 shrink-0 items-center justify-center rounded-full border text-xs font-semibold transition-colors",
              isActive && "border-violet-500 bg-violet-600 text-white shadow-md shadow-violet-900/30",
              isDone && "border-violet-500/50 bg-violet-500/10 text-violet-700 dark:text-violet-300",
              !isActive && !isDone && "border-line bg-surface text-muted",
            )}
          >
            {isActive && !reduce && (
              <motion.span
                aria-hidden="true"
                className="absolute inset-0 rounded-full ring-2 ring-violet-500/60"
                initial={{ opacity: 0.8, scale: 1 }}
                animate={{ opacity: 0, scale: 1.5 }}
                transition={{ duration: 1.6, repeat: Infinity, ease: "easeOut" }}
              />
            )}
            {isDone ? (
              <svg viewBox="0 0 24 24" className="size-4" fill="none" stroke="currentColor" strokeWidth={2.4}>
                <path d="M5 12.5l4.5 4.5L19 7.5" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            ) : (
              i + 1
            )}
          </span>
        );
        const label = (
          <span
            className={cn(
              "mt-2 text-xs font-medium whitespace-nowrap",
              isActive ? "text-fg" : isDone ? "text-violet-700 dark:text-violet-300" : "text-muted",
            )}
          >
            {step.label}
          </span>
        );
        const connectorDone = finished.has(step.id);
        return (
          <li
            key={step.id}
            className="relative flex min-w-20 flex-1 flex-col items-center"
            aria-current={isActive ? "step" : undefined}
          >
            {i < steps.length - 1 && (
              <span aria-hidden="true" className="absolute top-4 left-[calc(50%+1.25rem)] h-px w-[calc(100%-2.5rem)] bg-line">
                <motion.span
                  className="absolute inset-y-0 left-0 bg-violet-500"
                  initial={false}
                  animate={{ width: connectorDone ? "100%" : "0%" }}
                  transition={reduce ? { duration: 0 } : { duration: 0.4, ease: "easeOut" }}
                />
              </span>
            )}
            {clickable ? (
              <button
                type="button"
                data-step={step.id}
                className="group flex flex-col items-center rounded-lg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-violet-500"
                title={`Go back to ${step.label}`}
                onClick={() => setProps && setProps({ active: step.id })}
              >
                <span className="transition-transform group-hover:scale-105 motion-reduce:transform-none motion-reduce:transition-none">
                  {marker}
                </span>
                {label}
              </button>
            ) : (
              <div className="flex flex-col items-center" data-step={step.id}>
                {marker}
                {label}
              </div>
            )}
          </li>
        );
      })}
    </ol>
  );
};

export default Stepper;
