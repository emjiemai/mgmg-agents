"use client";

import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode, type RefObject } from "react";

import { Icon, type IconName } from "./icons";
import { cx } from "./primitives";

/* ------------------------------------------------------------------ segmented control */

export interface Segment<T extends string> {
  value: T;
  label: ReactNode;
  icon?: IconName;
  /** Accessible name when the label is an icon. */
  aria?: string;
}

export function Segmented<T extends string>({
  segments,
  value,
  onChange,
  label,
  className,
  size = "md",
}: {
  segments: Segment<T>[];
  value: T;
  onChange: (value: T) => void;
  label: string;
  className?: string;
  size?: "sm" | "md";
}) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const [thumb, setThumb] = useState<{ left: number; width: number } | null>(null);
  const index = Math.max(0, segments.findIndex((s) => s.value === value));

  useLayoutEffect(() => {
    const measure = () => {
      const el = refs.current[index];
      if (el) setThumb({ left: el.offsetLeft, width: el.offsetWidth });
    };
    measure();
    const ro = new ResizeObserver(measure);
    refs.current.forEach((el) => el && ro.observe(el));
    return () => ro.disconnect();
  }, [index, segments.length]);

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const step = event.key === "ArrowRight" || event.key === "ArrowDown" ? 1 : event.key === "ArrowLeft" || event.key === "ArrowUp" ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const next = (index + step + segments.length) % segments.length;
    onChange(segments[next]!.value);
    refs.current[next]?.focus();
  };

  return (
    <div
      role="radiogroup"
      aria-label={label}
      onKeyDown={onKeyDown}
      className={cx("relative inline-flex rounded-[9px] bg-fill-3 p-0.5", className)}
    >
      {thumb && (
        <span
          aria-hidden
          className="absolute top-0.5 bottom-0.5 rounded-[7px] bg-[var(--segment-thumb)] transition-[left,width] duration-[280ms] ease-hig [box-shadow:var(--shadow-thumb)]"
          style={{ left: thumb.left, width: thumb.width }}
        />
      )}
      {segments.map((segment, i) => {
        const selected = i === index;
        return (
          <button
            key={segment.value}
            ref={(el) => {
              refs.current[i] = el;
            }}
            type="button"
            role="radio"
            aria-checked={selected}
            aria-label={segment.aria}
            tabIndex={selected ? 0 : -1}
            onClick={() => onChange(segment.value)}
            className={cx(
              "touch-target relative z-10 inline-flex flex-1 items-center justify-center gap-1.5 rounded-[7px] px-3 whitespace-nowrap transition-colors",
              size === "sm" ? "h-7 text-subhead" : "h-8 text-subhead",
              selected ? "font-semibold text-label" : "font-medium text-label hover:text-label/80",
            )}
          >
            {segment.icon && <Icon name={segment.icon} size={15} weight={2} />}
            {segment.label}
          </button>
        );
      })}
    </div>
  );
}

/* ------------------------------------------------------------------ radio group keyboard */

/**
 * Roving focus for a group of role="radio" buttons: one tab stop (the checked
 * radio), arrow keys move and select, as WAI-ARIA radio groups expect.
 */
export function useRadioGroup<T extends string>(values: readonly T[], current: T, onChange: (value: T) => void) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  return (value: T) => {
    const i = values.indexOf(value);
    return {
      ref: (el: HTMLButtonElement | null) => {
        refs.current[i] = el;
      },
      role: "radio" as const,
      "aria-checked": value === current,
      tabIndex: value === current ? 0 : -1,
      onClick: () => onChange(value),
      onKeyDown: (event: KeyboardEvent<HTMLButtonElement>) => {
        const step = event.key === "ArrowRight" || event.key === "ArrowDown" ? 1 : event.key === "ArrowLeft" || event.key === "ArrowUp" ? -1 : 0;
        if (!step) return;
        event.preventDefault();
        const next = (i + step + values.length) % values.length;
        onChange(values[next]!);
        refs.current[next]?.focus();
      },
    };
  };
}

/* ------------------------------------------------------------------ search field */

export function SearchField({
  value,
  onChange,
  placeholder,
  label,
  clearLabel,
  inputRef,
  className,
  onKeyDown,
  autoFocus,
  ...aria
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  label: string;
  clearLabel: string;
  inputRef?: RefObject<HTMLInputElement | null>;
  className?: string;
  onKeyDown?: (event: KeyboardEvent<HTMLInputElement>) => void;
  autoFocus?: boolean;
  "aria-controls"?: string;
  "aria-activedescendant"?: string;
  "aria-expanded"?: boolean;
  role?: string;
}) {
  return (
    <label className={cx("relative flex h-9 items-center rounded-[10px] bg-fill-3 px-2.5 focus-within:ring-3 focus-within:ring-blue/40", className)}>
      <span className="sr-only">{label}</span>
      <Icon name="magnifier" size={16} weight={2.2} className="shrink-0 text-label-fill" />
      <input
        ref={inputRef}
        type="search"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={onKeyDown}
        placeholder={placeholder}
        autoFocus={autoFocus}
        autoComplete="off"
        spellCheck={false}
        className="h-full min-w-0 flex-1 bg-transparent px-2 text-body text-label outline-none placeholder:text-label-fill [&::-webkit-search-cancel-button]:hidden"
        {...aria}
      />
      {value && (
        <button
          type="button"
          onClick={() => onChange("")}
          className="relative inline-flex size-5 shrink-0 items-center justify-center rounded-full bg-label-3 text-surface after:absolute after:-inset-3"
          aria-label={clearLabel}
        >
          <Icon name="xmark" size={11} weight={3} />
        </button>
      )}
    </label>
  );
}

/* ------------------------------------------------------------------ dialog focus handling */

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** Trap focus inside `ref` while mounted, close on Escape, and give focus back where it was. */
export function useDialog(ref: RefObject<HTMLElement | null>, onClose: () => void, initial?: RefObject<HTMLElement | null>) {
  const close = useRef(onClose);
  useEffect(() => {
    close.current = onClose;
  }, [onClose]);

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const root = ref.current;
    (initial?.current ?? root?.querySelector<HTMLElement>(FOCUSABLE) ?? root)?.focus();
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        close.current();
        return;
      }
      if (event.key !== "Tab" || !root) return;
      const items = [...root.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((el) => el.offsetParent !== null);
      if (!items.length) return;
      const first = items[0]!;
      const last = items[items.length - 1]!;
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = overflow;
      previous?.focus?.();
    };
  }, [ref, initial]);
}
