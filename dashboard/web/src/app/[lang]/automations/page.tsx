import { AutomationsView } from "@/components/views/AutomationsView";
import { titleFor, type LangParams } from "@/lib/page-meta";
import { S } from "@/lib/strings";

export function generateMetadata(props: LangParams) {
  return titleFor(S.nav.automations, props);
}

export default function Page() {
  return <AutomationsView />;
}
