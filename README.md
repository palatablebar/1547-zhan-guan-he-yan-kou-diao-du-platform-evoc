# 展馆核验口调度台

场馆票务值班长用这套工作台处理展馆入场人数泊松预测与核验增岗。进入工作台可调整本班复核额度，查看每张半小时批次的预测、命中规则和处置，导出单班可复算记录。

## 本地运行

```sh
docker compose up -d --build
```

访问 `http://127.0.0.1:18646`。样例是可复算的模拟班次，涵盖正常历史、较迟回执、最新冲突版、缺测单和临时分区。

```sh
docker compose exec -T app python -m venuegate.entry evaluate --capacity 8 --strategy focus
docker compose exec -T app python -m venuegate.entry evaluate --input sample_data/entry_rotations_sample.json --late-actuals sample_data/late_actuals_sample.json
docker compose exec -T app pytest -q
docker compose down --remove-orphans
```

交班环节（值班交接）对候补、人工判读和暂停单逐张裁决，生成可签收交接清册：列明承接单、当班特征与预测区间、下一班可用工位和转人工原因。硬规则未解除单保留现场补证要求且不占工位；交班前补到的迟到实绩只修订承接额与清册版次，当班已签发凭证保持原样；重跑同一班返回同一清册编号。临近交班按实绩成熟度与硬规则状态裁决按时封存或等待补齐，承接量与剩余工位逐区对账。

[字段和时间窗](docs/SPEC.md) · [模块与回归表](docs/DEPTH.md) · [HTTP 与自备数据](docs/RUNBOOK.md)
