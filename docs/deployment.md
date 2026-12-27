# Deploying FlightLens AI

There are no user accounts yet. A flight can be opened by anyone who has its address. If only certain people should upload, put a login in front of the site, for example HTTP basic authentication in the TLS proxy.

## One server (cheapest)

Any Linux machine with 2 CPU cores and 4 GB of memory is enough to start.

1. Install Docker, copy the project to the server and run `PROXY_HOPS=2 docker compose up -d --build`. The site listens on `127.0.0.1:3000` only.
2. Put a TLS proxy in front. With [Caddy](https://caddyserver.com) the whole configuration is:

   ```
   flights.example.com {
       request_body {
           max_size 210MB
       }
       reverse_proxy 127.0.0.1:3000
   }
   ```

3. Keep the `data` volume on an encrypted disk. The app does not encrypt files itself.

`PROXY_HOPS` is the number of proxies in front of the API: the web container, plus Caddy. The upload limit per visitor depends on it. If it is too high the limit can be avoided, so change it only when you add or remove a proxy.

## Web app on Vercel, API elsewhere

This layout has not been tested. Set `BACKEND_URL` to the public address of the API when building. Before relying on it, check that Vercel's request size limits allow your largest log through the `/api` rewrite; if they do not, use one server until phase 3 adds direct uploads to object storage. The API must then also be reachable from the internet, so protect it.

## Settings

The API reads the environment variables listed in [backend/.env.example](../backend/.env.example). The web app reads `BACKEND_URL` when it is built.

## Limits to know about

- Run one API process. The analysis queue and the upload limit live in its memory. Analyses that were waiting continue after a restart.
- Each log is analysed in its own process with a time limit, and on Linux a memory limit.
- To back up, copy the `data` volume. It holds the SQLite database and one folder per flight.
- After an update, stored flights keep the results of the version that analysed them. Results from version 0.1 say which checks were not made. Upload the log again to get them.
