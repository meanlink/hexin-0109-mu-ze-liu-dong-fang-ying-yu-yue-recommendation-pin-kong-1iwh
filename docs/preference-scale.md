# 调研分制迁移、候选批冻结与中途更正

社区调研分制从百分制（`LEGACY-100`，分值 1..100）切换为五分制（`SURVEY-5`，分值 1..5）后，
同一家庭的相对喜好不变。系统把所有偏好统一换算到规范的 1..100 分制存储，并以
**偏好次序指纹**（`ordinal_fingerprint`，只比较活动喜好的先后）判定两次登记是否等价。

## 等价重新登记不改动原候选批

- `set-household-preferences` 接受 `score_scale`（别名 `survey_scale`、`scale`，
  取值 `LEGACY-100`/`SURVEY-5` 或 `new`/`old`/`1-5`/`1-100` 等）。
  未显式给定时沿用该家庭上次登记的分制。
- 五分制分值按端点保持的仿射等价映射换算回规范分；只要没有任何一对活动发生次序反转，
  本次登记记为 `scale_equivalent`，并写入 `household_profile_revisions`。
- 每个候选批生成时把当时的次序指纹写入 `recommendation_batches.ordinal_fingerprint`，
  并把当次“合发组合”冻结到 `batch_send_sets`（`coherent_send_set`）。
- 回读原批号（`recommend-tour` 同批号重试或 `recommendation-batch`）时：
  若家庭修订号变化但次序指纹相同（等价分制重登记），不判 `batch_profile_changed`；
  候选仍按 `invitation_options.position` 的原顺序返回，合发组合返回冻结值。
- 已启动的供应商交接以 `handoff_ref` 为准：等价重登记后重复调用
  `start-provider-handoff` 仍返回同一条 `handoff_recorded` 回读，`invitation-trace`
  中的状态与回执代次不变。
- 真正颠倒相对喜好的更正会改变次序指纹，旧批回读仍返回 `batch_profile_changed`，
  保留原有安全语义。

`score-scales` 命令（所有角色可读）列出已登记分制、取值范围与等价说明。
`set-household-score-scale` 可只切换家庭当前分制而不改写偏好。

## 中途更正喜好与空位原因

`correct-preferences`（别名 `correct-household-preferences`）携带见证号 `correction`
与可选 `batch`：先以乐观锁保存更正后的偏好（修订号 +1），再对该批逐槽复核，
结果写入 `preference_corrections` 与 `batch_slot_reviews`。同一见证号与同一请求体
重试只回放原复核；同见证号不同载荷返回 `correction_reuse`（409）。

复核响应 `slot_review`：

- `pinned`：批次中**最低位次且仍持有有效额度**（`reserved` 未过期或
  `dispatching/sent/ambiguous`）的首位留额，固定绑定原 `invitation` 与场次，
  `verdict="pinned"`、`reason="reserved_first_pinned"`、`kept=true`，不被重新排序换人。
- `slots[]`：其余每个位次给出 `verdict`（`sendable`/`blocked`）、`sendable` 布尔和
  稳定的机器可读 `reason`。原因沿用既有规则码：
  `venue_access`、`caption_required`、`language`、`party_capacity`、
  `screening_duplicate`、`programme_already_invited`、`household_show_overlap`、
  `fatigue_exhausted`、`batch_expired`、`consent_missing`、`consent_window_closed`、
  `screening_unavailable`；全部通过时为 `eligible_now`。
- `review-batch-slots`（别名 `reassess-batch-slots`）是只读复核；带 `correction`
  时回放已持久化的更正复核。

## 四百八十场放映的生成性能

候选生成热路径做了两处优化：多样性贪心 `shortlist` 改为轻量记录上的同语义扫描
（与原算法在 2000 组随机输入上结果完全一致），并把每户的在途触达记录一次性预载，
消除每场一次的重复额度查询；SQLite 迁移检查按数据库文件在进程内缓存，避免每条命令
重开迁移事务。480 场放映下候选生成 P95 远低于 200 毫秒（见
`tests/test_performance.py`）。

## 批次工件的中断恢复与同批号重试

`archive-batch`（别名 `batch-archive`）把批次（位次、分数、场次、冻结合发组合、
次序指纹）写为 JSON 工件，目录由请求体 `archive_dir`、`SERVICE_BATCH_DIR` 或
数据库同级 `batches/` 决定：

- 写入使用固定 `.staging` 临时文件 + fsync + `os.replace` 原子就位；
  替换当前版本前把上一份完整文档移为 `<batch>.json.prev`。
- 写入中断后重新打开，`load`/`read_last_complete` 先读当前完整文档，
  缺失或损坏时回退到 `.prev` 的上一份完整旧版；残留 `.staging` 片段不会被当作批次。
- 工件按批号主键命名，重试同批号且槽位签名（位次+场次序列）相同时返回
  `idempotent=true`，不新增版本、不新增空位；槽位集合始终是批次选项的完整替换。
- SQLite 侧 `recommendation_batches.batch` 主键与 `invitation_options` 的
  `(batch,position)` 唯一约束、以及命令事务的原子回滚，提供同样的同批号幂等保证。
