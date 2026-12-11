import { notFound } from "next/navigation";
import type { ReactNode } from "react";

import { HubProvider } from "@/components/hub-context";
import { CommandPalette } from "@/components/shell/CommandPalette";
import { Inspector } from "@/components/shell/Inspector";
import { Sidebar } from "@/components/shell/Sidebar";
import { TabBar } from "@/components/shell/TabBar";
import { isLang, LANGS } from "@/lib/i18n";
import { S } from "@/lib/strings";

/** Every page is built once per language at build time; there is no server rendering. */
export const dynamicParams = false;

export function generateStaticParams() {
  return LANGS.map((lang) => ({ lang }));
}

export default async function LangLayout({ children, params }: { children: ReactNode; params: Promise<{ lang: string }> }) {
  const { lang } = await params;
  if (!isLang(lang)) notFound();
  return (
    <HubProvider lang={lang}>
      <a
        href="#main"
        className="sr-only z-[70] rounded-full bg-tint-fill px-4 py-2 text-subhead font-semibold text-white focus:not-sr-only focus:fixed focus:top-3 focus:left-3"
      >
        {S.skip[lang]}
      </a>
      <Sidebar />
      <main id="main" className="min-h-dvh lg:pl-[264px]">
        {children}
      </main>
      <TabBar />
      <Inspector />
      <CommandPalette />
    </HubProvider>
  );
}
