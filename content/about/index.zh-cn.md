---
title: "关于"
date: 2026-12-11
draft: false
---

# 宋德华 · Go 后端与 Agent 工程实践

我是后端工程师，主要使用 **Go**，关注高并发服务、分布式数据一致性、异步消息处理和 AI Agent 的工程落地。比起只介绍一个组件的用法，我更愿意把**问题的触发条件、技术边界、取舍依据和可复现验证**放在一起讨论。

这里记录 Go 后端、分布式系统和 AI 应用开发中的技术思考，重点关注设计约束、故障场景和工程实现。

## 代表文章

- [Redis 分布式锁：为什么锁过期后，旧任务仍能写入？](/posts/redis-lease-fencing/) — 讨论 Lua 原子操作、租约续期、重入、主从切换与 Redlock，并通过 10 组 Go 模型测试分析锁失效后的行为。
- [Agent 工具调用幂等：请求键与业务操作 ID 为什么要分开？](/posts/agent-approval-idempotency/) — 版本校验、回执重放、事务与外部副作用的可靠性设计。

## 关注的工程主题

**Go 与运行时**：goroutine 生命周期、并发安全、pprof、性能分析与资源规划。

**分布式系统**：Redis、MySQL、Kafka、状态机、幂等、消息重试、故障恢复与一致性约束。

**Agent 工程**：模型与工具协议、上下文和状态管理、RAG 检索、工具调用、审批安全、可观测性和发布评估。

## 联系与代码

- [GitHub · songdehuacool](https://github.com/songdehuacool)
- [公开的 Go 协议时序实验](https://github.com/songdehuacool/songdehuacool.github.io/tree/main/examples/redis-lease-lab)

如果你发现文章中的前提不成立，欢迎带着最小复现、源码版本或反例在对应 GitHub 仓库中交流。优秀的技术讨论应该能回答“**哪些场景下，这个方案会失效？**”。