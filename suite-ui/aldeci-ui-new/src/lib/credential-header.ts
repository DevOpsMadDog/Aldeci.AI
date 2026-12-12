/**
 * Mirror X-API-Key only for requests to the configured ALDECI API.
 *
 * Reverse proxies, API gateways and CDNs in front of enterprise deployments
 * frequently strip non-standard headers and forward only Authorization
 * (observed: the hosted preview proxy drops X-API-Key entirely). ~230 call
 * sites in the app set X-API-Key directly, so instead of relying on every one
 * of them, any request that carries X-API-Key but no Authorization also gets
 * `Authorization: Bearer <same value>`. The API verifies session JWTs, managed
 * keys and operator tokens identically on either header.
 */
import { API_BASE_URL } from "./api-config";

const apiRoot = new URL(API_BASE_URL + "/api/");
function isApi(input: string | URL): boolean {
  const url = new URL(input, window.location.href);
  return url.origin === apiRoot.origin && url.pathname.startsWith(apiRoot.pathname);
}

function mirror(headers: Headers): void {
  const key = headers.get("X-API-Key");
  if (key && !headers.has("Authorization")) headers.set("Authorization", `Bearer ${key}`);
}

if (typeof window !== "undefined" && typeof window.fetch === "function") {
  const nativeFetch = window.fetch.bind(window);
  window.fetch = (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    if (!isApi(input instanceof Request ? input.url : input)) return nativeFetch(input, init);
    const headers = init?.headers ?? (input instanceof Request ? input.headers : undefined);
    if (headers) {
      const h = new Headers(headers);
      mirror(h);
      return nativeFetch(input, { ...init, headers: h });
    }
    return nativeFetch(input, init);
  };
}

if (typeof XMLHttpRequest !== "undefined") {
  type Tracked = XMLHttpRequest & { __aldeciKey?: string; __aldeciAuth?: boolean; __isApi?: boolean };
  const proto = XMLHttpRequest.prototype;
  const nativeOpen = proto.open;
  const nativeSet = proto.setRequestHeader;
  const nativeSend = proto.send;
  proto.open = function (this: Tracked, method: string, url: string | URL, ...rest: unknown[]) {
    this.__aldeciKey = undefined;
    this.__aldeciAuth = false;
    this.__isApi = isApi(url);
    return Reflect.apply(nativeOpen, this, [method, url, ...rest]);
  };
  proto.setRequestHeader = function (this: Tracked, name: string, value: string) {
    const n = name.toLowerCase();
    if (n === "x-api-key") this.__aldeciKey = value;
    if (n === "authorization") this.__aldeciAuth = true;
    return nativeSet.call(this, name, value);
  };
  proto.send = function (this: Tracked, body?: Document | XMLHttpRequestBodyInit | null) {
    if (this.__isApi && this.__aldeciKey && !this.__aldeciAuth) {
      nativeSet.call(this, "Authorization", `Bearer ${this.__aldeciKey}`);
    }
    this.__aldeciKey = undefined;
    return nativeSend.call(this, body);
  };
}

export {};
