# ENTRY / SHIFT运行手册

更换班次或复算派单时使用。先确认 `/health` 返回 `ok`，再检查以下入口和凭证中的 `run_id`。

| 文档或路由 | 用途 |
|---|---|
| `sample_data/entry_rotations_sample.json` | 同时提供拟合、校准、回放和当班的样例 |
| `GET /api/venuegate/overview` | 默认额度和样例处置 |
| `POST /api/venuegate/run` | 用 `capacity` 和 `strategy` 调整派单，也可同时提供 `records`、`as_of` 与 `late_actuals` |
| `GET /api/venuegate/stages/<环节>` | 样例的分环节核对，可传相同额度、策略 |
| `POST /api/venuegate/handover/sign` | 按 `book_id`、`content_digest`、`signer` 签收交接清册 |
| `GET /api/venuegate/handover/<book_id>` | 查询清册签收记录 |

导入 JSON 对象时 `records` 为 1–2500 条单据，`as_of` 为整数工日；默认第 96 日。额度接受 1–60，策略接受 `balanced` 或 `focus`。入站异常保留于第一环节。整批缺少成熟窗口时响应 422 并给出原因。

`late_actuals` 为交班前补到的迟到实绩数组，每项 `{key, outcome, result_day}`。迟到实绩只改交接清册的承接额与版次，不改写已签发的当班凭证（`run_id` 不变）；重跑同一班返回同一 `book_id`，不新增清册。硬规则未解除单始终保留现场补证要求，不占下一班工位。封存裁决为 `WAIT_FOR_MATURITY`（仍有单实绩未成熟）、`CAPACITY_SHORTFALL`（承接量超过下一班工位）或 `SEAL_ON_TIME`（可签收）。

```sh
docker compose exec -T app python -m venuegate.entry evaluate --input sample_data/entry_rotations_sample.json --capacity 9
docker compose exec -T app python -m venuegate.entry evaluate --input sample_data/entry_rotations_sample.json --late-actuals late.json
```

在网页筛选单号、作业区或原因，点击结果中的单号查看完整字段与处置证据。「值班交接」环节列出承接清册（含承接依据、当班特征与预测区间、转人工原因）、交接前后工位变化、迟到实绩调整和封存裁决依据；可签收时填写签收人提交。下载 JSON 可检视结果、对照原始资料摘要和模型特征版本。
