# The proxy in front of the API: it serves the built page as static files and passes /api/ and /mcp to the API.
FROM node:24-slim AS page
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
COPY README.md /README.md
RUN npm run build

FROM caddy:2.11-alpine
COPY deploy/Caddyfile /etc/caddy/Caddyfile
COPY --from=page /web/dist /srv/site
