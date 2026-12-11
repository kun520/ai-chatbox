# AI T-SQL 数据助手

基于 LangChain + LangGraph + RAG + LoRA + Qdrant（本地持久化）的自然语言查询助手：输入问题，智能体通过 function calling 生成只读 T-SQL 并执行，结果直接以表格展示在页面上。不使用 ChromaDB。

## 架构

`自然语言 → LangGraph 智能体 → function calling 生成 T-SQL → sqlglot 只读校验 → SQL Server 执行 → 前端表格`

- 模型通过 OpenAI 兼容接口接入（默认阿里云百炼），只暴露一个 `run_readonly_tsql` 工具。
- 生成的 SQL 必须包含 `create_company = :company_code`，公司编码由服务端绑定，模型无法伪造或读取其他公司数据。
- sqlglot 校验仅允许单条 `SELECT` / CTE / `UNION ALL`，禁止写操作、DDL、`EXEC`、注释；最多返回 200 行。
- 向量库使用 Qdrant（本地模式），默认从 `data/database_schema.md` 读取表结构；`ENABLE_SCHEMA_RAG=true` 时可切换到向量检索。
- LoRA 微调脚本见 `scripts/finetune_lora.py`。

## 安装与启动

要求 Python 3.11+。在 PowerShell 中执行：

```powershell
C:\Users\Administrator\AppData\Local\Programs\Python\Python311\python.exe -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

编辑 `.env`，填入 `OPENAI_API_KEY`、`DATABASE_URL`（SQL Server 连接串）。DashScope 用户可保持默认 `OPENAI_BASE_URL`，并将 `CHAT_MODEL` 修改为已开通的模型。启动：

```powershell
python main.py
```

浏览器打开 `http://127.0.0.1:5088/?t=一次性令牌`，Swagger 文档在 `http://127.0.0.1:5088/docs`。

登录由业务系统（ops）发起：业务系统向 `gica_ai_sso` 写入一次性令牌，并以 `?t=` 打开聊天页；聊天页调用 `/api/sso` 兑换成 8 小时会话，之后接口只认 `X-Session` 请求头。令牌一次性、默认 120 秒内有效。

### 一个服务、多个站点、多个数据库

同一台服务器上有多个 ops 站点（如 `http://host` 和 `http://host/gica`）时：

```text
DATABASE_URL=mssql+pyodbc://.../logisoft?...        # 默认站点业务库
DATABASE_URL_GICA=mssql+pyodbc://.../logisoft_gica?...  # /gica 站点业务库
AI_DATABASE_URL=mssql+pyodbc://.../master?...       # 可选：登录/会话/提问历史统一库
```

- 业务查询按 `gica_ai_sso.domain` 选择：路径以 `/gica` 开头 → `DATABASE_URL_GICA`，其余（IP 或域名）→ `DATABASE_URL`。
- `gica_ai_sso`（一次性令牌）和 `gica_ai_askings`（提问历史）按 domain 写在对应业务库，两个业务库都要建这两张表。
- 登录会话 `gica_ai_session` 统一使用 `AI_DATABASE_URL`（留空则用 `DATABASE_URL`）。
- 不建议在 `master` 建用户表（系统库，备份/恢复与权限管理不便）；有条件时用独立库（如 `gica_ai`）。

## API

```powershell
# 一次性令牌换取会话
curl.exe -X POST http://127.0.0.1:5088/api/sso -H "Content-Type: application/json" -d "{\"token\":\"业务系统生成的32位令牌\"}"

# 自然语言 → 只读 T-SQL → 执行结果
curl.exe -X POST http://127.0.0.1:5088/api/query -H "Content-Type: application/json" -H "X-Session: 上一步返回的session" -d "{\"message\":\"近三个月每月海运总重量\"}"

# 知识库对话（模型自行决定是否 function calling）
curl.exe -X POST http://127.0.0.1:5088/api/chat -H "Content-Type: application/json" -H "X-Session: 上一步返回的session" -d "{\"message\":\"员工手册中的年假规则是什么？\"}"

# 健康检查
curl.exe http://127.0.0.1:5088/health
```

## 已固化的业务规则

- 公司隔离：所有 `ocean_job`、`air_job`、`invoice` 查询必须含 `create_company = :company_code`。
- 金额排行：海运单金额必须 `JOIN invoice`（`invoice.job_no = ocean_job.job_no`），按 `SUM(invoice.home_amount)` 聚合排序。
- 打开单据：`打开/查看 <单号>` 使用三表 `UNION ALL` 模板，按海运（`job_no/hbl_no/mbl_no/container_no/booking_no`）、空运（`hawb_no/mawb_no`）、发票（`invoice_no/apply_invoice_no`）匹配，每个分支 `TOP 20`，`type` 分别为 `SEA`/`AIR`/`INV`。

## LoRA 微调

LoRA 用于让模型学习稳定的回答风格或专业任务格式；知识更新应继续通过 RAG，而不是反复微调。准备 JSONL，每行含 `instruction`、可选 `input`、`output`，格式见 `data/train.example.jsonl`。需要 NVIDIA GPU 和匹配的 CUDA PyTorch：

```powershell
python scripts/finetune_lora.py --model Qwen/Qwen2.5-3B-Instruct --dataset data/train.jsonl --output artifacts/lora-adapter
```

该命令产出 PEFT adapter，不会覆盖基座模型。若要在在线服务中使用 adapter，需要将其合并或由模型推理服务（如 vLLM）加载；随后把服务地址填入 `OPENAI_BASE_URL`。

## 安全说明

代码不包含任何真实密钥，凭据只放在根目录 `.env`（已被 `.gitignore` 忽略）。`.env.example` 是模板。如果旧版本曾在 `config.py` 中暴露过模型密钥或数据库口令，请立即轮换。


## 需要用到的建表sql
CREATE TABLE gica_ai_askings (
    id INT IDENTITY(1,1) PRIMARY KEY,
    question VARCHAR(500) NOT NULL,
    sql_statement VARCHAR(4000) NULL,
    user_code VARCHAR(40) NULL,
    create_date DATETIME NOT NULL DEFAULT GETDATE()
);

CREATE TABLE gica_ai_sso (
    token CHAR(32) NOT NULL PRIMARY KEY,
    company_code VARCHAR(40) NOT NULL,
    user_code VARCHAR(40) NOT NULL,
    domain VARCHAR(100) NULL,
    expire_date DATETIME NOT NULL,
    used_date DATETIME NULL
);

CREATE TABLE gica_ai_session (
    token CHAR(48) NOT NULL PRIMARY KEY,
    company_code VARCHAR(40) NOT NULL,
    user_code VARCHAR(40) NOT NULL,
    domain VARCHAR(100) NULL,
    expire_date DATETIME NOT NULL
);