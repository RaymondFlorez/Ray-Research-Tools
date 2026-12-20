import { useAuthStore } from '../data/auth';

/** Sign-in state in the header. Hidden when the API doesn't require sign-in and the
 * user isn't signed in. */
export function AuthButton() {
  const status = useAuthStore((s) => s.status);
  const user = useAuthStore((s) => s.user);
  const error = useAuthStore((s) => s.error);
  const oidc = useAuthStore((s) => s.oidc);
  const signIn = useAuthStore((s) => s.signIn);
  const signOut = useAuthStore((s) => s.signOut);

  if (status === 'loading' || (status === 'open' && !oidc)) return null;

  if (status === 'signed-in') {
    return (
      <button onClick={() => void signOut()} data-testid="sign-out" title="Sign out">
        {user ?? 'Signed in'} · Sign out
      </button>
    );
  }

  if (!oidc) {
    // Sign-in required, but only operator-issued links are configured.
    return (
      <span className="auth-note" data-testid="auth-required">
        Sign-in link required
      </span>
    );
  }

  return (
    <>
      <button className="primary" onClick={() => void signIn()} data-testid="sign-in">
        Sign in
      </button>
      {status === 'error' && error ? (
        <span className="auth-note error" role="alert" data-testid="auth-error">
          {error}
        </span>
      ) : null}
    </>
  );
}
