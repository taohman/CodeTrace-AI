import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "AI Codebase Understanding Agent",
  description:
    "Autonomous AI Agent for Software Architecture Analysis, Frontend-Backend-Database Flow Tracing, and Change Impact Analysis",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="vi" className="dark">
      <body className="antialiased h-screen overflow-hidden">{children}</body>
    </html>
  );
}
