# 排练房送风时段预测

今浦公共排练中心设备岗的纯后端工作流。将送风实测风量、在场人数和固定时段编码做滞后回归，比较与上一周期读数的预测差距。输出下一时段风量与留出误差以决定预开机时段。

## 本机启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18244/healthz
curl --fail http://127.0.0.1:18244/api/workflow
```

直接访问 API 使用端口 19244，通过网关使用 18244，PostgreSQL 映射至 17744。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `rehearsal-fans-wing-b.csv` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-rehearsal-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/fan-intervals` 定位 `rehearsal-fans-wing-b.csv`。自有批次通过 `POST /api/fan-intervals` 以名称和 JSON 行导入。CSV 文件通过 `POST /api/fan-intervals/csv?name=<文件名>` 上传，请求类型为 `text/csv`。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。通过 `GET /api/runs/{id}/triage` 分页取得待复核项。
5. 审核员检查 滞后回归与滚动验证 指标 `holdout_mae`。门槛为 ≤ 55，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18244/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-rehearsal-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `slot` | 0–5000 |
| `occupants` | 0–100 |
| `airflow_lps` | 0–950 |

调优字段为 `lags`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 预测准确率台账

设备岗用台账回答“风量预测比沿用旧读数准多少”：每个日期时段（格）在实测入账后，用同一实测分别计算预测与发布时上周期同格读数（前一自然日同时段）的绝对误差，按月汇总出 `forecast_mae`、`baseline_mae` 与 `improvement`。规则由 `/api/workflow` 的 `accuracy_ledger` 节与 `backend/src/domain/accuracy.py` 固定：

1. 同一日期时段可发布多版预测；实测入账前已有签收的按首签版评分，其余按实测前最后发布版。签收与实测并发时按入账先后判定（每格事件在数据库内串行入账）。
2. 每格只计一次样本。发布预测时快照当时的上周期同格实测作为沿用基线，此后该实测被更正也不回改。
3. 更正实测时，未封账的月报重算；已封的照原数回读，两项误差的增减记到首个未封账月且不加样本数。样本所属月已封账的迟到首报同样记入首个未封账月（计样本数）。
4. 写接口均支持 `Idempotency-Key`，重试返回首次入账结果，不重复入账；同键不同载荷返回 409。

| 接口 | 角色 | 说明 |
|---|---|---|
| `POST /api/forecast-versions` | analyst | 发布一版预测；要求上周期同格实测已入账，否则 422 |
| `POST /api/forecast-versions/{id}/sign` | analyst | 签收该版预测（每版只签一次） |
| `POST /api/actual-readings` | analyst | 实测首报入账并评分；无预测版本的格只记实测不计样本 |
| `POST /api/actual-readings/corrections` | analyst | 更正已入账实测并按规则重算或记账 |
| `GET /api/forecast-versions?cell_date=&slot=` | 任意登录 | 查看该格各版预测与签收次序 |
| `GET /api/actual-readings/{date}/{slot}` | 任意登录 | 查看该格实测、评分版本与两项误差 |
| `GET /api/accuracy/months[/{month}]` | 任意登录 | 月报：样本数、两项误差合计与均值、调整项、封账状态 |
| `POST /api/accuracy/months/{month}/seal` | reviewer | 封账该月（幂等）；封账后该月数字不再变动 |

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本；`accuracy.py` 固定准确率台账的评分规则。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询；`ledger.*` 承载台账。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。
- `backend/tests/` 覆盖台账规则与接口（`python3 -m pytest tests/`）。

本地开发可在宿主机运行 Python 3.11。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
