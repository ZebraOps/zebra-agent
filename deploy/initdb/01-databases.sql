-- 建库 + 扩展（PG 容器首次启动时自动执行）
-- 一个实例四个库，对应四个服务，和线上结构一致

CREATE DATABASE zebra_rbac;
CREATE DATABASE zebra_gateway;
CREATE DATABASE zebra_cicd;
CREATE DATABASE zebra_rag;

-- 向量扩展只装在 RAG 库
\c zebra_rag
CREATE EXTENSION IF NOT EXISTS vector;

-- 审计表落在 cicd 库（agent 的工具调用与 CICD 资源强相关）
\c zebra_cicd
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
