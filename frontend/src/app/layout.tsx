import type { Metadata } from "next";
import "./fonts.css";
import "./globals.css";
import "./chrome.css";
import { SiteFoot, SiteNav } from "./site-nav";

export const metadata: Metadata = {
  title: "Agent Survivor",
  description:
    "Twelve AI agents play Survivor: private talks, vote promises, puzzles for immunity and a jury of the players they voted out. Every line is a live model call.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body>
        <SiteNav />
        {children}
        <SiteFoot />
      </body>
    </html>
  );
}
