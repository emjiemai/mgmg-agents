import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";

import "./globals.css";

export const metadata: Metadata = {
  title: { default: "EMJIEM Hub", template: "%s · EMJIEM Hub" },
  description: "One place for every platform the ЭМЖИЕМ group runs — state, connections, automations and access.",
  robots: { index: false, follow: false },
  appleWebApp: { capable: true, title: "EMJIEM Hub", statusBarStyle: "default" },
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f2f2f7" },
    { media: "(prefers-color-scheme: dark)", color: "#000000" },
  ],
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
};

/**
 * Runs before first paint: the page language comes from the address (/uz, /en, /ru) and the
 * appearance from the visitor's saved choice, so static pages never flash the wrong theme.
 */
const BOOT = `(function(){try{var d=document.documentElement;var m=/^\\/(uz|en|ru)(\\/|$)/.exec(location.pathname);if(m){d.lang=m[1]==="uz"?"uz-Cyrl":m[1];}var t=/(?:^|; )hub_theme=(light|dark|system)/.exec(document.cookie);if(t){d.setAttribute("data-theme",t[1]);}}catch(e){}})();`;

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="uz-Cyrl" data-theme="system" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: BOOT }} />
      </head>
      <body>{children}</body>
    </html>
  );
}
