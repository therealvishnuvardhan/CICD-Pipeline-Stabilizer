import Link from "next/link";
import { DashboardStats } from "@/components/dashboard-stats";
import { IncidentList } from "@/components/incident-list";
import { SystemStatus } from "@/components/system-status";
import { PageHeader } from "@/components/ui/page-header";

export default function DashboardPage() {
  return (
    <div className="flex flex-col gap-6">
      <PageHeader title="Dashboard" description="Pipeline health across your connected repositories." />
      <DashboardStats />
      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1.7fr)_minmax(0,1fr)]">
        <section data-enter className="flex flex-col gap-3">
          <div className="flex items-center px-1">
            <h2 className="eyebrow">Latest incidents</h2>
            <Link href="/incidents" className="link ml-auto text-xs">
              All incidents →
            </Link>
          </div>
          <IncidentList compact limit={6} />
        </section>
        <div className="flex flex-col gap-3">
          <h2 className="eyebrow px-1">System</h2>
          <SystemStatus />
        </div>
      </div>
    </div>
  );
}
