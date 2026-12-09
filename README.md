# cobsquay（44）

**所属领域**：系统与存储  
**子方向**：畸形字节流对抗编解码 · 港口吊具遥测  
**帧机理**：COBS + SLIP 字节填充（`END=0xC0`，`ESC=0xDB`，非嵌套 TLV）

## 功能页

登录、吊次遥测投喂、填充帧沙箱、正式吊次册、拒帧廊、线速稳定板。

默认值班账号：`quay01` / `quay01`。

## 本地开发

```bash
cd projects/44-cobsquay
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
set COBSQUAY_DB=data/cobsquay.sqlite
set PYTHONPATH=backend
.venv\Scripts\uvicorn cobsquay.app:app --reload --port 14811
```

浏览器访问：<http://127.0.0.1:14814/>

## 容器一键起

```bash
docker compose up -d --build
```

服务映射端口 **14811**，SQLite 卷挂载至 `/app/data/cobsquay.sqlite`。

## 测试

```bash
set PYTHONPATH=backend
pytest -q
python scripts/count_loc.py
```

## cobsquay-04 · 刀4 填充回绕（已落地）

第 4 刀「填充回绕」已按单选乙路径实现端到端闭环：回绕声称（样本 `QY-STUFF-WRAP-04`，
`FF` 读成反向长度 -1 / 正向 255，与 25B 缓冲对不上）到达即确认窗与正式册双零，
回绕段进拒帧廊草稿；裁定后仅把未回绕的合法 COBS+SLIP 吊具段保留一次，三处表面同源一致，
高压轮询拒并 p99 预算 100ms。详见 [COBSQUAY-04.md](./COBSQUAY-04.md)，
验收脚本：`python scripts/wrap_live_check.py`、`python scripts/wrap_pressure.py`。

## 环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `COBSQUAY_DB` | `data/cobsquay.sqlite` | SQLite 路径 |
| `COBSQUAY_SESSION_SECRET` | 开发缺省值 | 登录令牌 HMAC 密钥 |

十五刀说明见 [CUTS.md](./CUTS.md)。