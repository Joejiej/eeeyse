# 多 Agent 分工提示词：调研与改进建议

> 历史文档，已归档，内容停留在当时，不再更新。现行规范见仓库根目录的 `CONTRIBUTING.md` 与《总体规划》。
>
> 2026-11-25 · 对照对象：`eeeyse/agents/prompts/`（v0.5.0）
> 只提炼写法与模式，不照搬原文。

## 1. 调研对象与要点

| 来源 | 分工模式 | 值得借鉴的写法 |
|---|---|---|
| **Anthropic 多 Agent 研究系统**（博客 + 开源的 lead / subagent / citations 三份提示词） | 指挥者–执行者：主 Agent 规划并委派，子 Agent 并行调研，独立的引用 Agent 补出处 | ① 每次委派必须写清 **目标、输出格式、可用工具与来源、任务边界**，含糊的委派会导致重复劳动和理解偏差；② **按复杂度定工作量**（简单 1 个子 Agent、3–10 次工具调用；复杂才拆多个），并设硬上限；③ 明确 **何时停止**（收益递减即停、任务完成即停、接近上限即收尾）；④ **来源质量启发**：预测性措辞、营销话术、聚合站替代原始来源、匿名信源都要警惕；⑤ 来源冲突按 **时效、与其他事实一致性、来源质量** 裁决，解决不了交回上级；⑥ 子 Agent 是「智能过滤器」，回报 **精炼、完整、带存疑标记** 的结果；⑦ 注入 **当前日期**；⑧ 写作与引用分离：引用 Agent 不改原文、按完整论点引用、常识不引用；⑨ 给启发式而非死规则，配合护栏防止失控 |
| **CrewAI** | 每个 Agent = role / goal / backstory；任务 = description / expected_output / 指派 | ① 角色要具体（如「资深数据研究员」），目标是可检验的具体目标，背景简短且服务于专长；② **每个任务都写 expected_output**；③ 默认不允许委派，确需协作时才打开；④ 给时效类任务注入日期 |
| **MetaGPT** | 把人类团队的 SOP 写成提示词流水线：产品经理 → 架构师 → 项目经理 → 工程师 → 测试 | ① 角色档案 = **名称、定位、目标、约束**；② 角色之间 **交接结构化文档而不是聊天**，每份文档有固定章节，下游拿到的输入完整可预期，避免「传话游戏」式失真；③ 每份文档末尾有 **「Anything UNCLEAR」** 一栏；④ 共享消息池 + **按角色订阅**：每个角色只关注与自己相关的消息类型，依赖齐全才开始；⑤ 可执行反馈：写完就跑测试，失败带着记忆重试，最多 3 次 |
| **ChatDev** | 指导者 / 执行者两两对话，按阶段串成「对话链」 | ① 双方系统提示词对称，都写明：子任务目标、自己的角色、可用工具、沟通规则、**终止条件**、约束；② 防止三种失败：**角色反转、重复指令、替对方作答**；③ 终止：连续两轮无实质变化或 10 轮即止，达成一致时用固定标记（如 `<SOLUTION>`）开头；④ **沟通去幻觉**：执行者在给答案前，先就缺失的具体信息反问（例如「缺的是哪个依赖的确切名称」），一次解决一个问题；⑤ 阶段间只传递 **提炼后的结论**，不传全文记录 |
| **OpenAI Agents SDK** | 交接（handoff）以工具形式出现，如 `transfer_to_refund_agent` | ① 每个可交接对象有一句 **「什么时候交给我」** 的描述，帮助模型选对；② 交接时可附带结构化元数据（原因、优先级、摘要）；③ 用过滤器控制下一个 Agent 看到多少历史，或把历史压缩成摘要；④ 官方建议在每个 Agent 的提示词开头写明它处于多 Agent 系统中、如何交接 |
| **本地日报中的项目** | SoduWork：一个模型干活、**另一个模型按验收标准评审**，不过就退回并附原因；ECC：计划 → 测试 → 实现 → **以全新上下文自审** → 验证 → 记忆 → 改进；Orca：大任务交给一个 Agent 拆分、派给子 Agent 并汇总；Hermes：复杂任务后自动沉淀技能；AutoGPT：一位协调者（Otto）召集专家，用户也可直接找专家谈 | ① 每个任务带 **验收标准**；② 评审用 **不同模型 / 全新上下文**，避免自我认同；③ 用户可绕过协调者直接与专家对话（与我们的讨论群一致） |

## 2. 现有提示词（v0.5.0）的差距

| # | 差距 | 参考 |
|---|---|---|
| G1 | 主管会「派活」，但没有规定 **委派任务书** 必须包含什么 | Anthropic、ChatDev |
| G2 | 没有 **工作量与停止规则**：专家日评挑 3–5 个之外，讨论轮数、互询深度、重试次数都没写进提示词 | Anthropic、ChatDev、MetaGPT |
| G3 | 各角色没写 **读什么、产出什么、交给谁**（订阅关系），交接靠默契 | MetaGPT |
| G4 | 结构化输出缺 **「待澄清 / 存疑」** 字段，也没有 **状态字段**（完成 / 需要输入 / 受阻） | MetaGPT、ChatDev |
| G5 | 缺 **来源质量启发** 与 **冲突裁决规则**（对分析、专家最重要） | Anthropic |
| G6 | 没有注入 **当前日期**、当前模块等运行时上下文 | Anthropic、CrewAI |
| G7 | 讨论群里没有 **防角色反转 / 替人作答** 的约束与终止标记 | ChatDev |
| G8 | 缺 **「什么时候找我」** 的一句话路由描述，主管选人全凭职责段落推断 | OpenAI Agents SDK |
| G9 | 审校兼做引用核对，但输出没要求 **逐条引用原文定位**，难以复核 | Anthropic CitationAgent |
| G10 | 没要求评审与被评审 **用不同模型**（设置层面的建议） | SoduWork、ECC |

## 3. 改进建议（按优先级）

> 状态：P1 与 P2 已在 v0.6.0 落地；P3 待做。

**P1 · 立即可做（只改提示词）**
1. `_common.md` 增加 `<team_roster>`：每个角色一句「什么时候找我」（G8）。
2. `_common.md` 增加 `<task_protocol>`：所有 Agent 间任务的输入输出约定——任务书包含 **目标、背景、输入与可信来源、输出格式、边界、完成标准**；回报统一带 `status`（done / needs_input / blocked）、`open_questions`、`flags`（存疑点）；缺少关键信息时 **先提具体问题，不猜测**（G1、G4）。
3. 主管增加 `<delegation_brief>` 模板与 **工作量规则**：单角色能完成的不拆分；讨论最多 6 轮；互询最多转一次；重试最多 2 次；任务完成或收益递减即停（G1、G2）。
4. 每个角色增加 `<inputs>` / `<outputs>`：读哪些任务类型、产出什么、交给谁（G3）。
5. 分析、专家增加 `<source_quality>` 与 `<conflicts>`：单日暴涨先看是否持续、营销与预测措辞要标注、以原始资料为准；冲突按时效 → 一致性 → 来源质量裁决，解决不了标记出来（G5）。
6. `_common.md` 增加 `<discussion_rules>`：只以自己的角色发言、不替其他角色作答、一次只提一个具体问题、达成结论时以「结论：」开头（G7）。
7. 审校输出改为 **逐条声明 + 原文引用**，找不到原文的标为 unsupported（G9）。

**P2 · 需要少量代码**
8. runner 在系统提示词末尾注入 `<runtime_context>`：当前日期时间、模块、任务类型、任务编号（G6）。
9. 结构化任务统一外层信封：`{"status", "result", "open_questions", "flags"}`，由 runner 校验（G4）。

**P3 · 设置与流程**
10. 设置页提示：编辑与审校、专家与审校尽量用 **不同模型**（G10）。
11. 评估：按 Anthropic 的做法，先用约 20 条真实问答 / 日评样本 + 评分细则（准确性、出处、完整性、简洁）做回归集，提示词每次修改都跑一遍（与 `docs/设计/EVALUATION.md` 一致）。

## 4. 来源

- Anthropic Engineering：How we built our multi-agent research system — https://www.anthropic.com/engineering/multi-agent-research-system
- Anthropic claude-cookbooks：`patterns/agents/prompts/`（research_lead_agent、research_subagent、citations_agent）— https://github.com/anthropics/claude-cookbooks/tree/main/patterns/agents/prompts
- CrewAI 文档：Agents — https://docs.crewai.com/en/concepts/agents
- MetaGPT 论文 — https://arxiv.org/abs/2308.00352
- ChatDev 论文 — https://arxiv.org/abs/2307.07924
- OpenAI Agents SDK：Handoffs — https://openai.github.io/openai-agents-python/handoffs/
- 本地日报数据中的 README 摘录：SoduWork、ECC、Orca、Hermes Agent、AutoGPT
