import { Suspense } from "react";
import { LoginCard } from "@/components/login-card";

export const metadata = { title: "Sign in · CI/CD Pipeline Stabilizer" };

export default function LoginPage() {
  return (
    <main className="grid min-h-svh place-items-center p-4">
      <Suspense>
        <LoginCard />
      </Suspense>
    </main>
  );
}
