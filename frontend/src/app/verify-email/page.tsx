"use client";

import Link from "next/link";
import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";

import { useAuthLanguage } from "@/components/auth/AuthLanguage";
import { AuthShell, ErrorBox, Spinner, authButton, authInput, authLabel } from "@/components/auth/AuthShell";
import { LanguageSelector } from "@/components/auth/LanguageSelector";
import { resendVerificationEmail, verifyEmailToken } from "@/services/authApi";

type VerifyResult = Awaited<ReturnType<typeof verifyEmailToken>>;

// Deduplicate token verification calls across React StrictMode double-mounts so a
// single-use token is never consumed twice on initial page load.
const inflightVerifications = new Map<string, Promise<VerifyResult>>();

function verifyOnce(token: string): Promise<VerifyResult> {
  const existing = inflightVerifications.get(token);
  if (existing) return existing;
  const promise = verifyEmailToken(token);
  inflightVerifications.set(token, promise);
  return promise;
}

function VerifyEmailCard() {
  const searchParams = useSearchParams();
  const token = (searchParams.get("token") ?? "").trim();
  const initialEmail = (searchParams.get("email") ?? "").trim();
  const { copy } = useAuthLanguage();

  const [status, setStatus] = useState<"verifying" | "verified" | "expired" | "invalid" | "no_token">(
    token ? "verifying" : "no_token",
  );
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [verifiedEmail, setVerifiedEmail] = useState<string | null>(null);

  const [resendEmail, setResendEmail] = useState(initialEmail);
  const [resending, setResending] = useState(false);
  const [resendResult, setResendResult] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    if (!token) return;

    let cancelled = false;
    verifyOnce(token).then((res) => {
      if (cancelled) return;
      if (res.verified) {
        setVerifiedEmail(res.email ?? null);
        setStatus("verified");
      } else if (res.errorCode === "VERIFICATION_TOKEN_EXPIRED") {
        setErrorMessage(res.error ?? null);
        setStatus("expired");
      } else {
        setErrorMessage(res.error ?? null);
        setStatus("invalid");
      }
    });

    return () => {
      cancelled = true;
    };
  }, [token]);

  async function handleResend(e: React.FormEvent) {
    e.preventDefault();
    if (!resendEmail.trim() || resending) return;
    setResending(true);
    setResendResult(null);
    const res = await resendVerificationEmail(resendEmail);
    setResending(false);
    setResendResult({
      ok: res.success,
      text: res.success ? copy.verificationResent : res.message,
    });
  }

  return (
    <div className="space-y-6 rounded-2xl bg-white p-6 shadow-lg sm:p-8">
      <LanguageSelector />

      {status === "verifying" && (
        <div className="space-y-4 py-8 text-center" role="status" aria-live="polite">
          <div className="mx-auto h-10 w-10 animate-spin rounded-full border-4 border-sky-200 border-t-sky-700" />
          <h1 className="text-2xl font-extrabold text-slate-900">{copy.verifyingEmail}</h1>
        </div>
      )}

      {status === "verified" && (
        <div className="space-y-6">
          <div role="status" className="rounded-xl border-2 border-emerald-300 bg-emerald-50 p-5 text-emerald-950">
            <h1 className="text-2xl font-extrabold tracking-tight">✓ {copy.emailVerifiedTitle}</h1>
            <p className="mt-2 text-base leading-relaxed">{copy.emailVerifiedBody}</p>
            {verifiedEmail && (
              <p className="mt-2 font-mono text-sm font-semibold text-emerald-900">{verifiedEmail}</p>
            )}
          </div>
          <Link href="/login" className={authButton}>
            {copy.signInNow}
          </Link>
        </div>
      )}

      {(status === "expired" || status === "invalid" || status === "no_token") && (
        <div className="space-y-6">
          <div className="text-center">
            <h1 className="text-2xl font-extrabold tracking-tight text-slate-900">
              {status === "expired"
                ? copy.verificationLinkExpiredTitle
                : status === "invalid"
                ? copy.verificationLinkInvalidTitle
                : copy.verificationMissingTokenTitle}
            </h1>
            {status === "no_token" && (
              <p className="mt-3 text-base text-slate-600">{copy.verificationMissingTokenBody}</p>
            )}
          </div>

          {(status === "expired" || status === "invalid") && (
            <ErrorBox
              message={
                errorMessage ||
                (status === "expired" ? copy.verificationLinkExpiredTitle : copy.verificationLinkInvalidTitle)
              }
              hint={copy.verifyEmailCheckSpam}
            />
          )}

          <form onSubmit={handleResend} className="space-y-4 border-t border-slate-200 pt-5">
            <div>
              <label htmlFor="resend-email" className={authLabel}>
                {copy.email}
              </label>
              <input
                id="resend-email"
                type="email"
                inputMode="email"
                required
                autoComplete="email"
                autoCapitalize="none"
                spellCheck={false}
                value={resendEmail}
                onChange={(e) => setResendEmail(e.target.value)}
                placeholder="name@example.com"
                className={authInput}
              />
            </div>

            {resendResult && (
              <div
                role="status"
                className={`rounded-xl border-2 p-4 text-sm font-semibold ${
                  resendResult.ok
                    ? "border-emerald-300 bg-emerald-50 text-emerald-950"
                    : "border-red-300 bg-red-50 text-red-900"
                }`}
              >
                {resendResult.text}
              </div>
            )}

            <button type="submit" disabled={resending} className={authButton}>
              {resending ? (
                <>
                  <Spinner /> {copy.resendingVerification}
                </>
              ) : (
                copy.requestNewVerificationLink
              )}
            </button>
          </form>

          <div className="border-t border-slate-200 pt-4 text-center">
            <Link href="/login" className="text-base font-semibold text-sky-800 underline hover:text-sky-900">
              {copy.backToSignIn}
            </Link>
          </div>
        </div>
      )}
    </div>
  );
}

export default function VerifyEmailPage() {
  return (
    <AuthShell>
      <Suspense fallback={<LoadingNote />}>
        <VerifyEmailCard />
      </Suspense>
    </AuthShell>
  );
}

function LoadingNote() {
  const { copy } = useAuthLanguage();
  return <p className="text-center text-base text-slate-600">{copy.loading}</p>;
}
