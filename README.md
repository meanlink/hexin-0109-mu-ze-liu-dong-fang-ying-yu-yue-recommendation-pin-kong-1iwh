# 幕择

幕择为社区流动放映队筛选可邀请场次。候选批参考家庭明示喜好、字幕和场地需求以及活动多样性；实际发单保留家庭与渠道频控，避免两个运行员同时透支短信额度或向同一家庭重复邀约同一节目。

## 业务场景

沿河放映组用学校院落、木巷亭和港库轮流放电影。早先值班员各自在纸面上挑场次和通知名单，难以同步订阅撤回、短信回执和取消场次。幕择把候选批、额度占用、供应商交接和已送达回执组织为可复查的在线流程。

- `viewer / viewer-demo` 查看场次公告、场地方的通行能力和余下的开放状态。
- `operator / operator-demo` 维护已出具的家庭同意、生成候选、留配额、开始交接、登记供应商回执和取消队列。
- `admin / admin-demo` 登记巡游场地，并覆盖运营角色的业务操作。

项目提供供应商交接与回执接口，演示环境使用合成家庭和供应商回执。

## 调研分制迁移与批次稳定性

社区切换调研分制后，家庭以等价分制重新登记（`set-household-preferences` 带 `score_scale`，
支持 `LEGACY-100` 与 `SURVEY-5` 及常用别名）。系统按相对喜好次序指纹判定等价重登记：
原候选批的位次顺序、冻结的 `coherent_send_set` 合发组合与供应商交接回读均保持不变；
真正颠倒喜好的更正仍会使旧批返回 `batch_profile_changed`。

中途更正喜好时调用 `correct-preferences`（或只读的 `review-batch-slots`）：已留额的
首位固定绑定原邀请、不换人，其余空位逐槽给出 `sendable` 与原因码。480 场放映下候选生成
P95 在 200 毫秒以内。`archive-batch` 把批次写为带 `.prev` 旧版保留的原子 JSON 工件，
写入中断后重开仍读到上一份完整旧版，重试同批号不新增空位。详见
[调研分制迁移与批次冻结](docs/preference-scale.md)。

## 启动与演示

Python 3.11.2 直接运行。

```sh
python3 -m app seed
python3 -m app demo
python3 -m app commands --role operator
python3 -m app call recommend-tour --role operator --body '{"batch":"LOCAL-TOUR","household":"HOME-RIVER","channel":"sms"}'
python3 -m app call current-fatigue-budget --role operator --body '{"household":"HOME-RIVER","channel":"email"}'
python3 -m unittest -v
```

`demo` 在临时 SQLite 库复现推荐、留配额、供应商交接、错误回执、重复回执与短信额度耗尽后的渠道选择。直接启动 API 用 `python3 -m app api`。完整栈可用 `docker compose up --build --wait`，默认网关端口见 `.env.example`。

HTTP 端提交 `POST /session` 获取角色令牌，再调用 `POST /commands/<命令>`。公开环境需换用该实例的签名密钥和角色凭据。更多操作见 [值班记事](docs/screening-shift.md) 以及 [HTTP 接口](docs/http.md)。

业务使用 SQLite WAL 保存场次、渠道同意、候选版本、触达尝试和回执。时间窗左闭右开，家庭每日上限按登记的本地偏移计算，滚动 7 天包括当天。候选批另给出不冲突且处于当前额度内的组合预览，最终以原子留配额为准。只有启动供应商交接的首个请求取得发出授权。确认从未送达可释放额度，无法确认则继续占用。详见 `domain/` 和测试。许可见 [LICENSE](LICENSE)。
