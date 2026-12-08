import { MetricsView } from "@/components/metrics-view";
import { PageHeader } from "@/components/ui/page-header";

export default function MetricsPage() {
  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="Metrics"
        description="How often CI fails, how fast it recovers, and how well the agent's fixes hold up."
      />
      <MetricsView />
    </div>
  );
}
