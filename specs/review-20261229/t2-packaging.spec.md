spec: task
name: "Verify the distributed scanner and v2 layout"
inherits: project
depends: [t1-gates]
---
## 意图
从标准 wheel 启动扫描器，核实 v2 与原版目录均可发现实际加载点，避免缺少数据时显示零缺口。
## 已定决策
- 将扫描器运行时数据纳入 wheel。明确标记空扫描和未知布局。
## 边界
### 允许修改
- harness/**、pyproject.toml、tests/**、tools/spec-checks/tests/review_gates.rs、benchmark/2026-12-29-review/**、README.md、.octos/**
### 禁止
- 不修改历史证据文件或发布构建包。
## 完成条件
场景: 生产源码扫描
  测试: review_scanner
  Given a v2 production tree with a pristine reference copy
  When computing expected runtime loads
  Then only production loads are collected and empty coverage is explicit
场景: 分发包启动
  测试: review_scanner
  Given an isolated wheel built without network access
  When running the installed console entry point
  Then the help command succeeds with the required scanner data
