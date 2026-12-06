import { SettingsView } from "@/components/settings-view";
import { PageHeader } from "@/components/ui/page-header";

export default function SettingsPage() {
  return (
    <div className="flex flex-col gap-4">
      <PageHeader title="Settings" description="What this server is configured with. Edit .env to change it." />
      <SettingsView />
    </div>
  );
}
