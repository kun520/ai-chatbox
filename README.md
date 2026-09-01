# LangGraph RAG 助手

这是对原 Flask/Vanna/ChromaDB 项目的独立重构版本。后端使用 FastAPI，智能体由 LangGraph 编排，模型通过 LangChain 的 OpenAI 兼容接口接入；向量数据库选用 **Qdrant**（本地持久化模式），不使用 ChromaDB。

## 架构

`上传 TXT/MD/PDF → 切分 → BGE Embedding → Qdrant → LangGraph 工具节点 → 兼容 OpenAI 的聊天模型 → API`

LangGraph 会让模型在需要时函数调用以下工具：`search_knowledge_base`（RAG 检索）、`get_current_time`、`calculate`、`get_ocean_job_summary`（可选的安全业务汇总查询）。工具调用记录会在 `/api/chat` 的 `tool_calls` 字段返回。每个 `thread_id` 在当前进程内都有自己的会话记忆。

## 安装与启动

要求 Python 3.11+。在 PowerShell 中执行：

```powershell
C:\Users\Administrator\AppData\Local\Programs\Python\Python311\python.exe -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

编辑 `.env`，填入 `OPENAI_API_KEY`。DashScope 用户可保持默认 `OPENAI_BASE_URL`，并将 `CHAT_MODEL` 修改为已开通的模型。启动：

```powershell
python main.py
```

打开 `http://127.0.0.1:8000/docs` 即可使用 Swagger UI。

## API 示例

```powershell
# 上传知识库文件
curl.exe -X POST http://127.0.0.1:8000/api/documents -F "files=@D:\docs\员工手册.pdf"

# 发起对话；模型会自行决定是否 function calling
curl.exe -X POST http://127.0.0.1:8000/api/chat -H "Content-Type: application/json" -d "{\"message\":\"员工手册中的年假规则是什么？\"}"
```

Qdrant 数据默认保存在 `data/qdrant`，可在 `.env` 中改为绝对路径。首次上传/检索会下载 embedding 模型。

如果需要保留旧项目的海运汇总能力，在 `.env` 的 `DATABASE_URL` 中设置 SQLAlchemy 连接串，例如 `mssql+pyodbc://user:password@host/database?driver=ODBC+Driver+18+for+SQL+Server`。模型只能调用固定的聚合函数，日期和业务类型通过参数绑定，不能生成或执行任意 SQL。

## LoRA 微调

LoRA 用于让模型学习稳定的回答风格或专业任务格式；知识更新应继续通过 RAG，而不是反复微调。准备 JSONL，每行含 `instruction`、可选 `input`、`output`，格式见 [data/train.example.jsonl](data/train.example.jsonl)。需要 NVIDIA GPU 和匹配的 CUDA PyTorch：

```powershell
python scripts/finetune_lora.py --model Qwen/Qwen2.5-3B-Instruct --dataset data/train.jsonl --output artifacts/lora-adapter
```

该命令产出 PEFT adapter，不会覆盖基座模型。若要在在线服务中使用 adapter，需要将其合并或由模型推理服务（如 vLLM）加载；随后把服务地址填入 `OPENAI_BASE_URL`。

## 安全说明

旧版 `config.py` 曾包含明文凭据。请立即轮换其中出现过的模型密钥和数据库口令；本重构代码不读取它们，也不会把任何密钥写入仓库。
