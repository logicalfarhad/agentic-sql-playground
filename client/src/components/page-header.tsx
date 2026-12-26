export const PageHeader = ({ title, children }: { title: string; children: React.ReactNode }) => (
  <div>
    <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
    <p className="mt-1.5 max-w-2xl leading-relaxed text-muted-foreground">{children}</p>
  </div>
);
