import React, { createRef, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { useReducedMotion } from "motion/react";
import { CheckIcon } from "@radix-ui/react-icons";

import { AnimatedBeam } from "@/magicui/animated-beam";
import { ACTOR_LABELS, actorBadgeClass } from "@/lib/actors";
import { cn } from "@/lib/utils";

type Node = {
  /** The node ID that edges, `active`, `done`, and `selected` refer to. */
  id: string;
  /** The stage name shown on the node. */
  label: string;
  /** Who acts at this stage. */
  actor: "ai" | "code" | "human" | "data";
};

type Props = {
  /** The ID used to identify this component in Dash callbacks. */
  id?: string;
  /** Extra CSS classes for the canvas. */
  className?: string;
  /** The stages, left to right. */
  nodes?: Node[];
  /** Pairs of node IDs, `[from, to]`. */
  edges?: string[][];
  /** The node where the check is now. Edges into it carry an animated beam. */
  active?: string | null;
  /** The nodes that are finished. Each shows a check. */
  done?: string[];
  /** The node the user clicked. Clicking a node sets this prop. */
  selected?: string | null;
  /** Dash-assigned callback that updates props. */
  setProps?: (props: Record<string, unknown>) => void;
};

type Path = { key: string; d: string; lit: boolean };

/**
 * The read-only workflow canvas: stages in a horizontal flow, joined by
 * lines. Magic UI animated beams run on the edges into the active stage.
 * Reduced motion draws those edges in the accent color without a beam.
 */
const WorkflowCanvas = ({
  id,
  className,
  nodes = [],
  edges = [],
  active = null,
  done = [],
  selected = null,
  setProps,
}: Props) => {
  const reduce = useReducedMotion();
  const containerRef = useRef<HTMLDivElement>(null);
  const nodeRefs = useRef<Map<string, RefObject<HTMLButtonElement>>>(new Map());
  const refFor = (nodeId: string) => {
    let ref = nodeRefs.current.get(nodeId);
    if (!ref) {
      ref = createRef<HTMLButtonElement>();
      nodeRefs.current.set(nodeId, ref);
    }
    return ref;
  };

  const doneSet = new Set(done);
  const valid = edges.filter(
    (edge) => edge.length === 2 && nodes.some((n) => n.id === edge[0]) && nodes.some((n) => n.id === edge[1]),
  );
  const beams = reduce ? [] : valid.filter(([, to]) => to === active);

  // Static lines for every edge, drawn from node centers like AnimatedBeam does.
  const [size, setSize] = useState({ width: 0, height: 0 });
  const [paths, setPaths] = useState<Path[]>([]);
  const shape = JSON.stringify([nodes.map((n) => [n.id, n.label]), valid, active]);
  useLayoutEffect(() => {
    const container = containerRef.current;
    if (!container) {
      return undefined;
    }
    const measure = () => {
      const box = container.getBoundingClientRect();
      const center = (nodeId: string) => {
        const el = nodeRefs.current.get(nodeId)?.current;
        if (!el) {
          return null;
        }
        const r = el.getBoundingClientRect();
        return { x: r.left - box.left + r.width / 2, y: r.top - box.top + r.height / 2 };
      };
      const next: Path[] = [];
      for (const [from, to] of valid) {
        const a = center(from);
        const b = center(to);
        if (a && b) {
          next.push({ key: `${from}->${to}`, d: `M ${a.x},${a.y} L ${b.x},${b.y}`, lit: to === active });
        }
      }
      setSize({ width: box.width, height: box.height });
      setPaths(next);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(container);
    return () => observer.disconnect();
    // `shape` covers nodes, edges, and active.
  }, [shape]);

  return (
    <div id={id} className={cn("overflow-x-auto rounded-xl border border-line bg-surface p-4", className)}>
      <div ref={containerRef} className="relative mx-auto flex w-max min-w-full items-center justify-between gap-10">
        <svg
          className="pointer-events-none absolute top-0 left-0"
          width={size.width}
          height={size.height}
          viewBox={`0 0 ${size.width} ${size.height}`}
          fill="none"
          aria-hidden="true"
        >
          {paths.map((path) => (
            <path
              key={path.key}
              d={path.d}
              strokeWidth={2}
              strokeLinecap="round"
              className={path.lit ? "stroke-violet-500" : "stroke-zinc-400/40 dark:stroke-zinc-600/60"}
            />
          ))}
        </svg>
        {nodes.map((node) => {
          const isDone = doneSet.has(node.id);
          const isActive = node.id === active;
          const isSelected = node.id === selected;
          return (
            <button
              key={node.id}
              ref={refFor(node.id)}
              type="button"
              aria-pressed={isSelected}
              aria-current={isActive ? "step" : undefined}
              onClick={() => setProps && setProps({ selected: node.id })}
              className={cn(
                "relative z-10 flex min-w-28 flex-col items-center gap-1.5 rounded-lg border bg-surface px-3 py-2.5 text-center transition-colors",
                "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-violet-500",
                isActive ? "border-violet-500 shadow-[0_0_0_3px_rgb(139_92_246/0.25)]" : "border-line hover:border-zinc-400",
                isSelected && "ring-2 ring-violet-500 ring-offset-2 ring-offset-bg",
              )}
            >
              <span className="flex items-center gap-1 text-sm font-medium text-fg">
                {isDone ? (
                  <CheckIcon className="size-4 text-emerald-600 dark:text-emerald-400" aria-label="Done" />
                ) : null}
                {node.label}
              </span>
              <span className={actorBadgeClass(node.actor)}>{ACTOR_LABELS[node.actor]}</span>
            </button>
          );
        })}
        {beams.map(([from, to]) => (
          <AnimatedBeam
            key={`${from}->${to}`}
            containerRef={containerRef}
            fromRef={refFor(from)}
            toRef={refFor(to)}
            pathOpacity={0}
            pathWidth={3}
            duration={2.5}
            gradientStartColor="#8b5cf6"
            gradientStopColor="#c4b5fd"
          />
        ))}
      </div>
    </div>
  );
};

export default WorkflowCanvas;
