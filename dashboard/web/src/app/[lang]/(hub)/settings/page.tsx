import { SettingsView } from "@/components/views/SettingsView";
import { titleFor, type LangParams } from "@/lib/page-meta";
import { S } from "@/lib/strings";

export function generateMetadata(props: LangParams) {
  return titleFor(S.nav.settings, props);
}

export default function Page() {
  return <SettingsView />;
}
