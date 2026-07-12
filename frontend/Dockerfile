# 前端 · 多阶段：node 构建静态资源 → nginx 托管
# --- 构建阶段 ---
FROM node:20-alpine AS build
WORKDIR /app
COPY package*.json ./
# 国内加速：npm 走 npmmirror
RUN npm install --registry=https://registry.npmmirror.com
COPY . .
RUN npm run build

# --- 运行阶段 ---
FROM nginx:alpine
# 覆盖默认站点配置（静态托管 + /api 反代 + SSE）
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
