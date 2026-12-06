import "@fontsource-variable/manrope";
import type { Metadata } from "next";
import { Geist_Mono } from "next/font/google";
import { GlassSpotlight } from "@/components/ui/glass-spotlight";
import { SessionProvider } from "@/lib/session";
import { THEME_SCRIPT } from "@/lib/theme";
import { Scene } from "@/components/ui/scene";
import "./globals.css";

const geistMono = Geist_Mono({ variable: "--font-geist-mono", subsets: ["latin"] });

export const metadata: Metadata = {
  title: "CI/CD Pipeline Stabilizer",
  description: "Detects CI failures, proposes fixes, and opens pull requests after your approval.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    // data-theme is corrected by THEME_SCRIPT before the first paint, hence suppressHydrationWarning.
    <html lang="en" data-theme="dark" className={`${geistMono.variable} h-full antialiased`} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body className="min-h-full">
        <Scene />
        <GlassSpotlight />
        <SessionProvider>{children}</SessionProvider>
      </body>
    </html>
  );
}
