/** Shared browser authentication gate for the standalone MES client apps. */

import axios, { type AxiosError } from "axios";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import {
  AUTH_EXPIRED_EVENT,
  refreshAuthToken,
  tokenStorage,
  type TokenResponse,
} from "./ClientAuthCore";

interface UserRead {
  username: string;
}

interface ApiError {
  error?: {
    message?: string;
  };
}

function errorMessage(error: unknown): string {
  const response = (error as AxiosError<ApiError>).response?.data;
  return response?.error?.message ?? "Request failed";
}

interface AuthGateProps {
  children: ReactNode;
}

async function fetchCurrentUser(): Promise<UserRead> {
  const accessToken = tokenStorage.getToken();
  const headers = accessToken ? { Authorization: `Bearer ${accessToken}` } : {};

  try {
    const { data } = await axios.get<{ data: UserRead }>("/api/v1/auth/me", { headers });
    return data.data;
  } catch (error) {
    if (
      (error as AxiosError).response?.status !== 401 ||
      !tokenStorage.getRefresh()
    ) {
      throw error;
    }

    const refreshedToken = await refreshAuthToken();
    const { data } = await axios.get<{ data: UserRead }>("/api/v1/auth/me", {
      headers: { Authorization: `Bearer ${refreshedToken}` },
    });
    return data.data;
  }
}

export function AuthGate({ children }: AuthGateProps) {
  const [authMode, setAuthMode] = useState("none");
  const [isLoading, setIsLoading] = useState(true);
  const [currentUser, setCurrentUser] = useState<UserRead | null>(null);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [loginError, setLoginError] = useState<string | null>(null);
  const [startupError, setStartupError] = useState<string | null>(null);
  const [isSigningIn, setIsSigningIn] = useState(false);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let active = true;

    const onAuthExpired = () => setCurrentUser(null);
    window.addEventListener(AUTH_EXPIRED_EVENT, onAuthExpired);

    async function initialize() {
      try {
        const { data } = await axios.get<{ auth_mode?: string }>("/health");
        const mode = data.auth_mode ?? "none";
        if (!active) return;
        setAuthMode(mode);

        if (mode !== "none" && (tokenStorage.getToken() || tokenStorage.getRefresh())) {
          try {
            const user = await fetchCurrentUser();
            if (active) setCurrentUser(user);
          } catch {
            if (active) setCurrentUser(null);
          }
        } else if (active) {
          setCurrentUser(null);
        }
      } catch {
        if (active) setStartupError("Unable to reach the MES server. Check the connection and retry.");
      } finally {
        if (active) setIsLoading(false);
      }
    }

    void initialize();
    return () => {
      active = false;
      window.removeEventListener(AUTH_EXPIRED_EVENT, onAuthExpired);
    };
  }, [retry]);

  async function handleLogin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setLoginError(null);
    setIsSigningIn(true);

    try {
      const { data: tokens } = await axios.post<TokenResponse>(
        "/api/v1/auth/local/login",
        { username, password },
      );
      tokenStorage.setTokens(tokens.access_token, tokens.refresh_token);
      setCurrentUser(await fetchCurrentUser());
      setPassword("");
    } catch (error) {
      setLoginError(errorMessage(error));
    } finally {
      setIsSigningIn(false);
    }
  }

  function logout() {
    tokenStorage.clear();
    setCurrentUser(null);
    setPassword("");
  }

  if (isLoading) {
    return <CenteredMessage>Connecting to MES…</CenteredMessage>;
  }

  if (startupError) {
    return (
      <CenteredMessage>
        <p>{startupError}</p>
        <button
          onClick={() => {
            setStartupError(null);
            setIsLoading(true);
            setRetry((current) => current + 1);
          }}
          style={buttonStyle}
        >
          Retry
        </button>
      </CenteredMessage>
    );
  }

  if (authMode !== "none" && !currentUser) {
    return (
      <div style={pageStyle}>
        <form onSubmit={handleLogin} style={cardStyle}>
          <h1 style={{ margin: "0 0 6px", fontSize: 24 }}>MES AI</h1>
          <p style={{ margin: "0 0 24px", color: "#64748b" }}>
            Sign in to continue
          </p>
          {authMode === "local" ? (
            <>
              <label style={labelStyle} htmlFor="mes-username">Username</label>
              <input
                id="mes-username"
                autoComplete="username"
                autoFocus
                required
                value={username}
                onChange={(event) => setUsername(event.target.value)}
                style={inputStyle}
              />
              <label style={labelStyle} htmlFor="mes-password">Password</label>
              <input
                id="mes-password"
                type="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                style={inputStyle}
              />
              {loginError && <p role="alert" style={errorStyle}>{loginError}</p>}
              <button type="submit" disabled={isSigningIn} style={buttonStyle}>
                {isSigningIn ? "Signing in…" : "Sign in"}
              </button>
            </>
          ) : (
            <p role="alert" style={errorStyle}>
              This client does not start OIDC sign-in. Authenticate in a client
              with OIDC support, then reopen this client.
            </p>
          )}
        </form>
      </div>
    );
  }

  if (authMode === "none") return <>{children}</>;

  return (
    <>
      <div style={sessionBarStyle}>
        <span>Signed in as {currentUser?.username}</span>
        <button onClick={logout} style={logoutButtonStyle}>Sign out</button>
      </div>
      {children}
    </>
  );
}

function CenteredMessage({ children }: { children: ReactNode }) {
  return (
    <div style={pageStyle}>
      <div style={cardStyle}>{children}</div>
    </div>
  );
}

const pageStyle = {
  minHeight: "100vh",
  display: "flex",
  alignItems: "center",
  justifyContent: "center",
  background: "#f1f5f9",
  color: "#0f172a",
  fontFamily: "system-ui, sans-serif",
};

const cardStyle = {
  boxSizing: "border-box" as const,
  width: "min(100% - 32px, 380px)",
  padding: 32,
  border: "1px solid #e2e8f0",
  borderRadius: 12,
  background: "white",
  boxShadow: "0 10px 24px rgb(15 23 42 / 8%)",
};

const labelStyle = {
  display: "block",
  margin: "14px 0 6px",
  fontSize: 14,
  fontWeight: 600,
};

const inputStyle = {
  boxSizing: "border-box" as const,
  width: "100%",
  padding: "10px 12px",
  border: "1px solid #cbd5e1",
  borderRadius: 6,
  font: "inherit",
};

const buttonStyle = {
  width: "100%",
  marginTop: 18,
  padding: "10px 14px",
  border: 0,
  borderRadius: 6,
  background: "#4f46e5",
  color: "white",
  fontWeight: 600,
  cursor: "pointer",
};

const errorStyle = {
  margin: "12px 0 0",
  color: "#b91c1c",
  fontSize: 14,
};

const sessionBarStyle = {
  display: "flex",
  justifyContent: "flex-end",
  alignItems: "center",
  gap: 12,
  padding: "6px 16px",
  borderBottom: "1px solid #e2e8f0",
  background: "white",
  color: "#475569",
  font: "13px system-ui, sans-serif",
};

const logoutButtonStyle = {
  border: 0,
  background: "transparent",
  color: "#4338ca",
  cursor: "pointer",
  font: "inherit",
};
