import { AnalyzeUrlForm } from "@/components/analyze-url-form";
import { IncidentList } from "@/components/incident-list";

export default function IncidentsPage() {
  return (
    <div className="flex max-w-5xl flex-col gap-6">
      <div>
        <h1 className="text-2xl font-semibold">Incidents</h1>
        <p className="mt-1 text-sm text-slate-500">
          Pipeline failures, grouped so a recurring error appears once. Updates live.
        </p>
      </div>
      <AnalyzeUrlForm />
      <IncidentList />
    </div>
  );
}
