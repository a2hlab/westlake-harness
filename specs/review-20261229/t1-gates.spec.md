spec: task
name: "Require fresh and complete device evidence"
inherits: project
---
## 意图
在汇总前验证本次执行的状态与证据，确保重试、断连和设备查询失败时不会误删应用或产生错误的通过结论。
## 已定决策
- 将设备包查询的未知结果单列，严格模式按层检查明确通过的集合。
- 区分通过率和以独立真值计算的精确率，缺少数据时不得报满分。
## 边界
### 允许修改
- device/**、probes/security_audit.py、tests/**、tools/spec-checks/tests/review_gates.rs
### 禁止
- 不触碰用户应用、旧成绩或线上设备。
## 完成条件
场景: 缺少设备证据
  测试: review_device_gates
  Given failed device commands and unavailable labels
  When aggregating functional journeys and audit results
  Then unknown states never grant cleanup or a passing verdict
场景: 重放已有结果
  测试: review_device_gates
  Given a previous success and a failed current process
  When the parent runner aggregates a new scorecard
  Then the stale result is excluded and the gate fails
