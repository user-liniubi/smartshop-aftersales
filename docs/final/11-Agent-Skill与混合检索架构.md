# SmartShop AI Agent Skill 与混合检索架构

## 1. 设计目标

本次升级把原有“后端状态机 + 有限 Tool Calling”扩展为可持久化、可审计、可评测的受控 Agent：

```text
LangGraph StateGraph
  ├── 意图与槽位节点
  ├── 业务状态机节点
  ├── Skill 候选路由
  ├── 订单 / 商品 / 政策 / 进度分支
  └── 回答、建单或人工接管
```

LLM 仍只负责语义理解、有限选择和解释。身份、订单事实、售后资格、金额、事务、权限和最终业务动作继续由确定性系统控制。

## 2. Skill Registry

Skill 契约包含：

- `name`：稳定能力标识；
- `version`：能力版本；
- `arguments_model`：Pydantic 参数模型；
- `risk_level`：`read_only`、`requires_confirmation` 或 `backend_only`；
- `allowed_roles`：允许执行的角色；
- `exposed_to_model`：是否允许模型自主选择；
- `handler`：调用领域服务的执行入口。

当前能力：

| Skill | 风险 | 模型可选 | 领域服务 |
|---|---|---:|---|
| `order_lookup` | read-only | 是 | `OrderService` |
| `product_lookup` | read-only | 是 | `ProductService` |
| `policy_grounding` | read-only | 是 | `RAGService` |
| `after_sales_eligibility` | backend-only | 否 | `AfterSalesEligibilityService` |

模型不能提交 `user_id` 或其他可信上下文。执行器从认证请求和会话归属中注入身份。每次执行写入 `tool_invocations`，额外记录 Skill 版本、风险等级、引用数量、依据状态和是否需要确认。

## 3. LangGraph 与持久化

每个聊天会话使用 `chat:{session_id}` 作为 LangGraph `thread_id`。Checkpoint 存入业务数据库：

- `graph_checkpoints`：Checkpoint 主记录；
- `graph_checkpoint_blobs`：各状态通道的序列化值；
- `graph_checkpoint_writes`：节点写入和恢复顺序。

工作流节点失败重试、人工接管和迟到 AI 响应仍由现有 `control_version`、条件更新和事务约束保护。LangGraph 负责流程恢复和编排，不拥有业务审批权。

## 4. 混合检索

### 4.1 召回

```text
问题
├── BGE 向量 → Chroma
└── 中文字符二元组 BM25 → 原始 Chunk
       ↓
    RRF 融合
       ↓
 可选 BGE Cross-Encoder
       ↓
   Top-K 证据与引用
```

BM25 使用中文二元组和 ASCII 词元，不引入额外搜索集群。向量候选先通过相似度阈值；词面候选至少需要足够的中文重叠，降低“只命中库存、政策”这类通用词造成的误召回。

### 4.2 精排

`RAG_RERANKER_ENABLED=true` 时启用 `BAAI/bge-reranker-base`。默认关闭，避免开发环境首次运行额外下载模型。精排器不可用时仍可使用 RRF 结果。

### 4.3 评测

固定评测在 Hit@3/5、拒答率和任务成功率之外增加：

- `MRR@5`：第一个正确来源的平均倒数排名；
- `nDCG@5`：多来源排序的位置折损。

指标仍只代表固定演示集，不能外推为生产准确率。

## 5. 可观测性

链路包含三层观测：

1. 请求日志：`X-Request-ID`、路径、状态和总耗时；
2. Langfuse/OpenTelemetry Span：意图、Skill、检索、模型生成和 Agent 轮次；
3. Prometheus 指标：Skill 调用、检索模式、拒答、模型成功/失败和检索延迟。

可选启动：

```powershell
docker compose --profile observability up -d prometheus grafana
```

## 6. SSE 与模型降级

`POST /chat/sessions/{id}/messages/stream` 先返回 `accepted`，完成一轮业务处理后返回 `completed`。真实 token 级流式生成尚未实现，当前实现提供可扩展的 SSE 状态协议。

DeepSeek 调用支持有限重试。配置 `DEEPSEEK_FALLBACK_MODEL` 后，主模型在重试耗尽后切换兼容模型；最终失败仍按原逻辑降级为人工接管。

## 7. 边界

- 不是自主多 Agent；
- 模型不能直接执行资格计算、优惠授权、退款或任意 SQL；
- Skill 审计不能替代业务事实和审批记录；
- LangGraph Checkpoint 不能替代 `control_version` 和数据库事务；
- BGE Reranker 与 Langfuse 需要额外模型或密钥，默认保守关闭；
- 当前 SSE 是状态事件协议，不是逐 token 生成。
