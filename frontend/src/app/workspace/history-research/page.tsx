import { notFound } from "next/navigation";

import { HistoryResearch } from "@/components/workspace/history-research";
import { env } from "@/env";

export default function HistoryResearchPage() {
  if (env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true") notFound();
  return <HistoryResearch />;
}
