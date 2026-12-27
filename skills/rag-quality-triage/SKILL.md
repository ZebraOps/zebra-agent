---
name: rag-quality-triage
version: 1.0.0
description: 知识库问答拒答率突增（RagRefusalSpike）、问答延迟过高（RagSlow）或新文档搜不到时的排查步骤。
---

# 知识库召回与延迟排障规程

## 适用场景
收到 `RagRefusalSpike`、`RagSlow`，或用户反馈「文档已经上传了但小马/知识检索搜不到」。

## 标准排查步骤
1. **检查文档状态与切片**：提醒或核查该文档是否仍处于 `draft`（草稿默认隔离不参与线上检索）或 `failed`（向量模型维度不匹配），必须为 `published` 且切片数 > 0 才能被检索。
2. **检查集合数据权限**：受限角色仅能检索已授权 `X-Allowed-Collections` 集合内的文档。
3. **检查模型与向量桩连通性**：若出现 `RagSlow` 或 502，核查上游 Embedding / Rerank / LLM 模型配置连通性与阈值（`rag.min_score` 默认 `0.45`）。
