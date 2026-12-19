"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { FormEvent, useState } from "react";
import { apiRequest, jsonRequestInit } from "@/lib/api";
import { AuthField, AuthShell } from "@/app/auth-components";

type TokenResponse = {
  access_token: string;
  token_type: string;
};

export default function RegisterPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setSubmitting(true);

    try {
      await apiRequest("/auth/register", jsonRequestInit("POST", {
        email,
        password,
        full_name: fullName.trim() || null,
      }));

      const form = new URLSearchParams({ username: email, password });
      const data = await apiRequest<TokenResponse>("/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: form,
      });
      localStorage.setItem("opspilot_token", data.access_token);
      localStorage.setItem("opspilot_email", email);
      router.replace("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to register");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AuthShell title="Create account" subtitle="Start using the operations console">
      <form onSubmit={submit} className="space-y-4">
        <AuthField label="Full name" name="fullName" type="text" value={fullName} onChange={setFullName} autoComplete="name" />
        <AuthField label="Email" name="email" type="email" value={email} onChange={setEmail} autoComplete="email" />
        <AuthField label="Password" name="password" type="password" value={password} onChange={setPassword} autoComplete="new-password" />
        {error && (
          <p role="alert" className="rounded-md border border-red-400/20 bg-red-400/10 px-3 py-2 text-sm text-red-300">
            {error}
          </p>
        )}
        <button
          disabled={submitting}
          className="w-full rounded-md bg-cyan-400 px-4 py-2.5 text-sm font-semibold text-[#091018] transition hover:bg-cyan-300 disabled:opacity-60"
        >
          {submitting ? "Creating account…" : "Create account"}
        </button>
      </form>
      <p className="mt-6 text-center text-sm text-slate-500">
        Already have an account?{" "}
        <Link className="text-cyan-300 hover:text-cyan-200" href="/login">
          Sign in
        </Link>
      </p>
    </AuthShell>
  );
}
