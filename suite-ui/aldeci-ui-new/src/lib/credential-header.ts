/**
 * Mirror X-API-Key into Authorization for every request the SPA makes.
 *
 * Reverse proxies, API gateways and CDNs in front of enterprise deployments
 * frequently strip non-standard headers and forward only Authorization
 * (observed: the hosted preview proxy drops X-API-Key entirely). ~230 call
 * sites in the app set X-API-Key directly, so instead of relying on every one
 * of them, any request that carries X-API-Key but no Authorization also gets
 * `Authorization: Bearer <same value>`. The API verifies session JWTs, managed
 * keys and operator tokens identically on either header.
 */
function mirror(headers: Headers): void {
  const key = headers.get("X-API-Key");
  if (key && !headers.has("Authorization")) headers.set("Authorization", `Bearer ${key}`);
}

if (typeof window !== "undefined" && typeof window.fetch === "function") {
  const nativeFetch = window.fetch.bind(window);
  window.fetch = (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    if (input instanceof Request && !init) {
      const h = new Headers(input.headers);
      mirror(h);
      return nativeFetch(new Request(input, { headers: h }));
    }
    if (init?.headers) {
      const h = new Headers(init.headers);
      mirror(h);
      return nativeFetch(input, { ...init, headers: h });
    }
    return nativeFetch(input, init);
  };
}

if (typeof XMLHttpRequest !== "undefined") {
  type Tracked = XMLHttpRequest & { __aldeciKey?: string; __aldeciAuth?: boolean };
  const proto = XMLHttpRequest.prototype;
  const nativeSet = proto.setRequestHeader;
  const nativeSend = proto.send;
  proto.setRequestHeader = function (this: Tracked, name: string, value: string) {
    const n = name.toLowerCase();
    if (n === "x-api-key") this.__aldeciKey = value;
    if (n === "authorization") this.__aldeciAuth = true;
    return nativeSet.call(this, name, value);
  };
  proto.send = function (this: Tracked, body?: Document | XMLHttpRequestBodyInit | null) {
    if (this.__aldeciKey && !this.__aldeciAuth) {
      nativeSet.call(this, "Authorization", `Bearer ${this.__aldeciKey}`);
    }
    return nativeSend.call(this, body);
  };
}

export {};
