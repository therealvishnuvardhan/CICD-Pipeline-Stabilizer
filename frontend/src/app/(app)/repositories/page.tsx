import { RepositoryManager } from "@/components/repository-manager";
import { PageHeader } from "@/components/ui/page-header";

export default function RepositoriesPage() {
  return (
    <div className="flex flex-col gap-4">
      <PageHeader title="Repositories" description="Your GitHub repositories. Switch one on to watch its CI." />
      <RepositoryManager />
    </div>
  );
}
