import axios, { type AxiosError, type InternalAxiosRequestConfig } from "axios";
import {
  refreshAuthToken,
  tokenStorage,
} from "../../../design_time/src/authentication/ClientAuthCore";

const ERP_PLUGIN_HEADER = "X-MES-ERP-PLUGIN";

const api = axios.create({
  baseURL: "/api/v1",
  headers: {
    "Content-Type": "application/json",
  },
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

/**
 * Set the ERP plugin id that subsequent requests should target.
 *
 * The id is discovered at startup via /erp/simulator/options, which resolves
 * against the simulator bucket on the server. This ensures the dashboard's
 * health checks and CRUD operations hit the running simulator plugin instead
 * of any real ERP adapter that may also be loaded.
 */
export function setErpPluginId(pluginId: string | null | undefined): void {
  if (pluginId) {
    api.defaults.headers.common[ERP_PLUGIN_HEADER] = pluginId;
  } else {
    delete api.defaults.headers.common[ERP_PLUGIN_HEADER];
  }
}

export default api;
