# syntax=docker/dockerfile:1
FROM node:24-alpine AS build
WORKDIR /ui
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY angular.json tsconfig.json tsconfig.app.json proxy.conf.json ./
COPY src ./src
RUN npm run build

FROM nginx:1.27-alpine AS runtime
COPY --from=build /ui/dist/console/browser /usr/share/nginx/html/ui
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
