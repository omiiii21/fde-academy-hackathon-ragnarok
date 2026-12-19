import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "LaneSure Claims Desk · Mirror AI",
  description: "Role-aware motor insurance claims assistant backed by LaneSure RAG & SQLite",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="dark">
      <body className="antialiased selection:bg-emerald-400/30 selection:text-emerald-100">
        {children}
      </body>
    </html>
  );
}
