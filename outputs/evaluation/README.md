# 外部证据评估包

此目录是对真实样本、合法导出的外部检测器结果和盲审记录的离线汇总入口。它**不会**登录、调用、绕过或模拟任何外部检测器；Mock 流程和本地启发式也不构成外部证据。

当前状态：`release_gate=blocked`。仓库没有至少 10 个已授权、可追溯的 manifest 样本及完整证据包（合法外部检测器导出和五份有效盲审）。因此不得把本项目描述为降低任何外部检测率。

## 填写与运行

三个 `.example.csv` 都是刻意留空的可填写模板，不能被视作检测器或盲审事实。复制它们到受控的本地位置后，只填写有授权的样本和你已合法导出的结果：

```bash
# 从仓库根目录运行
backend/.venv/bin/python backend/tools/evaluate_corpus.py \
  --manifest outputs/evaluation/sample_manifest.example.csv \
  --detectors outputs/evaluation/external_detector_results.example.csv \
  --blind-review outputs/evaluation/blind_review.example.csv \
  --out /tmp/evidence-report
```

空模板会正常生成 `/tmp/evidence-report/evidence_report.json` 和 `.md`，并打印 `release_gate=blocked`。要达到最低审阅门槛，必须同时具备：至少 10 篇唯一、完整且 SHA-256 可校验的授权样本；至少 3 个外部检测器各自覆盖**全部有效 manifest 样本**的完整 before/after 配对（ISO 时间戳和 `http/https` 导出链接均有效，且无重复行）；以及至少 5 份唯一、引用 manifest 样本、分数为有限数值的盲审。满足这些验证门槛只会得到 `ready_for_review`，仍需独立审查，不能自动构成效果承诺。

## CSV 合同

| 文件 | 必需列 |
| --- | --- |
| `sample_manifest` | `sample_id,origin_type,field,language,source_sha256` |
| `external_detector_results` | `sample_id,detector,measured_at,before_rate,after_rate,evidence_url` |
| `blind_review` | `sample_id,reviewer_id,before_score,after_score,notes` |

`origin_type` 只接受以下可验证授权语义：`authorized_test_fixture`、`user_authorized`、`licensed_corpus`、`public_domain`；`UNAUTHORIZED` 或任意其他值都会阻断发布门。CSV header 的列集合和顺序必须与上表完全一致，每一行也必须具有精确列宽，不能用额外单元格隐藏数据。

`before_rate` 和 `after_rate` 必须是 0–100 的有限数值。`evidence_url` 只接受不含 userinfo 的 `http/https` URL；query 与 fragment 的参数键会先忽略大小写及分隔符再检查，拒绝 `token`、`api_key`、`x-api-key`、`client_secret`、`access_token`、`authorization`、`X-Amz-Credential`、`X-Amz-Signature`、`password`、`secret` 等敏感参数。被拒绝的 URL 不会进入错误或报告。报告的动态标识符采用安全字符集并限长，不能注入 Markdown 图片或链接。

报告同时逐 detector 和顶层逐论文（跨 detector）使用原始浮点值计算 `before_rate - after_rate` 的百分点变化、平均数、中位数、缺失值、配对样本量和近似 95% 置信范围，仅在最终展示时舍入。少于两个配对时置信范围不可估计。JSON 与 Markdown 输出路径必须不同，也不能覆盖三个输入 CSV；校验同时考虑已存在文件的 `samefile` 身份，以及同父目录下 NFC Unicode 规范化与大小写折叠后的等价文件名。评估后、原子替换前会再次校验，单个报告文件通过同目录临时文件原子替换。该描述性汇总不推断普遍效果；请保留每条 `evidence_url` 指向的合法导出证据，并不要向仓库提交论文正文、Cookie、API key 或检测器账号信息。
