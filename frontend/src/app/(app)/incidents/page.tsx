import { AnalyzeUrlForm } from "@/components/analyze-url-form";
import { IncidentList } from "@/components/incident-list";
import { PageHeader } from "@/components/ui/page-header";

export default function IncidentsPage() {
  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="Incidents"
        description="Pipeline failures, grouped so a recurring error appears once. Updates live."
      />
      <AnalyzeUrlForm />
      <div data-enter>
        <IncidentList />
      </div>
    </div>
  );
}
