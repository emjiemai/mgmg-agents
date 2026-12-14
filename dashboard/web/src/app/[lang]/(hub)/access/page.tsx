import { AccessView } from "@/components/views/AccessView";
import { titleFor, type LangParams } from "@/lib/page-meta";
import { S } from "@/lib/strings";

export function generateMetadata(props: LangParams) {
  return titleFor(S.nav.access, props);
}

export default function Page() {
  return <AccessView />;
}
