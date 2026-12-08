import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "TriageDesk",
  description: "Open-source AI first-line support desk.",
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
