# 第一阶段：构建前端静态资源
FROM node:20-alpine AS frontend
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# 第二阶段：运行后端，并由后端托管前端资源
FROM python:3.10-slim
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

COPY . .
COPY --from=frontend /web/dist ./web/dist

RUN mkdir -p logs

EXPOSE 7850

CMD ["python", "run.py"]
