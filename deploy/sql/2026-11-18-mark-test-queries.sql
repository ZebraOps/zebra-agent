-- 标记历史压测/评测产生的问答记录为 is_test = true（可重复执行）
--
-- 背景：is_test 标记是 2026-11-17 才加的，之前的评测/压测数据都算成了「真实问答」，
-- 结果质量看板上「近 7 天问答数」被 968 条测试数据撑大，拒答率与 top1 均值全被污染。
--
-- 判定依据（不是拍脑袋）：
--   · 2026-11-15 的 144 条，query_text 全是 "how to restart ..." 这类评测集固定问法
--   · 2026-11-16 的 824 条，query_text 全是 "circuit_breaking ..." 这类压测题
--   · 其余日期（11-04/05/06/11 共 22 条）是真实手工提问，保持不动
--
-- 不删除，只打标：万一以后要复核评测数据，还能查得到。

UPDATE query_history
SET is_test = true
WHERE is_test = false
  AND ctime >= '2026-11-15 00:00:00'
  AND ctime <  '2026-11-17 00:00:00';

-- 核对：真实问答只剩 22 条左右
-- SELECT ctime::date, count(*) FROM query_history WHERE NOT is_test GROUP BY 1 ORDER BY 1;
