import { ChangesView } from "@/components/views/ChangesView";
import { titleFor, type LangParams } from "@/lib/page-meta";
import { S } from "@/lib/strings";

export function generateMetadata(props: LangParams) {
  return titleFor(S.nav.changes, props);
}

export default function Page() {
  return <ChangesView />;
}
