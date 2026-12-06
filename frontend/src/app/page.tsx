import Link from "next/link";
import { DashboardStats } from "@/components/dashboard-stats";
import { IncidentList } from "@/components/incident-list";
import { SystemStatus } from "@/components/system-status";

export default function DashboardPage() {
  return (
    <div className="flex max-w-5xl flex-col gap-6">
      <div>
        <h1 className="text-2xl font-semibold">Dashboard</h1>
        <p className="mt-1 text-sm text-slate-500">Pipeline health across connected repositories.</p>
      </div>
      <SystemStatus />
      <DashboardStats />
      <section className="flex flex-col gap-3">
        <div className="flex items-center">
          <h2 className="text-sm font-semibold">Latest incidents</h2>
          <Link href="/incidents" className="ml-auto text-xs text-sky-600 hover:underline">
            All incidents →
          </Link>
        </div>
        <IncidentList compact limit={5} />
      </section>
    </div>
  );
}
