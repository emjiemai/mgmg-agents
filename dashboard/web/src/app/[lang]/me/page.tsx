import { MeView } from "@/components/me/MeView";
import { DEFAULT_LANG, isLang } from "@/lib/i18n";
import { M } from "@/lib/me";
import { titleFor, type LangParams } from "@/lib/page-meta";

/**
 * A person's own window (2026-12-14), opened from OPS Manager Bot's one-time link (/sahifa → /enter). The page is
 * static and holds no data: it reads /api/me with the session cookie the link set. Never under the Hub's password.
 */
export function generateMetadata(props: LangParams) {
  return titleFor(M.title, props);
}

export default async function Page({ params }: LangParams) {
  const { lang } = await params;
  return <MeView lang={isLang(lang) ? lang : DEFAULT_LANG} />;
}
