# cobsquay-04 · 填充回绕禁并入确认窗（交付说明）

- 问题编号：**cobsquay-04**（十五刀之第 4 刀「填充回绕」）
- 复现样本：**QY-STUFF-WRAP-04**（夹具 `fixtures/wrap_cases.json`，由 `scripts/build_wrap_fixture.py` 用主链路真实 COBS→SLIP 编码器生成并自检）
- 所属岸线/泊位：北岸干线 · B-A1 甲一泊位（`berth_id=1`，车道预算 128000 bps）

## 当班口径（单选，不混用、不改口）

选定 **乙路径 `B_draft_adjudicate`**，全系统只有这一条并窗结局：

1. **回绕声称到达即 fail-closed**：确认窗 `window_added=0`、正式吊次册相对基线 `delta=0`；回绕段**不是新的一段吊具数据**。
2. 回绕段以 `status='draft'` 草稿写入**拒帧廊**（`reason_code=stuff_wrap_reverse_length`，唯一 `draft_key` 去重），裁定前确认窗绝不并入。
3. 值班员显式裁定 `retain_legal` 后，经 canonical 分析复核合法段可往返，**一次且仅一次**把缓冲前缀中未回绕的合法吊具段（`HOIST-QY-04`，载荷 `484f4953542d51592d3034`，15B 真实 SLIP+COBS 帧）写入正式吊次册（序 1，版本 QUAY-v1），草稿同步为 `adjudicated_legal`；重复裁定幂等返回同一 `formal_entry_id`，绝不二次写册。
4. 裁定 `reject` 则终态 `rejected`，窗/册恒零，且不可翻转为保留。

甲路径要求的「回绕声称到达时确认窗停住零增、正式吊次册零增」是乙路径**到达时刻的不变量**，被同一状态机强制保证；系统不提供甲/乙切换（`GET /api/wrap/policy` 声明 `single_choice=true`）。

## 样本字节机理（QY-FW-1 记录）

```
5159 01 04 01 01 08 ff 19
│    │  │  │  │  │  │  └─ buffer_len=25
│    │  │  │  │  │  └───── claim_raw=0xFF（8 位填充计数器绕回字节）
│    │  │  │  │  └───────── claim_width=8（模 256）
│    │  │  │  └──────────── flags=0x01（回绕反向声称）
│    │  │  └─────────────── berth_id=1（北岸干线 B-A1）
│    │  └─────────────────── case_no=04
│    └────────────────────── schema_version=1
└────────────────────────── magic "QY"
缓冲 25B = 合法 SLIP+COBS 帧 15B（c00c…00c0，载荷 HOIST-QY-04）
         + 回绕填充尾 10B（DB DD 转义对 ×3 + FF FF + C0 00）
```

回绕声称的两种朴素读法都与缓冲对不上，且均被标记 `accepted=false`：

- 无符号正向：`u8=255` > 缓冲 25B（声称跨度越界）；
- 有符号反向：`i8=-1`（反向长度，方向向后，不能作前向段边界）。

分析器 `backend/cobsquay/wrap/analyzer.py` 只做纯字节解析，产出唯一 canonical 裁定；刀4 probe、`/api/wrap/*`、沙箱卡片、拒帧廊、正式册状态条全部消费同一份结果（**三处同源**）。

## 三处同源与假绿防护

| 表面 | 数据源 | 到达态 | 裁定保留终态 |
| --- | --- | --- | --- |
| 回绕声称面 | `wrap.analyzer` → `wrap_window_cases.analysis_json` | `wrap_reverse_length`，`merge_allowed=false` | 同左（不变） |
| 确认窗并入面 | `wrap_window_cases.state / window_added` | `held / 0` | `adjudicated_legal / 1` |
| 册外静默面 | `refuse_frames(status,draft_key)` + `formal_hoist_entries` | 草稿 `draft`；册增量 0 | 草稿 `adjudicated_legal`；册恰有 1 条合法段 |

`WrapWindowService.get_case().consistency` 对每个阶段跑逐项检查（声称禁并、到达双零、草稿可见、终态合法段载荷一致、草稿终态对齐等）；任一检查不通过则 `consistent=false`，页面显示「同源不一致·假绿」，活体验收脚本与测试均断言全绿。

并发争用防护：到达用 `INSERT ... ON CONFLICT DO NOTHING` + 草稿唯一索引；裁定在 `BEGIN IMMEDIATE` 写事务内做 `state='held'` 条件迁移，配合 `busy_timeout=5000`。16 路并发裁定实测恰好 1 路生效、所有响应指向同一正式条目（`tests/test_cut_04_wrap.py` 与 `scripts/wrap_live_check.py` 双重覆盖「两路读法同时并窗成功」的争用失败现象）。

## 尾延迟预算（多目标硬约束）

- 预算：高压轮询拒并路径 `POST /api/wrap/poll` 的 **p99 ≤ 100ms**（`cobsquay/wrap/budget.py`，可用 `WRAP_POLL_P99_BUDGET_MS` 覆盖；`/api/wrap/budget` 与沙箱卡片共用此值）。
- 热路径优化：poll 为 `async` 内存只读（进程内状态镜像 + 分析缓存），鉴权令牌 30s TTL 缓存，稳态零 SQL。
- 实测（本机 WSL2 容器、单 uvicorn worker、16 线程 keep-alive、2000 次）：p99 约 57–84ms、500–670 rps，连续 4 次 PASS；浏览器内 200 次轮询 p99≈24–51ms；进程内 ASGI 64 并发/4000 次 p99≈2.4ms。
- 只过功能而 p99 越线时，`scripts/wrap_pressure.py` 退出码 2，视为未完成。

## 改动清单

新增：

- `backend/cobsquay/wrap/`：`analyzer.py`（QY-FW-1 解析/唯一读法）、`catalog.py`（夹具只读目录）、`service.py`（到达/轮询/裁定状态机 + 同源校验）、`budget.py`（百分位与预算）、`__init__.py`（口径常量）
- `backend/cobsquay/routes_wrap.py`：`/api/wrap/policy|budget|cases|cases/{id}|arrive|poll|adjudicate`
- `fixtures/wrap_cases.json`、`scripts/build_wrap_fixture.py`
- `scripts/wrap_live_check.py`（活服务 49 项端到端验收）、`scripts/wrap_pressure.py`（尾延迟压测门）
- `tests/test_cut_04_wrap.py`（14 个专项测试）
- `static/js/vendor/vue.global.prod.js`（Vue 本地化，离线浏览器也能渲染）

修改：`db.py`（`wrap_window_cases` 表、拒帧草稿列与唯一索引、busy_timeout）、`app.py`（挂载 wrap 路由）、`routes_cuts.py`（接收 `case_id`、注入 actor）、`stuffing/cut_04_stuff_wrap.py`（接通真实闭环，裸 probe 仍保持 `pending` 占位契约）、`refuse/reason_catalog.py` 与 `refuse/service.py`（新原因码 + 草稿状态展示）、`auth.py`（令牌校验短 TTL 缓存）、`routes_auth.py`（异步鉴权依赖）、前端 `static/js/api.js`、`static/js/views.js`（沙箱页刀4控制台、拒帧廊裁定操作与原因码、正式册同源条）、`static/css/main.css`、`static/index.html`（本地 Vue）、`CUTS.md`（刀4 落地索引）。

## 复现与验收命令

```bash
# 1) 全量回归（38 个测试，含刀4 专项 14 个）
PYTHONPATH=backend python -m pytest -q

# 2) 生成/自检样本夹具
python scripts/build_wrap_fixture.py

# 3) 启动服务（README 约定端口 14814）
PYTHONPATH=backend python -m uvicorn cobsquay.app:app --host 127.0.0.1 --port 14814
# 浏览器打开 http://127.0.0.1:14814/ ，账号 quay01 / quay01

# 4) 活服务端到端验收（登录→到达双零→草稿→并发争用→裁定一次→三处同源→五页面资源）
python scripts/wrap_live_check.py --base-url http://127.0.0.1:14814

# 5) 高压轮询尾延迟门（默认 16 并发 / 2000 次 / 预算取服务端声明 100ms）
python scripts/wrap_pressure.py --base-url http://127.0.0.1:14814
```

页面走查路径：登录 → **填充帧沙箱**（刀4 卡片：①载入样本并试解 / ②到达 / ③轮询与压测 / ④裁定保留）→ **拒帧廊**（回绕草稿行的「裁定保留合法段/驳回」与原因码）→ **正式吊次册**（cobsquay-04 同源状态条 + 唯一 `HOIST-QY-04` 序 1 行）→ **线速稳定板**（预算/齐套绿回归）→ 退出回到**登录**。

> 验收记录：pytest 38/38；`wrap_live_check.py` 49/49；`wrap_pressure.py` 连续 4 次 PASS；
> 真实 Vue SPA（jsdom 加载真实 index.html/脚本 + 活后端）点击流 39/39、0 页面错误。
