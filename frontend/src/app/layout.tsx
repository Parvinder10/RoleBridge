import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "RoleBridge — Evidence-Based Recruitment",
  description: "Deterministic eligibility and evidence-linked recruitment platform.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
