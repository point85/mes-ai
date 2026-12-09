import axios from "axios";

const ACCESS_TOKEN_KEY = "mes_access_token";
const REFRESH_TOKEN_KEY = "mes_refresh_token";
export const AUTH_EXPIRED_EVENT = "mes-auth-expired";

export interface TokenResponse {
  access_token: string;
  refresh_token: string | null;
}

export const tokenStorage = {
  getToken: () => localStorage.getItem(ACCESS_TOKEN_KEY),
  getRefresh: () => localStorage.getItem(REFRESH_TOKEN_KEY),
  setTokens: (access: string, refresh: string | null) => {
    localStorage.setItem(ACCESS_TOKEN_KEY, access);
    if (refresh) {
      localStorage.setItem(REFRESH_TOKEN_KEY, refresh);
    } else {
      localStorage.removeItem(REFRESH_TOKEN_KEY);
    }
  },
  clear: () => {
    localStorage.removeItem(ACCESS_TOKEN_KEY);
    localStorage.removeItem(REFRESH_TOKEN_KEY);
  },
};

let refreshInFlight: Promise<string> | null = null;

export function refreshAuthToken(): Promise<string> {
  if (refreshInFlight) return refreshInFlight;

  const refreshToken = tokenStorage.getRefresh();
  if (!refreshToken) {
    tokenStorage.clear();
    window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
    return Promise.reject(new Error("No refresh token is available"));
  }

  const request = axios
    .post<TokenResponse>("/api/v1/auth/local/refresh", {
      refresh_token: refreshToken,
    })
    .then(({ data }) => {
      tokenStorage.setTokens(data.access_token, data.refresh_token);
      return data.access_token;
    })
    .catch((error: unknown) => {
      tokenStorage.clear();
      window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
      throw error;
    })
    .finally(() => {
      refreshInFlight = null;
    });
  refreshInFlight = request;
  return request;
}
