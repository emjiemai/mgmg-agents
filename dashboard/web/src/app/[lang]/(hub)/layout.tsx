import { notFound } from "next/navigation";
import type { ReactNode } from "react";

import { HubProvider } from "@/components/hub-context";
import { CommandPalette } from "@/components/shell/CommandPalette";
import { Inspector } from "@/components/shell/Inspector";
import { Sidebar } from "@/components/shell/Sidebar";
import { TabBar } from "@/components/shell/TabBar";
import { isLang } from "@/lib/i18n";
import { S } from "@/lib/strings";

/** The IT Hub's pages: behind the Hub's password, with the sidebar, the inspector and the live feed. */
export default async function HubLayout({ children, params }: { children: ReactNode; params: Promise<{ lang: string }> }) {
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
