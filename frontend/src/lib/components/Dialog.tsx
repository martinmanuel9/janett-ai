import React from "react";
import { Dialog as Radix } from "radix-ui";
import { Cross2Icon } from "@radix-ui/react-icons";

import { cn } from "@/lib/utils";

type Props = {
  /** The ID used to identify this component in Dash callbacks. */
  id?: string;
  /** Extra CSS classes for the popup's panel. */
  className?: string;
  /** Whether the popup is open. Esc, the close button, and a click outside set it to false. */
  open?: boolean;
  /** The popup's heading, which screen readers announce. */
  title?: string;
  /** One line under the heading. */
  description?: string;
  /** Dash components in the popup's body, which scrolls. */
  children?: React.ReactNode;
  /** Dash components pinned under the body, such as inputs and buttons. */
  footer?: React.ReactNode;
  /**
   * Whether the Left and Right arrow keys report `n_previous` and `n_next`. The keys do nothing while the focus is
   * in a text box or a dropdown, so typing never moves the popup.
   */
  navigable?: boolean;
  /** How many times the Left arrow key asked for the previous item. */
  n_previous?: number;
  /** How many times the Right arrow key asked for the next item. */
  n_next?: number;
  /** Dash-assigned callback that updates props. */
  setProps?: (props: Record<string, unknown>) => void;
};

// Keys typed here belong to the field, not to the popup.
function typing(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) {
    return false;
  }
  if (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)) {
    return true;
  }
  return Boolean(target.closest(".Select, .dash-dropdown, [role='combobox'], [role='listbox']"));
}

/**
 * A popup over the page, built on the Radix dialog: it traps the focus, closes on Esc, and has a heading for screen
 * readers. Its body scrolls, and its footer stays pinned at the bottom. It fills the screen on a phone.
 */
const Dialog = ({
  id,
  className,
  open = false,
  title = "",
  description,
  children,
  footer,
  navigable = false,
  n_previous = 0,
  n_next = 0,
  setProps,
}: Props) => {
  const onKeyDown = (event: React.KeyboardEvent) => {
    if (!navigable || !setProps || typing(event.target) || event.altKey || event.ctrlKey || event.metaKey) {
      return;
    }
    if (event.key === "ArrowLeft") {
      event.preventDefault();
      setProps({ n_previous: n_previous + 1 });
    } else if (event.key === "ArrowRight") {
      event.preventDefault();
      setProps({ n_next: n_next + 1 });
    }
  };
  return (
    <Radix.Root open={open} onOpenChange={(next) => setProps && setProps({ open: next })}>
      <Radix.Portal>
        <Radix.Overlay className="jn-dialog-overlay fixed inset-0 z-50 bg-black/40 backdrop-blur-[2px]" />
        <Radix.Content
          id={id}
          onKeyDown={onKeyDown}
          className={cn(
            "jn-dialog fixed inset-0 z-50 flex flex-col bg-surface text-fg shadow-2xl shadow-black/30",
            "sm:inset-auto sm:top-1/2 sm:left-1/2 sm:max-h-[90vh] sm:w-[min(900px,calc(100vw-2rem))]",
            "sm:-translate-x-1/2 sm:-translate-y-1/2 sm:rounded-2xl sm:border sm:border-line",
            "focus-visible:outline-none",
            className,
          )}
          {...(description ? {} : { "aria-describedby": undefined })}
        >
          <div className="flex items-start justify-between gap-3 border-b border-line px-5 py-4">
            <div className="min-w-0">
              <Radix.Title className="text-base font-semibold text-fg">{title}</Radix.Title>
              {description ? (
                <Radix.Description className="text-xs text-muted">{description}</Radix.Description>
              ) : null}
            </div>
            <Radix.Close
              className={cn(
                "jn-dialog-close rounded-md p-1.5 text-muted transition-colors hover:bg-raised hover:text-fg",
                "focus-visible:outline-2 focus-visible:outline-violet-500",
              )}
              aria-label="Close"
            >
              <Cross2Icon className="size-4" />
            </Radix.Close>
          </div>
          <div className="jn-dialog-body min-h-0 flex-1 overflow-y-auto px-5 py-4">{children}</div>
          {footer ? <div className="jn-dialog-footer border-t border-line px-5 py-4">{footer}</div> : null}
        </Radix.Content>
      </Radix.Portal>
    </Radix.Root>
  );
};

export default Dialog;
