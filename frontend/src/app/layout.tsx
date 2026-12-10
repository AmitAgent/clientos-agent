import type { Metadata } from "next";

import "./globals.css";

export const metadata: Metadata = {
  title: "ClientOS AI",
  description: "AI-assisted client acquisition and solution-building platform.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body className="font-sans">{children}</body>
    </html>
  );
}
