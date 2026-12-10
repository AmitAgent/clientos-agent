import { redirect } from "next/navigation";

import { LoginForm } from "@/components/auth/LoginForm";
import { getSessionUser } from "@/lib/session";

function safeNext(value?: string): string {
  const ok = value && value.startsWith("/") && !value.startsWith("//") && !value.startsWith("/\\");
  return ok ? value : "/";
}

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ next?: string }>;
}) {
  const target = safeNext((await searchParams).next);
  if (await getSessionUser()) redirect(target);

  return (
    <main className="flex min-h-screen items-center justify-center p-4">
      <div className="w-full max-w-sm space-y-6">
        <div className="space-y-1 text-center">
          <h1 className="text-2xl font-semibold">ClientOS AI</h1>
          <p className="text-sm text-muted-foreground">Sign in to continue</p>
        </div>
        <LoginForm next={target} />
      </div>
    </main>
  );
}
