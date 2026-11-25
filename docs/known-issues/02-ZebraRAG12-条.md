## ZebraRAG（12 条）

| # | 级别 | 现象 | 位置 | 证据 |
|---|---|---|---|---|
| G1 | ✅ 已修 | 高 | **分块重叠完全无效**：`start = end - overlap` 紧接着被 `if start < end: start = end` 覆盖 | `app/core/rag/chunking.py:78-81` | `TextChunker(20,5).chunk_text(<60字>)` → `[0:20][20:40][40:60]`，不共享字符 |
| G2 | ✅ 已修 | 中 | `chunk_overlap=0` 被静默替换成 50 | `chunking.py:20` `chunk_overlap or settings.CHUNK_OVERLAP` | `TextChunker(chunk_overlap=0).chunk_overlap == 50` |
| G3 | ✅ 已修 | 中 | 单块可能超过 `chunk_size` | `_find_sentence_boundary` 从 `start+chunk_size` **向后**找边界 | `chunk_size=10` + `"A"*10+"B"*12+"。"` → 单块 23 字符 |
| G4 | ✅ 已修 | 低 | 空内容产出空块并入库 | `chunk_text("   ")` → `[{"content": ""}]` | 无校验 |
| G5 | ✅ 已修 | 高 | `doc_types` 无匹配时**过滤条件被静默丢弃** → 返回全库块（跨知识库泄漏） | `retrieval.py:52` 的 `if doc_ids:` | 传不存在的类型 → 返回所有块 |
| G6 | ✅ 已修 | 中 | `top_k` 在 API 层校验后被忽略，永远用 `settings.TOP_K=10` | `query.py` 未把 `top_k` 传进 `RAGPipeline.query` | `top_k=1` 仍返回 3 条来源 |
| G7 | ✅ 已修 | 中 | 不存在的 `collection_id` → 500（应 404/400） | `POST /api/documents` 未处理 FK 错误 | `ForeignKeyViolationError` |
| G8 | ✅ 已修 | 中 | 删知识库后文档变孤儿，`chunks.collection_id` 仍指向已删 ID | `DELETE /api/collections/{id}` | 返回 200，但归属丢失 |
| G9 | ✅ 已修 | 中 | 同一文档重复入库 → 块翻倍，检索返回重复文本 | `process_document` 只追加 | 两次调用 → 两倍行 |
| G10 | ✅ 已修 | 中 | 空查询向量 → 500 | `search_similar_chunks([])` | `vector must have at least 1 dimension` |
| G11 | ✅ 已修 | 低 | 未找到返回 HTTP **200** + body `code:404` | documents / collections 均如此 | 与 REST 语义不符 |
| G12 | ✅ 已修 | 低 | 无重复抑制；`select(func.count()).select_from(query)` 触发 SQLAlchemy 弃用告警 | `documents.py:83` | 2.1 将移除 |
