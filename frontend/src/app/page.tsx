import { SystemStatus } from "@/components/system-status";

const STATS = [
  { label: "Open incidents", value: "–" },
  { label: "Patches awaiting review", value: "–" },
  { label: "Fix PRs opened", value: "–" },
  { label: "Mean time to repair", value: "–" },
];

export default function DashboardPage() {
  return (
    <div className="flex max-w-5xl flex-col gap-6">
      <div>
        <h1 className="text-2xl font-semibold">Dashboard</h1>
        <p className="mt-1 text-sm text-slate-500">Pipeline health across connected repositories.</p>
      </div>
      <SystemStatus />
      <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {STATS.map((s) => (
          <div key={s.label} className="rounded-xl border border-slate-200 p-5 dark:border-slate-800">
            <p className="text-xs text-slate-500">{s.label}</p>
            <p className="mt-2 text-2xl font-semibold">{s.value}</p>
          </div>
        ))}
      </section>
      <p className="text-xs text-slate-500">Incident data appears here from Phase 1.</p>
    </div>
  );
}
