import { MapView } from "@/components/views/MapView";
import { titleFor, type LangParams } from "@/lib/page-meta";
import { S } from "@/lib/strings";

export function generateMetadata(props: LangParams) {
  return titleFor(S.nav.map, props);
}

export default function Page() {
  return <MapView />;
}
