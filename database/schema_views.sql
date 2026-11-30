-- 星伴AI 数据库视图与统计索引（数据库应用设计大赛交付物）
-- 用法：sqlite3 data/xingban.db < database/schema_views.sql
-- 说明：所有语句均幂等，可重复执行；应用启动时 db.py 会自动执行同名索引，
--       本文件供评审直接查看/手工导入。

-- 重复导入时先重建视图，确保字段变更同步（视图不含数据，安全）
DROP VIEW IF EXISTS v_session_detail;
DROP VIEW IF EXISTS v_child_progress;
DROP VIEW IF EXISTS v_vision_quality;

-- 1. 训练会话明细视图：把儿童、任务、场景三张维表一次 JOIN 好，
--    报告页不必逐行查 scene.name（N+1）。
CREATE VIEW IF NOT EXISTS v_session_detail AS
SELECT
    s.id                AS session_id,
    c.nickname          AS child_name,
    t.name              AS task_name,
    t.type              AS task_type,
    COALESCE(sc.name, '未标注') AS scene_name,
    s.start_time,
    s.end_time,
    s.completed,
    s.valid,
    s.prompt_level,
    s.uncertainty_count,
    s.status
FROM training_session s
LEFT JOIN child_profile c ON s.child_id = c.id
LEFT JOIN task_definition t ON s.task_id = t.id
LEFT JOIN scene_info sc ON s.scene_id = sc.id;

-- 2. 儿童进度视图：每人训练次数、完成次数、完成率、平均提示等级（PDI 的 SQL 口径）。
CREATE VIEW IF NOT EXISTS v_child_progress AS
SELECT
    c.id                AS child_id,
    c.nickname          AS child_name,
    COUNT(s.id)         AS total_sessions,
    SUM(CASE WHEN s.completed = 1 THEN 1 ELSE 0 END) AS completed_sessions,
    ROUND(1.0 * SUM(CASE WHEN s.completed = 1 THEN 1 ELSE 0 END)
          / NULLIF(COUNT(s.id), 0), 3) AS completion_rate,
    ROUND(1.0 * SUM(CASE WHEN s.valid = 1 THEN s.prompt_level ELSE 0 END)
          / NULLIF(4 * SUM(CASE WHEN s.valid = 1 THEN 1 ELSE 0 END), 0), 3)
                        AS pdi,
    MAX(s.start_time)   AS last_training
FROM child_profile c
LEFT JOIN training_session s ON s.child_id = c.id
GROUP BY c.id, c.nickname;

-- 3. 视觉质量视图：AI 结果 + 人工确认配对，统计误判与不确定样本。
CREATE VIEW IF NOT EXISTS v_vision_quality AS
SELECT
    v.id                AS vision_id,
    v.session_id,
    v.raw_result        AS ai_result,
    v.confidence,
    v.uncertainty,
    m.is_correct        AS review_correct,
    m.corrected_result,
    m.reviewer
FROM vision_result v
LEFT JOIN manual_review m ON m.vision_record_id = v.id;

-- 4. 任务步骤唯一约束（防止同一任务出现重复序号的步骤）
CREATE UNIQUE INDEX IF NOT EXISTS uq_task_step_order
    ON task_step(task_id, step_order);
CREATE UNIQUE INDEX IF NOT EXISTS uq_model_version_name_version
    ON model_version(name, version);

-- 5. 高频查询索引（外键列 SQLite 不会自动建索引）
CREATE INDEX IF NOT EXISTS ix_session_child_start
    ON training_session(child_id, start_time);
CREATE INDEX IF NOT EXISTS ix_session_task ON training_session(task_id);
CREATE INDEX IF NOT EXISTS ix_session_start ON training_session(start_time);
CREATE INDEX IF NOT EXISTS ix_session_status ON training_session(status);
CREATE INDEX IF NOT EXISTS ix_step_event_session ON step_event(session_id);
CREATE INDEX IF NOT EXISTS ix_prompt_record_session ON prompt_record(session_id);
CREATE INDEX IF NOT EXISTS ix_vision_session ON vision_result(session_id);
CREATE INDEX IF NOT EXISTS ix_vision_uncertain ON vision_result(uncertainty);
CREATE INDEX IF NOT EXISTS ix_review_vision ON manual_review(vision_record_id);
CREATE INDEX IF NOT EXISTS ix_analysis_session ON analysis_result(session_id);
CREATE INDEX IF NOT EXISTS ix_profile_child_task
    ON personal_profile(child_id, task_id);
CREATE INDEX IF NOT EXISTS ix_report_child_date
    ON training_report(child_id, report_date);
CREATE INDEX IF NOT EXISTS ix_report_date ON training_report(report_date);
