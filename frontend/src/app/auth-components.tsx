import { ReactNode } from "react";

export function AuthShell({
  title,
  subtitle,
  children,
}: {
  title: string;
  subtitle: string;
  children: ReactNode;
}) {
  return (
    <main className="grid min-h-screen place-items-center bg-[#090b10] px-5 text-slate-100">
      <div className="w-full max-w-md">
        <div className="mb-8 flex items-center justify-center gap-3">
          <div className="grid size-9 place-items-center rounded-md border border-cyan-400/30 bg-cyan-400/10 font-mono text-sm font-bold text-cyan-300">
            OP
          </div>
          <span className="text-lg font-semibold">OpsPilot</span>
        </div>
        <section className="rounded-lg border border-white/8 bg-[#0d1017] p-6 shadow-2xl shadow-black/30 sm:p-8">
          <h1 className="text-xl font-semibold">{title}</h1>
          <p className="mt-1 mb-6 text-sm text-slate-500">{subtitle}</p>
          {children}
        </section>
      </div>
    </main>
  );
}

export function AuthField({
  label,
  name,
  type,
  value,
  onChange,
  autoComplete,
}: {
  label: string;
  name: string;
  type: string;
  value: string;
  onChange: (value: string) => void;
  autoComplete: string;
}) {
  return (
    <label className="block text-sm text-slate-300">
      {label}
      <input
        name={name}
        type={type}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        autoComplete={autoComplete}
        required
        className="mt-2 block w-full rounded-md border border-white/10 bg-[#090b10] px-3 py-2.5 text-slate-100 outline-none transition placeholder:text-slate-600 focus:border-cyan-400/60 focus:ring-2 focus:ring-cyan-400/10"
      />
    </label>
  );
}
