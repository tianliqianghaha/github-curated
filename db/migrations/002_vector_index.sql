-- ═══════════════════════════════════════════════════════════
-- 向量索引（对应需求文档 5.2 / 4.5 节）
--
-- 说明：IVFFlat 索引依赖已有数据训练聚类中心，空表建索引召回率会很差。
-- 因此这里只在数据量足够时才建，日常由 scripts/reindex_vector.sh
-- 或每周 capability_batch 任务结束后调用 rebuild_vector_index() 重建。
-- ═══════════════════════════════════════════════════════════

CREATE OR REPLACE FUNCTION rebuild_vector_index(p_lists INT DEFAULT NULL)
RETURNS TEXT AS $$
DECLARE
    v_rows  BIGINT;
    v_lists INT;
BEGIN
    SELECT count(*) INTO v_rows
    FROM project_capabilities WHERE embedding IS NOT NULL;

    IF v_rows < 100 THEN
        -- 数据太少，顺序扫描比索引更快，直接丢掉索引
        DROP INDEX IF EXISTS idx_cap_embedding;
        RETURN format('skipped: only %s embeddings, seq scan is faster', v_rows);
    END IF;

    -- pgvector 推荐 lists ≈ rows/1000（<100万行）
    v_lists := COALESCE(p_lists, GREATEST(10, LEAST(1000, (v_rows / 1000)::INT)));
    IF v_lists < 10 THEN v_lists := 10; END IF;

    DROP INDEX IF EXISTS idx_cap_embedding;
    EXECUTE format(
        'CREATE INDEX idx_cap_embedding ON project_capabilities '
        'USING ivfflat (embedding vector_cosine_ops) WITH (lists = %s)', v_lists);

    RETURN format('rebuilt: %s embeddings, lists=%s', v_rows, v_lists);
END;
$$ LANGUAGE plpgsql;
