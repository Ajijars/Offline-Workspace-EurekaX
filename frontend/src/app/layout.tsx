import type { Metadata } from 'next';
import './globals.css';
import AppProviders from '@/components/ui/AppProviders';

export const metadata: Metadata = {
  title: 'EurekaX · Enterprise Data Platform',
  description:
    'EurekaX – Offline AI Workbench with RAG, LangGraph Agents, OKF, SQL Editor, Notebooks, and enterprise governance.',
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" data-theme="dark" suppressHydrationWarning>
      <head>
        {/* Anti-flash: apply theme from localStorage before React hydrates */}
        <script
          dangerouslySetInnerHTML={{
            __html: `(function(){try{var t=localStorage.getItem('eureka-theme');if(t==='light'||t==='dark')document.documentElement.setAttribute('data-theme',t);}catch(e){}})();`,
          }}
        />
      </head>
      <body>
        <AppProviders>{children}</AppProviders>
      </body>
    </html>
  );
}
