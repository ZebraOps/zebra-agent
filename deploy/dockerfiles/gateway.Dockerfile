# ZebraGateway 本地镜像（构建上下文 = F:/code/zebraops/ZebraGateway）
FROM docker.m.daocloud.io/library/golang:1.24.6 AS build
WORKDIR /src
ENV GOPROXY=https://goproxy.cn,direct GOTOOLCHAIN=local CGO_ENABLED=0
COPY go.mod go.sum ./
RUN go mod download
COPY . .
RUN go build -o /out/gateway .

FROM docker.m.daocloud.io/library/alpine:3.20
RUN apk add --no-cache ca-certificates tzdata curl
WORKDIR /app
COPY --from=build /out/gateway /app/gateway
COPY config /app/config
EXPOSE 4121
ENTRYPOINT ["/app/gateway"]
