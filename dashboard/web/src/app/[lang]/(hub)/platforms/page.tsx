import { PlatformsView } from "@/components/views/PlatformsView";
import { titleFor, type LangParams } from "@/lib/page-meta";
import { S } from "@/lib/strings";

export function generateMetadata(props: LangParams) {
  return titleFor(S.nav.platforms, props);
}

export default function Page() {
  return <PlatformsView />;
}
