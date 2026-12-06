import { PageTransition } from "@/components/ui/app-shell";

// A template re-mounts on every navigation, so the entrance animation replays per page.
export default function Template({ children }: { children: React.ReactNode }) {
  return <PageTransition>{children}</PageTransition>;
}
