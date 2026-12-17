import { type HTMLAttributes, type ReactNode, useId } from "react";

// One card of the administration page: the title row, what sits at its end, and a tool's content.
// `tone` makes the title row pulse in the colour of the level learning now.
export function AdminCard({ title, end, tone, className, children, ...rest }: {
  title: ReactNode;
  end?: ReactNode;
  tone?: string | null;
} & Omit<HTMLAttributes<HTMLElement>, "title">) {
  const id = useId();
  return (
    <section className={`admin-card${className ? ` ${className}` : ""}`} aria-labelledby={id} {...rest}>
      <header className={`admin-card-header${tone ? ` learning-header-active learning-header-${tone}` : ""}`}>
        <h2 id={id}>{title}</h2>
        {end}
      </header>
      {children}
    </section>
  );
}
