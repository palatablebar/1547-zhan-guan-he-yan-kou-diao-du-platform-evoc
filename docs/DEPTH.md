# 展馆核验口调度台验证目录

AI/ML · 传统ML · 中型

修改业务链路时先检查受影响模块的测试，再运行整套 `pytest`。回归记录须能够定位到具体单据或计算值。

## 功能模块

| 编号 | 功能 | 核对内容 | 核心文件 | 独立测试 |
|---|---|---|---|---|
| M1 | 入口排班 | 单据版次与隔离 | `src/venuegate/entry_rotations/service.py` | `tests/test_entry_rotations.py` |
| M2 | 预约批窗 | 截止日和成熟标签 | `src/venuegate/ticket_windows/service.py` | `tests/test_ticket_windows.py` |
| M3 | 到场因子 | 原始数据到特征 | `src/venuegate/arrival_exposure/service.py` | `tests/test_arrival_exposure.py` |
| M4 | 到场人数 | 训练及可重复推断 | `src/venuegate/visitor_counts/service.py` | `tests/test_visitor_counts.py` |
| M5 | 入场回放 | 回放误差及可信区间 | `src/venuegate/gate_backtest/service.py` | `tests/test_gate_backtest.py` |
| M6 | 入口偏移 | 差异定位和外推审查 | `src/venuegate/venue_shift/service.py` | `tests/test_venue_shift.py` |
| M7 | 核验分派 | 硬规则与额度分配 | `src/venuegate/usher_capacity/service.py` | `tests/test_usher_capacity.py` |
| M8 | 值班登记 | 单据及额度证据 | `src/venuegate/entrance_register/service.py` | `tests/test_entrance_register.py` |
| M9 | 值班交接 | 承接清册、封存裁决与工位对账 | `src/venuegate/shift_handover/service.py` | `tests/test_shift_handover.py`、`tests/test_handover_api.py` |

## 深度登记

| 编号 | 边界 | 判断 | 处理位置 | 测试定位 |
|---|---|---|---|---|
| TRAP-14 | 同版不同读数 | 两条都隔离，换序结论一致 | `src/venuegate/entry_rotations/service.py` | `tests/test_entry_rotations.py::test_conflicting_same_version_is_order_independent` |
| TRAP-19 | 多个规则或外推标记重叠 | 硬约束优先，保留全部命中码 | `src/venuegate/usher_capacity/service.py` | `tests/test_usher_capacity.py::test_hard_rule_precedes_outside_reference` |
| TRAP-23 | 标签落在窗口的终点 | 终点进入隔离段，窗口为半开区间 | `src/venuegate/ticket_windows/service.py` | `tests/test_ticket_windows.py::test_half_open_days` |
| TRAP-32 | 大偏移细方差与常数列 | 中心化后累加，常数列尺度为一 | `src/venuegate/arrival_exposure/service.py` | `tests/test_arrival_exposure.py::test_cancellation_safe_scaling` |
| TRAP-42 | 拟合窗口后才回传结果 | 依标签成熟时间屏蔽，未来数据不参与拟合 | `src/venuegate/ticket_windows/service.py` | `tests/test_ticket_windows.py::test_mature_label_cannot_cross_partition` |
| TRAP-43 | 回放没有成熟记录 | 记录未定义状态，避免以零误差替代 | `src/venuegate/gate_backtest/service.py` | `tests/test_gate_backtest.py::test_no_outcome_gets_undefined_metrics` |
| TRAP-44 | 校准样本不足 | 分派前转人工判读并保留原因 | `src/venuegate/gate_backtest/service.py` | `tests/test_gate_backtest.py::test_empty_calibration_requires_review` |
| TRAP-53 | 单条推断与混批 | 复用冻结参数，各条估计完全一致 | `src/venuegate/visitor_counts/service.py` | `tests/test_visitor_counts.py::test_input_batch_invariance` |
| TRAP-54 | 特征版本与模型不配对 | 拒绝继续推断并要求重拟合 | `src/venuegate/visitor_counts/service.py` | `tests/test_visitor_counts.py::test_mismatched_model_input_version_fails` |
| TRAP-61 | 重跑同一班生成新清册 | 清册身份由班次/凭证/策略派生，重跑同 book_id 同摘要 | `src/venuegate/shift_handover/service.py` | `tests/test_shift_handover.py::test_rerun_same_shift_never_creates_new_book` |
| TRAP-62 | 硬规则单被迟到实绩解除并占工位 | 硬规则未解除始终 RULE_HOLD，保留现场补证且工位为 0 | `src/venuegate/shift_handover/service.py` | `tests/test_shift_handover.py::test_hard_rule_holds_keep_field_evidence_and_never_consume_seats` |
| TRAP-63 | 临近交班按时封存还是等结果 | 按实绩成熟度与硬规则状态裁决：未成熟 WAIT_FOR_MATURITY，核清且无缺口 SEAL_ON_TIME | `src/venuegate/shift_handover/service.py` | `tests/test_shift_handover.py::test_sealing_waits_when_actuals_immature_and_seals_on_time_when_cleared` |
| TRAP-64 | 承接量与剩余工位对不上 | 总额守恒 `capacity = carry_demand + next_available`，分区缺口显式列示 | `src/venuegate/shift_handover/contracts.py` | `tests/test_shift_handover.py::test_tally_conserves_seats_and_matches_remaining_positions` |
