// Forwards every request for datawrangler.org to the Cloud Run service.
// Needs the Worker secret ORIGIN_SECRET: the app refuses requests without it.
const ORIGIN = "https://datawrangler-722150411150.europe-west2.run.app";
const SITE_HOST = "datawrangler.org";
// The app never needs the visitor's address (rate limiting happens at Cloudflare),
// so none of these reach it, its logs or its error reports.
const VISITOR_ADDRESS_HEADERS = [
  "CF-Connecting-IP",
  "CF-Connecting-IPv6",
  "CF-Pseudo-IPv4",
  "True-Client-IP",
  "X-Forwarded-For",
  "X-Real-IP",
  "Forwarded",
  "CF-IPCountry",
];

export default {
  async fetch(request, env) {
    const incoming = new URL(request.url);

    // Send http and www.datawrangler.org visitors to https://datawrangler.org.
    if (incoming.protocol === "http:" || incoming.hostname === `www.${SITE_HOST}`) {
      incoming.protocol = "https:";
      incoming.hostname = SITE_HOST;
      return Response.redirect(incoming.toString(), 308);
    }

    if (!env.ORIGIN_SECRET) {
      return new Response("Service unavailable", { status: 503 });
    }

    const target = new URL(incoming.pathname + incoming.search, ORIGIN);

    const headers = new Headers(request.headers);
    headers.delete("Host");
    for (const name of VISITOR_ADDRESS_HEADERS) {
      headers.delete(name);
    }
    headers.set("X-Forwarded-Host", incoming.host);
    headers.set("X-Forwarded-Proto", "https");
    // Replaces any value a visitor sent.
    headers.set("X-Origin-Secret", env.ORIGIN_SECRET);

    return fetch(target, {
      method: request.method,
      headers: headers,
      body: request.body,
      redirect: "manual",
    });
  },
};
