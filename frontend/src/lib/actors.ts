/** Who does a stage or step of the method (D30). */
export type Actor = "ai" | "code" | "human" | "data";

export const ACTOR_LABELS: Record<Actor, string> = {
  ai: "AI proposes",
  code: "Code decides",
  human: "You approve",
  data: "Input",
};

const ACTOR_CLASSES: Record<Actor, string> = {
  ai: "border-violet-300 dark:border-violet-500/40 bg-violet-500/10 text-violet-700 dark:text-violet-300",
  code: "border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-300",
  human: "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
  data: "border-line bg-raised text-muted",
};

export function actorBadgeClass(actor: Actor): string {
  return `inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium ${ACTOR_CLASSES[actor]}`;
}
