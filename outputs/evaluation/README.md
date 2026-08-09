# 外部证据评估包

此目录是对真实样本、合法导出的外部检测器结果和盲审记录的离线汇总入口。它**不会**登录、调用、绕过或模拟任何外部检测器；Mock 流程和本地启发式也不构成外部证据。

当前状态：`release_gate=blocked`。仓库目前只有 `outputs/test-fixtures/light_field_control_ai_generated_v1.docx`，没有可用的十篇样本清单、合法外部检测器导出或五份盲审。因此不得把本项目描述为降低任何外部检测率。

## 填写与运行

三个 `.example.csv` 都是刻意留空的可填写模板，不能被视作检测器或盲审事实。复制它们到受控的本地位置后，只填写有授权的样本和你已合法导出的结果：

```bash
cd /Users/qianfufu/Desktop/skills_distill/backend
.venv/bin/python tools/evaluate_corpus.py \
  --manifest ../outputs/evaluation/sample_manifest.example.csv \
  --detector-results ../outputs/evaluation/external_detector_results.example.csv \
  --blind-reviews ../outputs/evaluation/blind_review.example.csv \
  --json-output /tmp/evidence-report.json \
  --markdown-output /tmp/evidence-report.md
```

空模板会正常生成 JSON 和 Markdown，并打印 `release_gate=blocked`。要达到最低审阅门槛，必须同时具备：10 篇唯一样本、至少 3 个外部检测器的配对 before/after 结果，以及至少 5 份填写完整的盲审。满足这些数量门槛只会得到 `ready_for_review`，仍需独立审查，不能自动构成效果承诺。

## CSV 合同

| 文件 | 必需列 |
| --- | --- |
| `sample_manifest` | `sample_id,origin_type,field,language,source_sha256` |
| `external_detector_results` | `sample_id,detector,measured_at,before_rate,after_rate,evidence_url` |
| `blind_review` | `sample_id,reviewer_id,before_score,after_score,notes` |

`before_rate` 和 `after_rate` 必须是 0–100 的数值。报告逐论文与逐 detector 计算 `before_rate - after_rate` 的百分点变化、平均数、中位数、缺失值、配对样本量和近似 95% 置信范围。该描述性汇总不推断普遍效果；请保留每条 `evidence_url` 指向的合法导出证据，并不要向仓库提交论文正文、Cookie、API key 或检测器账号信息。
