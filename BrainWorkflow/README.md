# BrainWorkflow

面向 WorldQuant BRAIN 的本地 Alpha 研究与经验积累系统。

**脚本先发现弱信号，AI 解释并逐轮拓展经济假设；脚本编译、真实回测、精修和检查。最终 Alpha 提交另行授权。**

## 当前功能

- Windows 桌面 Console：React / TypeScript 前端、Python 本地后端、pywebview / WebView2 宿主，使用 PyInstaller 构建 EXE。已有安装可点击启动，不要求用 CLI 操作日常研究。
- 研究目标：保留 Option Cards，由用户选择方向与范围；资源在规划时通过只读 MCP 查询，卡片名称不证明当前活动资格。
- Multiplier 自选范围：选择 Region / Delay / Universe；AI 通过兼容 CNHK 的只读 MCP 查询该范围资源，不再先抓取、编译整库字段。倍率适用条件由用户判断。
- 唯一实盘研究入口：专业类型处理与特征工程 → 有限数据探针（单变量为主，少量交互）→ 实测弱信号 → Scout 每轮扩展一项经济假设，独立审计与必要消融，再编译与 WQ 检验。无信号自动换批，不启动理论模型。
- 独立任务与多路研究：每次 Start 创建区域 / Universe / Delay 命名的新任务；点击任务行切换，Stop 只影响所选任务。每任务可含多路实验，资源限制、去重与每日预算仍共享。
- 自动执行：回测、结果分支、Seed 筛选、有限 Repair、检查、候选记录及正常阶段转换无需逐关点击。
- 持久化恢复：计划、提交身份、结果、Stop、限流和错误均有本地记录，应用或聊天重启不等于重新开始研究。
- 本地经验维护：结束任务产出一份 `knowledge/researchreport/<任务ID>.md`，保留优化点、结果和错误；另行启动知识维护将报告总结为研究 Skill，不重建字段／算符库存。研究故障在任务内结束并记录，不自动发维护消息、不封锁其他任务。
- 执行包生命周期：脚本封装运行所需科学输入，完成后生成必要摘要、无损必要历史和退役回执，收集已验证的可回收输入。

这不是保证产生合格 Alpha 的工具。离线回归验证执行合同，不证明平台可用、经济因果或策略的未来收益。

## 完整研究路径

```mermaid
flowchart TD
    O[选择范围并 Start] --> F[只读资源与专业数据处理]
    F --> P[特征与脚本探针]
    P --> W[真实 WQ 回测]
    W --> A{有实测弱信号?}
    A -->|无，剩余预算| F
    A -->|有| S[Scout 假设与高层语义 IR]
    S --> V[独立经济审计、编译与对照消融]
    V --> C[真实 WQ 测量与反馈]
    C -->|经济增量且未达深度限制| S
    C -->|可精修| R[Seed 与诊断 Repair]
    C -->|证据不足| F
    R --> Q[基础检查与 SELF/PROD]
    Q -->|无合格且有预算| F
    Q -->|合格| T[保留证据，另行授权提交]
```

全流程共享原任务实际回测、模型 token 和时间上限；Stop、平台限流或未知 POST 不绕过。无候选结束不等于研究到提交成功。

### 1. 数据探针与 Scout

脚本用任务范围内的真实平台资源记录构造 Feature Cards，先处理 MATRIX/VECTOR、缺失值和尺度，再构造水平、变化、相对位置等有语义的特征。只有明确算符签名与数据含义可用的转换才进入相应准备配方；未知的 PIT、单位或覆盖率仍是未知，不能默认零填充或推测资质。探针主要为单变量，有限配额测试少量互作用，结果来自真实 WQ 服务器，不使用本地市场回测。无弱信号可换资源批次。

LLM 只读取当前任务反馈、必要平台元数据和研究 Skill。Skill 经开放、多标签分类索引按需读取，包含研究方法和具证据、适用边界的发现。历史报告不进入研究上下文；独立维护可人工或其他 AI 按 Schema 总结导入。Scout 提出自然语言假设及高层语义 IR，并说明原条件固定时为何新增变量、测量语义或决策条件影响收益。独立经济审计先检查合理性及证伪设计，然后编译合法表达式，使用相同设置与已测父节点比较，必要时先做明确消融。每次只生成一个经济分叉，不预生成整棵树；同一假设只尝试少量实现。证据不足轮换根假设且不重置预算。

详细使用见 [操作指南](docs/operations/user_workflow_manual.md)，知识与规则 Schema 见 [经验维护](docs/operations/research-experience.md)。

### 2. Seed 与 Repair

Seed 先满足硬门槛再按评分排序：默认 `Sharpe > 1.25`、`Turnover < 0.40`，并验证基础结果、比较周期和冻结策略，每路最多保留八个。平台最终提交检查是另一层条件，Seed 通过不等于可提交。

Repair 由脚本执行：

```text
冻结的数据特性 + 当前失败指标
→ 已批准规则及合法编辑
→ 有限算符 / 参数 / 设置候选
→ 去重与预算分配
→ 单因素回测
→ 接受、回退或停止
```

例如高换手优先测试平滑 / Decay，集中度问题测试权重限制。规则来源、合法类型、有限参数和接受条件都需要可追溯；不能更换核心字段或偷偷加入新的经济机制。新机制回到 Scout。

公开默认表覆盖指标响应、窗口、平滑、分布形状、归一化和中性化的有限诊断搜索。中性化选择必须来自实际平台 OPTIONS；算符必须有任务已返回的 REGULAR 签名。具体 AST 路径、指标目标、保护条件和结果均记录，**不是任意算符的通用优化器**。空间耗尽、没有合法新方案或触及限制时停止，并记录“当前规则空间未找到改善”，不声称经济机制已被否定。

### 3. 检查、记录与退役

先执行便宜的基础检查，符合条件后再做 SELF / PROD correlation，减少无意义请求。合格但未提交的 Alpha 保留身份、表达式 / 设置、指标与检查证据；只复用仍有效的证据，不把过期结果当通过。

脚本在冻结时生成自包含执行包。树、科学资源和脚本解析的特性随包固定；后续树 / Seed / Repair 不因全局知识库变化而漂移。Stop、共享预算、POST 对账、去重和检查有效性仍由各自模块动态管理。

只有树及派生 Seed / Repair 工作确实结束、记录已落盘且无待处理工作时才可退役。先生成并验证摘要与必要无损历史，再写退役回执，最后收集精确允许的输入。Pause、冷却、预算等待、未明 POST 或待检查工作不能触发退役；已退役历史只读，不授予 Resume 或最终提交权限。

## AI 与脚本的职责

| 模块 | 输入与输出 | 负责人 |
| --- | --- | --- |
| 特征与探针 | 当前资源 → 数据处理、特征、有限探针及真实 WQ 弱信号 | 确定性脚本；用户选择方向 |
| Scout | 实测父表达式与指标、按需 Skill → 一轮经济假设及语义 IR | 受限可插拔 LLM、独立审计 |
| 校验与编译 | 假设、字段与算符 → 合法表达式和冻结计划 | Schema、AST、类型与来源校验脚本 |
| 执行与分支 | 当前审计通过的经济分叉、真实回测 → 保留内核或继续研究 | 确定性脚本 |
| Seed / Repair | 指标、特性、有限规则 → 排序与接受 / 回退轨迹 | 确定性脚本；无临时模型方案 |
| 记录与退役 | 结果、身份、检查、完成证明 → 可读历史与可回收输入 | 持久化脚本 |
| 知识与规则维护 | 新原始资料、研究经验 → 编译资源、经验与变更建议 | 单独启动的维护流程；规则修改经确认 |

AI 的输出不是执行权限。它不能增加额度、覆盖 Stop、伪造检查通过或授权最终提交。程序无法编译计划时记录具体原因，不绕过合同自行补公式。

## 可靠性与交互边界

- 日常操作：选 Option Card → **Start**；需要暂停 → **Stop**。左右切换和阶段 / 树节点点击是查看状态，不是推进关卡。关闭窗口不等于 Stop。
- 启动范围直接显示在界面并绑定命令修订。普通 Genius/Osmosis 目标使用保存的精确 scope；Multiplier 在版本开关启用后接受用户选择，不要求自动判断主题资格。未绑定的 Power Pool 或未核实的比赛仍需独立维护，不会被替换成普通研究。创建任务前的合同故障也会落盘、去重并异步通知维护；旧任务 Resume 不依赖新选项。
- 正常批次、轮询、限流冷却、在途对账和有界恢复由脚本处理；无法恢复的问题持久化并通过去重事件通知维护，不进行模型心跳轮询。
- Stop 优先于旧 Start、回调和重启；暂停后 Start 使用原有授权，不悄悄替换任务或扩大限制。
- 每日共享 **4,000 次 simulation 提交尝试**，按 Asia/Shanghai 日历重置。Multisimulation 按子策略扣费；GET 不扣本地 simulation 额度，失败或未知 POST 不退款。平台配额、时长和恢复次数限制独立。
- 数据探针每路每批至多 48 个，并按剩余任务预算裁剪；绝不为凑数填重复策略。
- 未知 POST 先对账，不盲重发；未完成检查不能进入合格候选。平台 429 不会因为本地预算尚有余额而被忽略。
- 平台在线资料更新、规则修改、代码维护、预算扩展和最终 Alpha 提交不由普通研究操作隐含授权。

Multiplier 的 `multiplier_scope_version=1` 必须由已验证的部署启用，旧运行不会继承新权限。其采集子进程受 Stop、原始总时限和请求次数约束；本地多文件发布不在可强制终止的网络子进程中进行，已开始的发布可完成，但 Stop 后不得进入研究。详见[操作指南](docs/operations/user_workflow_manual.md)。

## 模块与目录

```text
BrainWorkflow/
├─ wqb/          Python 后端、规划、编译、回测、恢复与生命周期
├─ frontend/     React / TypeScript / Vite 桌面前端
├─ tests/        离线合同、恢复、生命周期及集成测试
├─ configs/      公开默认规则与示例；本地配置忽略上传
├─ scripts/      构建、验证及维护脚本
├─ docs/         五份当前操作与维护文档；历史版本在 Git 中
└─ launch-desktop.vbs / .cmd  产品点击入口
```

关键实现可按职责阅读：

- 规划：`preplanned_start.py`、`initial_research_planning.py`、`initial_model_worker.py`。
- 假设与编译：`hypothesis_design.py`、`hypothesis_template_compiler.py`、`semantic_contracts.py`、`template_binding.py`。
- 树与优化：`research_tree.py`、`tree_runtime.py`、`seed_policy.py`、`repair_search.py`、`configs/repair_rulebook.json`。
- 执行与恢复：`workflow_driver.py`、`runtime_control.py`、`daily_simulation_budget.py`。
- 执行包：`execution_package.py`、`execution_retirement.py`、`execution_package_lifecycle.py`。
- 应用：`console_api.py`、`desktop_application.py` 与 `frontend/`。

这些 Python 模块均位于 `wqb/`。Orchestrator 状态机、科学规则、资源准入和授权记账分离，局部更新不应顺带改变其他模块的权限。

## 使用与开发

已有本地部署：双击外层工作区的 `BrainWorkflow.vbs` / `.cmd`，或本目录的 `launch-desktop.vbs`。先选择方向再 Start；打开应用本身不启动研究。应用通过本地事件流及轮询同步状态，拒绝原因在界面内显示。

源码克隆**不包含**已安装 EXE、生产知识库、运行记录和个人配置，不能仅凭 Git clone 就声称真实研究可运行。首次部署需要按操作文档准备 Python 环境、研究 Skill、凭据及桌面构建；当前本地验收使用 Python 3.12。前端 Node / pnpm 约束与依赖版本见 `frontend/package.json` 和锁文件。

凭据仅通过环境变量 `WQB_USERNAME` / `WQB_PASSWORD` 等本地方式提供，禁止写进源码或提交。知识根可通过 `BRAIN_KNOWLEDGE_ROOT` 指定；实际 vault 与 `runs/` 放在仓库外的工作区。

从本目录按影响范围运行后端离线测试，例如本轮新启动与存储合同：

```powershell
python -m unittest tests.test_direct_knowledge tests.test_retrieval_start tests.test_current_knowledge_storage tests.test_compact_identity_history -q
```

前端开发检查（已准备依赖后，从 `frontend/` 运行）：

```powershell
pnpm typecheck
pnpm test
pnpm build
```

桌面构建入口为 `scripts/build_desktop.ps1`；构建不等于安装、激活或研究授权。维护验收还包括来源修订、离线回归、安装版本及 Console 动作 / 状态一致性检查。

## 仓库与本地资料边界

Git 保存代码、测试、公开规则、配置示例和设计 / 操作文档。**不上传实际知识库 raw/wiki/machine、私有研究记录、运行证据、凭据、本地配置、浏览器会话、依赖目录或构建产物。** 知识处理代码与公开示例仍是产品的一部分，不因知识库私有而移除。

知识维护将研究报告总结到 Skill；平台定义在每次规划中按需只读查询，不再抓取并编译整库库存。接口、门控与维护操作见 [Live MCP 使用说明](docs/operations/live-mcp-research.md)。

自包含树的自动退役已实现。当前知识维护避免重复整库库存与巨型报告；通用构建产物自动 GC 尚未实现，不能把一次性清理说成定期系统。本次按授权移除了旧运行依赖，只支持从当前资源重新开始；共享配额和去重事实不清零。构建后通过 `scripts/install_desktop.ps1` 安装，经 Git 同步后用 `scripts/prune_product.ps1` 审计清理；清理默认只预览，敏感目录仍需单独授权。

## 继续阅读

- [用户操作指南](docs/operations/user_workflow_manual.md)：按钮、状态、研究运行与维护边界。
- [工作流工具链](docs/operations/workflow-toolchain-map.md)：当前执行模块与输入输出。
- [AI 执行边界](docs/operations/ai-execution-boundary.md)：模型职责与脚本职责。
- [运行时长授权](docs/operations/runtime-renewal.md)：独立时长与 Stop 规则。
- [当前存储合同与清理结果](docs/operations/product-storage.md)。

本地维护先读外层唯一的 `AGENTS.md`、`milestone.md`、`todo.md`，再按模块定位代码。Git 同步、文档更新或应用打开都不自动授权真实回测及最终提交。
