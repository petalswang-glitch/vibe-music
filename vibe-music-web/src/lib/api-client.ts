import axios, { type InternalAxiosRequestConfig } from "axios";

export const apiClient = axios.create({
  baseURL: "/api",
  timeout: 10_000,
  withCredentials: true,
});
export const authStorageKey = "vibe-music-session-v1";
let browserToken: string | null = null;
let browserSessionRevision = 0;
let refreshPromise: Promise<string | null> | null = null;

type RetriableConfig = InternalAxiosRequestConfig & { _retriedAfterRefresh?: boolean };

export function getBrowserSessionRevision() {
  return browserSessionRevision;
}

export function getBrowserToken() {
  return browserToken;
}

export function setBrowserToken(value: string | null) {
  if (typeof window === "undefined")
    throw new Error("Authentication is client-only");
  if (browserToken !== value) browserSessionRevision++;
  browserToken = value;
}

export async function refreshBrowserSession(): Promise<string | null> {
  if (typeof window === "undefined") return null;
  if (!refreshPromise) {
    refreshPromise = apiClient
      .post<ApiResult<string>>("/user/refresh")
      .then(({ data }) => {
        if (data.code !== 0 || typeof data.data !== "string" || !data.data) {
          return null;
        }
        setBrowserToken(data.data);
        return data.data;
      })
      .catch(() => null)
      .finally(() => {
        refreshPromise = null;
      });
  }
  return refreshPromise;
}

apiClient.interceptors.request.use((config) => {
  if (
    typeof window !== "undefined" &&
    browserToken &&
    !config.headers.Authorization
  ) {
    config.headers.Authorization = `Bearer ${browserToken}`;
  }
  return config;
});
apiClient.interceptors.response.use(
  (response) => response,
  async (error: unknown) => {
    if (
      typeof window !== "undefined" &&
      axios.isAxiosError(error) &&
      error.response?.status === 401
    ) {
      const config = error.config as RetriableConfig | undefined;
      const url = config?.url ?? "";
      const isAuthEndpoint =
        url.includes("/user/login") ||
        url.includes("/user/refresh") ||
        url.includes("/user/register");
      if (config && !config._retriedAfterRefresh && !isAuthEndpoint) {
        const hadToken = Boolean(browserToken);
        const refreshed = await refreshBrowserSession();
        if (refreshed) {
          config._retriedAfterRefresh = true;
          config.headers.Authorization = `Bearer ${refreshed}`;
          return apiClient.request(config);
        }
        if (hadToken) {
          window.dispatchEvent(new Event("vibe-auth-expired"));
        }
      }
    }
    return Promise.reject(error);
  },
);

export type ApiResult<T> = { code: number; message: string; data: T };

export async function getApi<T>(
  path: string,
  signal?: AbortSignal,
): Promise<T> {
  const { data } = await apiClient.get<ApiResult<T>>(path, { signal });
  if (data.code !== 0) throw new Error(data.message || "请求失败");
  return data.data;
}

export async function postApi<T>(
  path: string,
  body: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const { data } = await apiClient.post<ApiResult<T>>(path, body, { signal });
  if (data.code !== 0) throw new Error(data.message || "请求失败");
  return data.data;
}
