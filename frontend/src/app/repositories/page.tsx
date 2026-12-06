import { RepositoryManager } from "@/components/repository-manager";

export default function RepositoriesPage() {
  return (
    <div className="flex max-w-5xl flex-col gap-6">
      <div>
        <h1 className="text-2xl font-semibold">Repositories</h1>
        <p className="mt-1 text-sm text-slate-500">Repositories whose CI pipelines the stabilizer watches.</p>
      </div>
      <RepositoryManager />
    </div>
  );
}
