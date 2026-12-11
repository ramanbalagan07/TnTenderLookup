import type { Metadata } from "next";
import "./globals.css";
export const metadata: Metadata = {
  title: "Chitlapakkam Tender Alert",
  description: "Local public procurement monitoring for Chitlapakkam and Tambaram Zone 3.", manifest: "/manifest.webmanifest"
};
export default function RootLayout({ children }: Readonly<{children: React.ReactNode}>) {
  return <html lang="en"><body>{children}</body></html>;
}