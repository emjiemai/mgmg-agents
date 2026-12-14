import { OverviewView } from "@/components/views/OverviewView";
import { titleFor, type LangParams } from "@/lib/page-meta";
import { S } from "@/lib/strings";

export function generateMetadata(props: LangParams) {
  return titleFor(S.nav.overview, props);
}

export default function Page() {
  return <OverviewView />;
}
