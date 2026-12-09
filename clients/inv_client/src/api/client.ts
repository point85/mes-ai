/**
 * Axios instance configured for the MES API.
 * In dev, Vite proxies /api → http://localhost:8000.
 *
 * Interceptors:
 *  - Request: attaches Bearer token from localStorage if present
 *  - Response: on 401, attempts silent token refresh; redirects to /login on failure
 */

import axios, { type AxiosError, type InternalAxiosRequestConfig } from "axios";
import {
  refreshAuthToken,
  tokenStorage,
} from "../../../design_time/src/authentication/ClientAuthCore";

const api = axios.create({
  baseURL: "/api/v1",
  headers: { "Content-Type": "application/json" },
});

api.interceptors.request.use((config) => {
  const token = tokenStorage.getToken();
  if (token) config.headers.Authorization = `Bearer ${token}`;
  return config;
});

api.interceptors.response.use(
  (response) => response,
  async (error: AxiosError) => {
    const original = error.config as
      | (InternalAxiosRequestConfig & { _mesAuthRetry?: boolean })
      | undefined;
    if (error.response?.status !== 401 || !original || original._mesAuthRetry) {
      return Promise.reject(error);
    }

    original._mesAuthRetry = true;
    try {
      const accessToken = await refreshAuthToken();
      original.headers.Authorization = `Bearer ${accessToken}`;
      return await api(original);
    } catch (refreshError) {
      return Promise.reject(refreshError);
    }
  },
);

export default api;