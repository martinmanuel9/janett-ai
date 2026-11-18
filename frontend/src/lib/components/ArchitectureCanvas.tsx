import React, { createRef, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { useReducedMotion } from "motion/react";
import { CheckIcon, Cross2Icon } from "@radix-ui/react-icons";

import { AnimatedBeam } from "@/magicui/animated-beam";
import { cn } from "@/lib/utils";

type Props = {
  /** The ID used to identify this component in Dash callbacks. */
  id?: string;
  /** Extra CSS classes for the canvas. */
  className?: string;
  /** The component the run is in now, such as `rag`. It glows. */
  active?: string | null;
  /** The component the run came from. A beam runs from it to `active`. */
  previous?: string | null;
  /** The components that finished. Each shows a check. */
  done?: string[];
  /** The components whose latest part failed. Each shows a cross. */
  failed?: string[];
  /** A count for each component, with its unit, such as `{"rag": "6 lookups"}`. */
  counts?: Record<string, string>;
  /** The component the user selected. Selecting it again sets this prop to null. */
  selected?: string | null;
  /** Dash-assigned callback that updates props. */
  setProps?: (props: Record<string, unknown>) => void;
};

// The names in requirements/architecture.png. They match COMPONENT_LABELS in janett_ai.core.agent.components.
const LABELS: Record<string, string> = {
  monitoring: "Monitoring",
  rag: "RAG Knowledge",
  bau: "Behavioral Analysis Unit (BAU)",
  planning: "Planning",
  policies: "Policies",
  execution: "Execution",
};

const OBSERVER = ["monitoring", "rag", "bau"];
const CONTROLLER = ["planning", "policies", "execution"];

// The JANETT Module's services, top to bottom. janett-ai builds only the two packet services.
const SERVICES = [
  { name: "Data Management Service", built: false },
  { name: "Data Logger Service", built: false },
  { name: "Communication Network Packet Analysis", built: true },
  { name: "Compliance Checker Services for Communication Protocols", built: true },
  { name: "Event Alert Service", built: false },
  { name: "Inter Protocol Transformation Service", built: false },
];

// Each component keeps its color from the diagram. The dark tints are opaque, so no line shows through a node.
const TONES: Record<string, string> = {
  monitoring: "border-purple-400 bg-purple-50 dark:border-purple-400/60 dark:bg-[color-mix(in_oklab,var(--color-purple-500)_16%,var(--color-zinc-900))]",
  rag: "border-rose-400 bg-rose-50 dark:border-rose-400/60 dark:bg-[color-mix(in_oklab,var(--color-rose-500)_16%,var(--color-zinc-900))]",
  bau: "border-amber-400 bg-amber-50 dark:border-amber-400/60 dark:bg-[color-mix(in_oklab,var(--color-amber-500)_16%,var(--color-zinc-900))]",
  planning: "border-emerald-500 bg-emerald-50 dark:border-emerald-400/60 dark:bg-[color-mix(in_oklab,var(--color-emerald-500)_16%,var(--color-zinc-900))]",
  policies: "border-zinc-400 bg-white dark:border-zinc-500 dark:bg-zinc-900",
  execution: "border-sky-400 bg-sky-50 dark:border-sky-400/60 dark:bg-[color-mix(in_oklab,var(--color-sky-500)_16%,var(--color-zinc-900))]",
};

type Box = { left: number; top: number; right: number; bottom: number; cx: number; cy: number };
type Layout = { width: number; height: number; boxes: Record<string, Box> };

const ARROW = "stroke-zinc-500 dark:stroke-zinc-400";
const ARROW_HEAD = "fill-zinc-500 dark:fill-zinc-400";
const BLOCK = "fill-zinc-300 stroke-zinc-500 dark:fill-zinc-600 dark:stroke-zinc-400";

/** The outline of a wide arrow from (x1, y1) to (x2, y2), like the diagram's grey arrows; `both` heads both ends. */
function blockArrow(x1: number, y1: number, x2: number, y2: number, both = false): string {
  const length = Math.hypot(x2 - x1, y2 - y1);
  if (length < 30) {
    return "";
  }
  const [ux, uy] = [(x2 - x1) / length, (y2 - y1) / length];
  const at = (t: number, w: number) => `${x1 + ux * t - uy * w},${y1 + uy * t + ux * w}`;
  const [shaft, head, tip] = [5, 12, 14];
  const end = [at(length - tip, shaft), at(length - tip, head), at(length, 0), at(length - tip, -head), at(length - tip, -shaft)];
  const start = both ? [at(tip, -shaft), at(tip, -head), at(0, 0), at(tip, head), at(tip, shaft)] : [at(0, -shaft), at(0, shaft)];
  return [...start, ...end].join(" ");
}

/** How far a beam between two components bends: a skip along a row arcs over the middle, as the diagram's loops do. */
function curvatureOf(from: string, to: string): number {
  for (const row of [OBSERVER, CONTROLLER]) {
    const [a, b] = [row.indexOf(from), row.indexOf(to)];
    if (a >= 0 && b >= 0 && Math.abs(a - b) === 2) {
      return a < b ? 80 : -80;
    }
  }
  return 0;
}

/**
 * The AI Enabler architecture, drawn as requirements/architecture.png draws it: the JANETT Module's services on the
 * left, and the AI Enabler's dashed Observer and Controller boxes on the right. During a run the active component
 * glows, and a Magic UI animated beam runs to it from the component the run came from. Reduced motion draws that
 * path as a still line. Each component is a toggle button; selecting it sets `selected`.
 */
const ArchitectureCanvas = ({
  id,
  className,
  active = null,
  previous = null,
  done = [],
  failed = [],
  counts = {},
  selected = null,
  setProps,
}: Props) => {
  const reduce = useReducedMotion();
  const containerRef = useRef<HTMLDivElement>(null);
  const refs = useRef<Map<string, RefObject<HTMLDivElement>>>(new Map());
  const refFor = (key: string) => {
    let ref = refs.current.get(key);
    if (!ref) {
      ref = createRef<HTMLDivElement>();
      refs.current.set(key, ref);
    }
    return ref;
  };

  const [layout, setLayout] = useState<Layout>({ width: 0, height: 0, boxes: {} });
  const shape = JSON.stringify([active, previous, done, failed, counts, selected]);
  useLayoutEffect(() => {
    const container = containerRef.current;
    if (!container) {
      return undefined;
    }
    const measure = () => {
      const frame = container.getBoundingClientRect();
      const boxes: Record<string, Box> = {};
      refs.current.forEach((ref, key) => {
        const el = ref.current;
        if (el) {
          const r = el.getBoundingClientRect();
          const [left, top] = [r.left - frame.left, r.top - frame.top];
          boxes[key] = {
            left,
            top,
            right: left + r.width,
            bottom: top + r.height,
            cx: left + r.width / 2,
            cy: top + r.height / 2,
          };
        }
      });
      setLayout({ width: frame.width, height: frame.height, boxes });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(container);
    document.fonts?.ready.then(measure).catch(() => undefined);
    return () => observer.disconnect();
    // `shape` covers every prop that can change a node's size.
  }, [shape]);

  const doneSet = new Set(done);
  const failedSet = new Set(failed);
  const beamFrom = previous && active && previous !== active && LABELS[previous] && LABELS[active] ? previous : null;

  const node = (key: string) => {
    const label = LABELS[key];
    const isActive = key === active;
    const isFailed = !isActive && failedSet.has(key);
    const isDone = !isActive && !isFailed && doneSet.has(key);
    const count = counts[key];
    const status = isActive ? "active" : isFailed ? "failed" : isDone ? "done" : null;
    const name = [label, key === "bau" ? "Policy check" : null, count, status].filter(Boolean).join(", ");
    return (
      <div key={key} ref={refFor(key)} className="relative z-40 flex">
        <button
          type="button"
          aria-label={name}
          aria-pressed={key === selected}
          aria-current={isActive ? "step" : undefined}
          onClick={() => setProps && setProps({ selected: key === selected ? null : key })}
          className={cn(
            "flex min-h-[5.75rem] w-full flex-col items-center justify-center gap-1 rounded-xl border-2 px-3 py-2.5",
            "text-center shadow-sm transition-[box-shadow,border-color] duration-300",
            "hover:shadow-md focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-violet-500",
            TONES[key],
            isActive && "border-violet-500 shadow-[0_0_0_4px_rgb(139_92_246/0.25),0_0_28px_rgb(139_92_246/0.45)] dark:border-violet-400",
            isFailed && "border-red-500 dark:border-red-400",
            key === selected && "ring-2 ring-violet-500 ring-offset-2 ring-offset-surface",
          )}
        >
          <span className="flex items-center gap-1.5 text-sm leading-snug font-semibold text-fg">
            {isActive ? (
              <span className="relative flex size-2.5 shrink-0" aria-hidden="true">
                <span className="absolute inline-flex size-full rounded-full bg-violet-400 opacity-75 motion-safe:animate-ping" />
                <span className="relative inline-flex size-2.5 rounded-full bg-violet-500" />
              </span>
            ) : null}
            {isDone ? <CheckIcon className="size-4 shrink-0 text-emerald-600 dark:text-emerald-400" aria-hidden="true" /> : null}
            {isFailed ? <Cross2Icon className="size-4 shrink-0 text-red-600 dark:text-red-400" aria-hidden="true" /> : null}
            {label}
          </span>
          {key === "bau" ? (
            <span className="rounded-full border border-amber-500/50 bg-white/70 px-2 py-0.5 text-[11px] font-medium text-amber-800 dark:bg-amber-500/10 dark:text-amber-300">
              Policy check
            </span>
          ) : null}
          {count ? <span className="font-mono text-xs text-muted">{count}</span> : null}
        </button>
      </div>
    );
  };

  const group = (title: string, keys: string[], labelAt: "top" | "bottom") => (
    <div
      ref={refFor(title)}
      role="group"
      aria-label={title}
      className="relative rounded-xl border-2 border-dashed border-zinc-400 bg-zinc-50/80 px-8 py-12 dark:border-zinc-600 dark:bg-zinc-800/30"
    >
      <span
        className={cn("absolute right-4 text-sm font-bold text-fg", labelAt === "top" ? "top-2" : "bottom-2")}
        aria-hidden="true"
      >
        {title}
      </span>
      <div className="grid grid-cols-3 items-center gap-14">{keys.map(node)}</div>
    </div>
  );

  // Static lines, from measured boxes: each row's two arrows out of the middle, its forward loop over the top and
  // its return loop under the bottom, the two-way link between the boxes, and the JANETT Module's two wide arrows.
  const b = layout.boxes;
  const lines: string[] = [];
  const blocks: string[] = [];
  const row = (box: string, [first, middle, last]: string[]) => {
    const [f, m, l, outer] = [b[first], b[middle], b[last], b[box]];
    if (!f || !m || !l || !outer) {
      return;
    }
    lines.push(`M ${m.left},${m.cy} H ${f.right + 1}`, `M ${m.right},${m.cy} H ${l.left - 1}`);
    const [top, bottom] = [outer.top + 20, outer.bottom - 20];
    lines.push(`M ${f.cx},${f.top} V ${top} H ${l.cx} V ${l.top - 1}`);
    lines.push(`M ${l.cx},${l.bottom} V ${bottom} H ${f.cx} V ${f.bottom + 1}`);
  };
  row("Observer", OBSERVER);
  row("Controller", CONTROLLER);
  if (b.Observer && b.Controller && b.rag) {
    blocks.push(blockArrow(b.rag.cx, b.Observer.bottom + 4, b.rag.cx, b.Controller.top - 4, true));
  }
  if (b.janett && b.Observer && b.monitoring) {
    blocks.push(blockArrow(b.janett.right + 8, b.monitoring.cy, b.Observer.left - 8, b.monitoring.cy));
  }
  if (b.janett && b.Controller && b.planning) {
    blocks.push(blockArrow(b.Controller.left - 8, b.planning.cy, b.janett.right + 8, b.planning.cy));
  }

  // Reduced motion draws the beam's path as a still line, under the nodes.
  let still: string | null = null;
  if (reduce && beamFrom && active && b[beamFrom] && b[active]) {
    const [s, e] = [b[beamFrom], b[active]];
    still = `M ${s.cx},${s.cy} Q ${(s.cx + e.cx) / 2},${s.cy - curvatureOf(beamFrom, active)} ${e.cx},${e.cy}`;
  }
  const marker = `${(id || "architecture").replace(/[^\w-]/g, "")}-arrow`;

  return (
    <div id={id} className={cn("overflow-x-auto", className)}>
      <div ref={containerRef} className="relative grid min-w-[57rem] grid-cols-[14rem_minmax(0,1fr)] gap-x-16 gap-y-3 py-1">
        <p className="text-center text-base font-bold text-fg">JANETT Module</p>
        <p className="text-center text-base font-bold text-fg">AI Enabler</p>
        <div
          ref={refFor("janett")}
          role="group"
          aria-label="JANETT Module"
          className="relative flex flex-col justify-between gap-3 rounded-xl border-2 border-zinc-500 bg-amber-50/70 p-3 dark:border-zinc-500 dark:bg-zinc-800/40"
        >
          {SERVICES.map((service) => (
            <div
              key={service.name}
              className={cn(
                "flex min-h-14 flex-col items-center justify-center gap-1 rounded-lg border px-3 py-2 text-center text-xs leading-snug font-medium",
                service.built
                  ? "border-zinc-400 bg-zinc-100 text-fg dark:border-zinc-500 dark:bg-zinc-800"
                  : "border-dashed border-zinc-300 bg-zinc-50 text-zinc-400 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-500",
              )}
            >
              <span>{service.name}</span>
              {service.built ? null : (
                <span className="rounded-full border border-zinc-300 px-1.5 text-[10px] font-semibold tracking-wide text-zinc-500 uppercase dark:border-zinc-600 dark:text-zinc-400">
                  Not built
                </span>
              )}
            </div>
          ))}
        </div>
        <div className="flex flex-col gap-16">
          {group("Observer", OBSERVER, "top")}
          {group("Controller", CONTROLLER, "bottom")}
        </div>
        <svg
          className="pointer-events-none absolute top-0 left-0 z-20"
          width={layout.width}
          height={layout.height}
          viewBox={`0 0 ${layout.width} ${layout.height}`}
          fill="none"
          aria-hidden="true"
        >
          <defs>
            <marker id={marker} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" markerUnits="userSpaceOnUse" orient="auto-start-reverse">
              <path d="M 0 0 L 10 5 L 0 10 z" className={ARROW_HEAD} />
            </marker>
          </defs>
          {lines.map((d) => (
            <path key={d} d={d} strokeWidth={1.75} strokeLinejoin="round" className={ARROW} markerEnd={`url(#${marker})`} />
          ))}
          {blocks.filter(Boolean).map((points) => (
            <polygon key={points} points={points} strokeWidth={1.25} strokeLinejoin="round" className={BLOCK} />
          ))}
        </svg>
        {still ? (
          <svg
            className="pointer-events-none absolute top-0 left-0 z-30"
            width={layout.width}
            height={layout.height}
            aria-hidden="true"
          >
            <path d={still} strokeWidth={3} strokeLinecap="round" className="stroke-violet-500/70" fill="none" />
          </svg>
        ) : null}
        {!reduce && beamFrom && active ? (
          <AnimatedBeam
            key={`${beamFrom}->${active}`}
            className="z-30"
            containerRef={containerRef}
            fromRef={refFor(beamFrom)}
            toRef={refFor(active)}
            curvature={curvatureOf(beamFrom, active)}
            reverse={(b[active]?.cx ?? 0) < (b[beamFrom]?.cx ?? 0)}
            pathOpacity={0}
            pathWidth={3}
            duration={2.5}
            gradientStartColor="#8b5cf6"
            gradientStopColor="#c4b5fd"
          />
        ) : null}
      </div>
    </div>
  );
};

export default ArchitectureCanvas;
