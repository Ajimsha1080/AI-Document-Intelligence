import type { Metadata } from "next";
// Fonts are bundled: the browser never contacts a font CDN
import "@fontsource-variable/inter";
import "@fontsource-variable/noto-sans-arabic";
import "./globals.css";
import { AppProvider } from "@/context/AppContext";

export const metadata: Metadata = {
  title: "DocIntel | Document intelligence for the UAE",
  description:
    "Reads, checks and answers questions about Arabic and English business documents.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" dir="ltr" suppressHydrationWarning>
      <body className="antialiased min-h-screen font-sans bg-[#FAFAFA] text-[#0A0A0A]">
        <AppProvider>{children}</AppProvider>
      </body>
    </html>
  );
}
