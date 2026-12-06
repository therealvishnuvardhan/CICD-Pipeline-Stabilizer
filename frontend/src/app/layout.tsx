import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import { Suspense } from "react";
import { SidebarNav, SidebarNavFallback } from "@/components/sidebar-nav";
import "./globals.css";

const geistSans = Geist({ variable: "--font-geist-sans", subsets: ["latin"] });
const geistMono = Geist_Mono({ variable: "--font-geist-mono", subsets: ["latin"] });

export const metadata: Metadata = {
  title: "CI/CD Pipeline Stabilizer",
  description: "Detects CI failures, proposes fixes, and opens pull requests after your approval.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}>
      <body className="flex min-h-full">
        <aside className="w-56 shrink-0 border-r border-slate-200 p-4 dark:border-slate-800">
          <div className="mb-6 px-3">
            <p className="text-sm font-semibold">Pipeline Stabilizer</p>
            <p className="text-xs text-slate-500">v0.2 · Phase 2</p>
          </div>
          <Suspense fallback={<SidebarNavFallback />}>
            <SidebarNav />
          </Suspense>
        </aside>
        <main className="flex-1 p-8">{children}</main>
      </body>
    </html>
  );
}
