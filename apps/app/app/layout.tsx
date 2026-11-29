import type { Metadata } from "next";
import { AppQueryProvider } from "@/components/app-query-provider";
import { UnsupportedBrowserNotice } from "@/components/unsupported-browser-notice";
import { WebVitals } from "@/components/web-vitals";
import { THEME_BOOTSTRAP_SCRIPT } from "@/lib/theme";
import { portalMono, portalSans } from "./portal-fonts";
import "./globals.css";
import "./motion.css";

export const metadata: Metadata = {
  title: "AI-Ready Workforce",
  description: "Evidence-based work simulation platform for analyst, strategy, and support hiring",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className={`${portalSans.variable} ${portalMono.variable}`} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_BOOTSTRAP_SCRIPT }} />
      </head>
      <body>
        <UnsupportedBrowserNotice />
        <WebVitals />
        <AppQueryProvider>{children}</AppQueryProvider>
      </body>
    </html>
  );
}
