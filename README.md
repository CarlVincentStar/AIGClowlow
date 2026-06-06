# 论文语言润色 / 表达优化工具后端

这是 PRD 中 Codex 负责的 FastAPI 后端 MVP。它支持上传 `.docx / .pdf / .txt`，解析为段落模型，使用 MockProvider 批量改写，查看任务进度，编辑段落结果，并导出 `.docx / .txt`。

本工具定位为写作辅助与语言润色，不保证规避任何检测系统。请遵守所在机构的学术规范，并对最终内容负责。

## 一键启动

1. 进入项目目录：

```bash
cd /Users/qianfufu/Desktop/skills_distill
```

2. 复制后端配置：

```bash
cp backend/.env.example backend/.env
```

3. 启动后端：

```bash
docker compose up --build backend
```

4. 打开接口文档：

[http://localhost:8000/docs](http://localhost:8000/docs)

## 本地开发启动

```bash
cd /Users/qianfufu/Desktop/skills_distill
/Users/qianfufu/.local/bin/python3.11 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.txt
cd backend
.venv/bin/uvicorn app.main:app --reload
```

## 测试

```bash
cd /Users/qianfufu/Desktop/skills_distill/backend
.venv/bin/python -m pytest
```

## 接口

- `POST /api/upload`：上传 `.docx / .pdf / .txt`
- `POST /api/rewrite`：开始异步改写任务
- `GET /api/tasks/{task_id}`：查看任务进度
- `GET /api/result/{doc_id}`：查看原文与改写结果
- `POST /api/segments/{doc_id}/{seg_id}`：保存用户手动编辑结果
- `POST /api/export`：导出 `.docx` 或 `.txt`

## 前端启动

### 演示模式（内置 Mock，无需后端）

```bash
cd frontend
npm install
printf "VITE_USE_MOCK=true\n" > .env
npm run dev
```

Mock 模式用浏览器内置示例论文片段跑通「上传→改写→对比→导出」，便于独立演示。

### 接入真实后端

```bash
cd frontend
npm install
printf "VITE_USE_MOCK=false\nVITE_API_TARGET=http://localhost:8000\n" > .env
npm run dev      # 开发态经 vite 代理把 /api 转发到 FastAPI
# 生产构建：
npm run typecheck && npm run build
```

> 仓库内 `frontend/dist/` 可能为旧构建，交付后请在本机重跑 `npm run build` 刷新。

## 接入真实供应商

默认 `REWRITE_PROVIDER=mock`，用于前端联调。拿到真实第三方 API 文档后：

1. 在 `backend/.env` 设置 `REWRITE_PROVIDER=provider_a`、`REWRITE_API_BASE_URL` 和 `REWRITE_API_KEY`。
2. 按供应商文档补全 `backend/app/providers/provider_a.py` 中的 TODO 字段映射（`options` 已携带
   强度映射后的 `strategy_strength`、`temperature`、`top_p`、`prompt_profile`，供适配消费）。
3. 其它服务、接口和前端调用不需要改。

API Key 只从后端环境变量读取，不会下发到前端。

## 策略与质量门控

- 改写强度对外为 `light/standard/strong`，后端经 `app/services/strategy.py` 映射到策略命名
  `mild/standard/aggressive`，并据此选择采样参数与 prompt profile。
- 解析阶段调用 DeepSeek 保护区分类器（`outputs/strategy/protected_rules.py`）自动标记参考文献、
  公式、代码等保护段，保护段不改写、不切分。
- 可选质量门控：设 `REWRITE_QUALITY_CHECK=true` 后，每段改写完调用质量检查
  （`outputs/strategy/quality_check.py`）：命中红线 → 该段失败；可修复问题 → tenacity 重试；
  通过 → 保存。默认关闭，因其对短文/话题漂移判别较弱，建议接入真实供应商后按样本调阈值再开启。

## 数据保留与清理

`RETENTION_HOURS`（默认 `1`）控制内存中原文与任务的保留时长。清理在下一次 `/api/upload` 时
机会性触发：删除已超期的终态任务及其文档。设 `0` 表示终态后在下一次清理时即符合删除条件
（适合生产，导出须在下次清理前完成）；演示默认 `1` 小时以保证用户在对比/导出前数据仍在。
注意：这不是任务完成瞬间删除，而是按配置在下一次清理时机删除。

## 已知限制

- 真实第三方供应商的请求/响应字段映射仍是 `provider_a.py` 中的 TODO，需按供应商文档补全。
- PDF 仅做文本级解析，复杂版式（多栏、浮动图表）不保证还原。
- `docker compose` 是否可用取决于本机环境；无 Docker 时用「本地开发启动」。
- `npm audit` 报 2 个 moderate（vite/esbuild 开发服务器链路），仅影响本地 dev server，不进入生产
  产物；暂不做 vite 大版本破坏性升级。
- 质量门控默认关闭（见上）。
