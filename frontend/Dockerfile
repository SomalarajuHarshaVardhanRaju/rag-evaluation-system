FROM node:22-alpine AS builder
WORKDIR /app

COPY package.json package-lock.json* ./
RUN npm ci || npm install

COPY . .
# Empty string enables same-origin Nginx reverse proxy (/api/* -> API_UPSTREAM_URL).
# Never pass API keys or secrets as Vite build args (they would be embedded in JS).
ARG VITE_API_BASE_URL=""
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL}
RUN npm run build

FROM nginx:1.27-alpine AS runner
ENV API_UPSTREAM_URL=http://rag-api:8000 \
    NGINX_ENVSUBST_FILTER=API_UPSTREAM_URL
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=builder /app/dist /usr/share/nginx/html

EXPOSE 80
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD wget -qO- http://127.0.0.1/healthz || exit 1

CMD ["nginx", "-g", "daemon off;"]
