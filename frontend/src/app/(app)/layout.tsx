import { Suspense } from "react";
import { SessionGate, ShellDock, ShellTopBar } from "@/components/ui/app-shell";

export default function AppLayout({ children }: LayoutProps<"/">) {
  return (
    <div className="mx-auto w-[min(calc(100%-24px),1380px)] pt-3 pb-24 md:w-[min(calc(100%-100px),1380px)] md:pt-6">
      <Suspense fallback={<div className="glass-rail min-h-[60px] rounded-[21px] md:rounded-full" />}>
        <ShellTopBar />
      </Suspense>
      <div className="relative mt-3">
        <Suspense>
          <ShellDock side />
        </Suspense>
        <main className="glass-stage rounded-[28px] md:rounded-[34px]">
          <div className="min-h-[calc(100svh-170px)] px-4 pt-5 pb-12 md:px-[clamp(25px,3.2vw,49px)] md:pt-[clamp(19px,2.15vw,35px)]">
            <SessionGate>{children}</SessionGate>
          </div>
        </main>
        <Suspense>
          <ShellDock />
        </Suspense>
      </div>
    </div>
  );
}
