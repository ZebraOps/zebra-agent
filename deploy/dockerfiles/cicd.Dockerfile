# ZebraCICD 本地镜像（构建上下文 = F:/code/zebraops/ZebraCICD）
FROM docker.m.daocloud.io/library/golang:1.25.0 AS build
WORKDIR /src
ENV GOPROXY=https://goproxy.cn,direct GOTOOLCHAIN=local CGO_ENABLED=0
COPY go.mod go.sum ./
RUN go mod download
COPY . .
RUN go build -o /out/cicd .

FROM docker.m.daocloud.io/library/alpine:3.20
RUN apk add --no-cache ca-certificates tzdata curl docker-cli
WORKDIR /app
COPY --from=build /out/cicd /app/cicd
COPY config /app/config
EXPOSE 4123
ENTRYPOINT ["/app/cicd"]
