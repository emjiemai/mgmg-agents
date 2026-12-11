"use client";

import Link from "next/link";
import type { ComponentProps, ReactNode } from "react";

import type { Health, Tint } from "@/lib/platforms";
import { S } from "@/lib/strings";
import { useHub } from "../hub-context";
import { Icon, type IconName } from "./icons";

export function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}

export const tintVar = (tint: Tint) => `var(--${tint})`;

/* ------------------------------------------------------------------ icon tile (Settings-style) */

export function IconTile({ icon, tint, size = 28, className }: { icon: IconName; tint: Tint; size?: number; className?: string }) {
  return (
    <span
      aria-hidden
      className={cx("inline-flex shrink-0 items-center justify-center text-white", className)}
      style={{
        width: size,
        height: size,
        borderRadius: size * 0.225,
        background: `linear-gradient(180deg, color-mix(in srgb, ${tintVar(tint)} 88%, white) 0%, ${tintVar(tint)} 100%)`,
        boxShadow: "inset 0 0 0 0.5px rgba(0,0,0,0.08)",
      }}
    >
      <Icon name={icon} size={Math.round(size * 0.62)} weight={size >= 40 ? 1.7 : 2} />
    </span>
  );
}

/* ------------------------------------------------------------------ status */

const DOT: Record<Health | "checking", string> = {
  operational: "var(--green)",
  attention: "var(--orange)",
  offline: "var(--red)",
  planned: "var(--gray)",
  checking: "var(--gray)",
};

const TEXT: Record<Health | "checking", string> = {
  operational: "text-green-text",
  attention: "text-orange-text",
  offline: "text-red-text",
  planned: "text-label-2",
  checking: "text-label-2",
};

export function StatusDot({ health, className }: { health: Health | "checking"; className?: string }) {
  return (
    <span
      aria-hidden
      className={cx("status-dot inline-block size-2 shrink-0 rounded-full", health === "checking" && "anim-breathe", className)}
      style={{
        background: health === "planned" ? "transparent" : DOT[health],
        boxShadow: health === "planned" ? `inset 0 0 0 1.5px ${DOT.planned}` : undefined,
      }}
    />
  );
}

/** Always a word next to the colour — never colour alone. */
/**
 * Deference: "Operational" is the normal state, so it stays in secondary ink and
 * only exceptions take colour. `strong` keeps the colour (the inspector header).
 */
export function StatusBadge({
  health,
  className,
  quiet,
  strong,
}: {
  health: Health | "checking";
  className?: string;
  quiet?: boolean;
  strong?: boolean;
}) {
  const { t } = useHub();
  const muted = quiet || (!strong && health === "operational");
  return (
    <span className={cx("inline-flex items-center gap-1.5 text-subhead whitespace-nowrap", muted ? "text-label-2" : TEXT[health], className)}>
      <StatusDot health={health} />
      {t(S.status[health])}
    </span>
  );
}

/* ------------------------------------------------------------------ inset grouped list */

export function InsetGroup({
  header,
  footer,
  children,
  id,
  className,
  trailing,
  listRole = "list",
}: {
  listRole?: "list" | "radiogroup";
  header?: ReactNode;
  footer?: ReactNode;
  children: ReactNode;
  id?: string;
  className?: string;
  trailing?: ReactNode;
}) {
  return (
    <section id={id} className={cx("scroll-mt-20", className)} aria-label={typeof header === "string" ? header : undefined}>
      {(header || trailing) && (
        <div className="flex items-end justify-between gap-3 px-4 pb-1.5">
          {header && <h2 className="text-footnote font-medium uppercase tracking-[0.04em] text-label-2">{header}</h2>}
          {trailing}
        </div>
      )}
      <ul
        role={listRole}
        aria-label={listRole === "radiogroup" && typeof header === "string" ? header : undefined}
        className="overflow-hidden rounded-group bg-surface shadow-1"
      >
        {children}
      </ul>
      {footer && <p className="px-4 pt-1.5 text-footnote text-label-2">{footer}</p>}
    </section>
  );
}

/** A row is a link (href), a button (onClick) or plain content (neither). */
type RowAction = { href?: string; external?: boolean; onClick?: () => void };

export function Row({
  leading,
  title,
  subtitle,
  trailing,
  chevron,
  inset = 60,
  label,
  ...action
}: {
  leading?: ReactNode;
  title: ReactNode;
  subtitle?: ReactNode;
  trailing?: ReactNode;
  chevron?: boolean;
  /** Where the separator starts (aligns with the title). */
  inset?: number;
  /** Accessible name when the visible title is not enough. */
  label?: string;
} & RowAction) {
  const body = (
    <>
      {leading}
      <span className="min-w-0 flex-1">
        <span className="block truncate text-body text-label">{title}</span>
        {subtitle && <span className="mt-0.5 block text-subhead text-label-2 [overflow-wrap:anywhere]">{subtitle}</span>}
      </span>
      {trailing && <span className="flex shrink-0 items-center gap-2">{trailing}</span>}
      {chevron && <Icon name="chevron-right" size={14} weight={2.4} className="shrink-0 text-label-3" />}
      {action.external && <Icon name="arrow-up-right" size={14} weight={2.2} className="shrink-0 text-label-3" />}
    </>
  );
  const base = "flex w-full min-h-11 items-center gap-3 px-4 py-2.5 text-left";
  const interactive = "pressable hover:bg-fill-4 active:bg-fill-3 focus-visible:-outline-offset-2";
  return (
    <li className="inset-row relative" style={{ ["--inset" as string]: `${leading ? inset : 16}px` }}>
      {action.href ? (
        action.external ? (
          <a className={cx(base, interactive)} href={action.href} target="_blank" rel="noopener noreferrer" aria-label={label}>
            {body}
          </a>
        ) : (
          <Link className={cx(base, interactive)} href={action.href} aria-label={label}>
            {body}
          </Link>
        )
      ) : action.onClick ? (
        <button type="button" className={cx(base, interactive)} onClick={action.onClick} aria-label={label}>
          {body}
        </button>
      ) : (
        <div className={base}>{body}</div>
      )}
    </li>
  );
}

/* ------------------------------------------------------------------ buttons */

type ButtonVariant = "filled" | "tinted" | "plain" | "gray";

const VARIANTS: Record<ButtonVariant, string> = {
  filled: "bg-tint-fill text-white hover:brightness-110",
  tinted: "bg-[color-mix(in_srgb,var(--blue)_14%,transparent)] text-tint hover:bg-[color-mix(in_srgb,var(--blue)_20%,transparent)]",
  plain: "text-tint hover:bg-fill-4",
  gray: "bg-fill-3 text-label hover:bg-fill-2",
};

export function Button({
  variant = "tinted",
  icon,
  className,
  children,
  ...rest
}: ComponentProps<"button"> & { variant?: ButtonVariant; icon?: IconName }) {
  return (
    <button
      type="button"
      className={cx(
        "pressable touch-target inline-flex h-8 items-center justify-center gap-1.5 rounded-full px-3.5 text-subhead font-semibold disabled:pointer-events-none disabled:opacity-40",
        VARIANTS[variant],
        className,
      )}
      {...rest}
    >
      {icon && <Icon name={icon} size={16} weight={2} />}
      {children}
    </button>
  );
}

export function LinkButton({
  variant = "tinted",
  icon,
  className,
  children,
  href,
  external,
}: {
  variant?: ButtonVariant;
  icon?: IconName;
  className?: string;
  children: ReactNode;
  href: string;
  external?: boolean;
}) {
  const cls = cx(
    "pressable touch-target inline-flex h-8 items-center justify-center gap-1.5 rounded-full px-3.5 text-subhead font-semibold",
    VARIANTS[variant],
    className,
  );
  if (external)
    return (
      <a className={cls} href={href} target="_blank" rel="noopener noreferrer">
        {icon && <Icon name={icon} size={16} weight={2} />}
        {children}
      </a>
    );
  return (
    <Link className={cls} href={href}>
      {icon && <Icon name={icon} size={16} weight={2} />}
      {children}
    </Link>
  );
}

export function IconButton({ icon, label, className, ...rest }: ComponentProps<"button"> & { icon: IconName; label: string }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      className={cx(
        "pressable touch-target inline-flex size-8 items-center justify-center rounded-full text-tint hover:bg-fill-3 disabled:opacity-40",
        className,
      )}
      {...rest}
    >
      <Icon name={icon} size={19} weight={2} />
    </button>
  );
}

export function Kbd({ children }: { children: ReactNode }) {
  return (
    <kbd className="inline-flex h-5 min-w-5 items-center justify-center rounded-[5px] bg-fill-3 px-1 font-sans text-caption font-medium text-label-fill">
      {children}
    </kbd>
  );
}

/** A card-like surface for non-list content. */
export function Card({ children, className, ...rest }: ComponentProps<"div">) {
  return (
    <div className={cx("rounded-card bg-surface p-4 shadow-1", className)} {...rest}>
      {children}
    </div>
  );
}
