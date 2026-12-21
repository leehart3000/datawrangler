# The Cloudflare Worker

`worker.js` runs in front of https://datawrangler.org. It redirects `http` and
`www` to `https://datawrangler.org`, and forwards every other request to the
Cloud Run service with the header `X-Origin-Secret`, which the app requires.
It drops the headers that carry the visitor's address (such as `CF-Connecting-IP`
and `X-Forwarded-For`), so the app, its logs and its error reports never get the
address, as the privacy page says.

It is deployed only with Wrangler, from this folder, never edited in the
Cloudflare dashboard.

## Setup (once per machine)

```sh
npm install --ignore-scripts
```

Wrangler reads `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` from the
environment. The token is an account API token with one policy: Specified
Workers, `datawrangler-proxy`, Individual Workers: Editor. Keep it outside the
repository and load it only for the command that needs it.

## Commands

```sh
npx wrangler deploy --dry-run     # build only, uploads nothing
npx wrangler deploy               # deploy the Worker
npx wrangler deployments list     # recent deployments, with their source
npx wrangler rollback <version>   # go back to an earlier version
```

## The origin secret

The Worker secret `ORIGIN_SECRET` holds the same value as the Google Cloud
secret `origin-secret`. Set it with a pipe, so the value is never shown:

```sh
gcloud secrets versions access <version> --secret=origin-secret --project=datawrangler-org \
  | npx wrangler secret put ORIGIN_SECRET
```

To rotate it: add a new version in Google Cloud, put it in the Worker, then
deploy the app pinned to that version; disable the old version, and destroy it
a week later.

## Domains

`datawrangler.org` and `www.datawrangler.org` are custom domains of this
Worker, attached in the dashboard. They are not listed in `wrangler.jsonc`,
so deploys leave them as they are.
