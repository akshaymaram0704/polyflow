// Same-origin API contract. No fallback data; failed reads can be retried.
(function (root) {
  function createApi(fetcher = fetch, now = Date.now) {
    const cache = new Map();
    let token = "";
    async function request(url, options = {}) {
      const response = await fetcher(url, { signal: AbortSignal.timeout(15000), ...options, cache: "no-store",
        headers: { ...(options.body ? { "Content-Type": "application/json" } : {}),
          ...(token ? { Authorization: `Bearer ${token}` } : {}), ...(options.headers || {}) } });
      if (!response.ok) {
        let detail = `${url} → ${response.status}`;
        try { const body = await response.json(); if (typeof body.detail === "string") detail = body.detail; } catch {}
        throw new Error(detail);
      }
      return response.json();
    }
    async function cached(key, url, ttl = 60000) {
      const entry = cache.get(key);
      if (entry && entry.expires > now()) return entry.value;
      const promise = request(url);
      cache.set(key, { value: promise, expires: now() + ttl });
      try { return await promise; } catch (error) { cache.delete(key); throw error; }
    }
    return { request, cached, clear: (key) => cache.delete(key),
      authorize: (value) => { token = value; } };
  }
  root.createPolyFlowApi = createApi;
  if (typeof module !== "undefined") module.exports = { createApi };
})(globalThis);
