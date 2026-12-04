FROM node:20-alpine AS build

ARG NPM_REGISTRY=https://npm-proxy.cloud.databricks.com/
ARG VITE_FRONTEND_RUNTIME=docker
ENV VITE_FRONTEND_RUNTIME=$VITE_FRONTEND_RUNTIME

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund --registry="${NPM_REGISTRY}"

COPY index.html tsconfig.json vite.config.ts ./
COPY public/ public/
COPY src/ src/
RUN npm run build

FROM nginx:1.27-alpine

ENV NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1
COPY nginx.conf /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist/ /usr/share/nginx/html/

EXPOSE 80
