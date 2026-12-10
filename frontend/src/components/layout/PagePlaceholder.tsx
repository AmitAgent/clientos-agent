import { Construction } from "lucide-react";

interface PagePlaceholderProps {
  title: string;
  description: string;
  arrivesIn: string;
}

export function PagePlaceholder({ title, description, arrivesIn }: PagePlaceholderProps) {
  return (
    <div className="mx-auto max-w-3xl">
      <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
      <p className="mt-1 text-sm text-muted-foreground">{description}</p>
      <div className="mt-8 flex flex-col items-center rounded-lg border border-dashed p-12 text-center">
        <Construction className="mb-3 size-8 text-muted-foreground" aria-hidden />
        <p className="font-medium">Coming soon</p>
        <p className="mt-1 text-sm text-muted-foreground">
          This section is a placeholder. It is built in subphase {arrivesIn}.
        </p>
      </div>
    </div>
  );
}
