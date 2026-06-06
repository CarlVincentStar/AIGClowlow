# 改写→检测→再改写循环策略（Rewrite-Detect-ReRewrite Loop）

> **前置条件**：第三方降 AIGC API 同时提供 `detect` 接口（返回 AIGC 概率分数），本策略才生效。
> 若第三方仅提供 `rewrite` 接口（无 detect），则退化为"改写 → quality_check.py 自检 → 重试"的简化循环。
>
> **设计目标**：在可控的成本和时间内，通过"改写→检测→定向再改写"的闭环迭代，将单段的 AIGC 检测率稳定压到目标阈值以下。
>
> **给 Codex 的集成位置**：`services/task_runner.py` 的 `rewrite_segment()` 方法中，替代单纯的"调用一次 → 失败重试"逻辑。

---

## 1. 核心循环流程

```
┌─────────────────────────────────────────────────────────────────┐
│                  rewrite_segment(segment, options)                │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
              ┌──────────────────────────────┐
              │ 1. 调用 RewriteProvider.rewrite() │
              │    → 得到 rewritten_text         │
              └──────────────────────────────┘
                              │
                              ▼
              ┌──────────────────────────────┐
              │ 2. quality_check.py 快速自检    │
              │    → 红线/原意/可读性/统计层    │
              └──────────────────────────────┘
                              │
                    ┌─────────┴─────────┐
                    │   自检通过？        │
                    └─────────┬─────────┘
                    Yes       │        No
                    │         │         │
                    ▼         │         ▼
              ┌──────────┐   │   ┌──────────────────┐
              │ 3a. 有   │   │   │ 3b. 致命红线？     │
              │ detect?  │   │   └────────┬─────────┘
              └────┬─────┘   │       Yes  │     No
               Yes │  No     │        │   │      │
               │   │   │     │        ▼   │      ▼
               ▼   │   ▼     │   ┌────────┐│ ┌──────────┐
          ┌────────┐│ ┌────────┐ │ FAIL   ││ │ retry?   │
          │detect() ││ │ PASS  │ │ 标记段  ││ └────┬─────┘
          └───┬────┘│ └────────┘ │ 失败    ││  Yes │  No
              │     │            └────────┘│      │  │
              ▼     │                      │      ▼  ▼
        ┌──────────┐│                      │  ┌──────────┐
        │AIGC 率   ││                      │  │ RETRY    │
        │< 阈值？  ││                      │  │ 追加fix  │
        └────┬─────┘│                      │  │ 指令重试 │
        Yes  │  No  │                      │  └────┬─────┘
        │    │   │  │                      │       │
        ▼    │   ▼  │                      │  ┌────▼──────┐
    ┌────────┐│ ┌───────┐                   │  │重试上限？  │
    │  PASS  ││ │定向修复│                   │  └──┬───┬────┘
    └────────┘│ └───┬───┘                   │  Yes│ No│
              │     │                       │     │   │
              │     │  ┌────────────────────┘     │   │
              │     │  │                          │   │
              │     ▼  ▼                          ▼   │
              │ ┌──────────────────────┐    ┌────────┐│
              │ │ 4. 构造定向修复指令    │    │  FAIL  ││
              │ │   追加到改写 prompt    │    │ 标记段  ││
              │ │   → 回到 Step 1       │    │ 失败    ││
              │ └──────────────────────┘    └────────┘│
              │                                       │
              └───────────────────────────────────────┘
```

---

## 2. 停止条件

| 条件 | 结果 | 说明 |
|------|------|------|
| quality_check 通过 **且** detect AIGC 率 < 目标阈值 | **PASS** | 改写成功 |
| quality_check 通过 **且** 无 detect 接口 | **PASS** | 自检通过即交付 |
| 致命红线命中（捏造数据、篡改引用、术语改变） | **FAIL** | 不可通过重试修复，标记段失败 |
| 达到最大重试次数（默认 3） | **FAIL** | 标记段失败，不阻塞其余段 |
| 连续 2 次重试后 AIGC 率不降反升 | **FAIL** | 陷入震荡，止损 |
| 累计 token 消耗超段预算（默认 5000 tokens） | **FAIL** | 成本控制 |
| 累计耗时超段预算（默认 30 秒） | **FAIL** | 延迟控制 |

---

## 3. 定向修复策略

根据 quality_check 和 detect 的反馈，生成追加到下一轮 prompt 的定向修复指令：

### 3.1 从 quality_check issues 生成修复指令

```python
def build_retry_instructions(issues: list, detect_result=None) -> str:
    """根据上轮问题生成定向修复指令。"""
    instructions = []
    
    for issue in issues:
        if issue.category == "structural" and issue.severity == "major":
            if "句长" in issue.description or "CV" in issue.description:
                instructions.append(
                    "句长节奏仍有问题。请在本轮中刻意拉开句长："
                    "在每段内部至少制造 1 个 ≤15 字的短句和 1 个 ≥45 字的长句。"
                    "避免连续 3 句以上都是中等长度。"
                )
            if "中句占比" in issue.description:
                instructions.append(
                    "句子塌陷到了中段（16-44 字占比过高）。"
                    "请检查是否在清理套话时把所有长句砍成了中句——"
                    "保留或重建至少 2-3 个 ≥45 字的长论证句。"
                )
        
        if issue.category == "constraint" and issue.severity == "major":
            if "四字套话" in issue.description:
                instructions.append(
                    "仍有四字套话残留（如'综上所述/由此可见/毋庸置疑'等）。"
                    "本轮请彻底删除所有此类套话，用具体研究情境替代。"
                )
            if "绝对化" in issue.description:
                instructions.append(
                    "仍有绝对化断言（'证明了/充分说明/必然导致'等）。"
                    "本轮请全部降级为谨慎表述：'为…提供了证据/可能意味着/与…预期一致'。"
                )
            if "模糊归因" in issue.description:
                instructions.append(
                    "仍有模糊归因（'专家认为/研究表明'无具体出处）。"
                    "本轮请补充具体作者+年份（若原文有），否则改为本文自身判断并说明依据。"
                )
        
        if issue.category == "meaning_preservation" and issue.severity == "major":
            if "长度" in issue.description:
                instructions.append(
                    "上轮改写后长度偏离原文过大。本轮请将字数控制在原文 ±15% 范围内。"
                    "不要通过删除内容来压缩——通过重组句法来调整。"
                )
            if "覆盖率" in issue.description:
                instructions.append(
                    "上轮改写后关键信息丢失。本轮请确保原文中的核心概念、"
                    "专有名词、关键数据全部保留——可以换说法，但不能丢。"
                )
    
    # 从 detect 结果生成指令
    if detect_result:
        aigc_rate = detect_result.get("aigc_probability", detect_result.get("score", 1.0))
        if aigc_rate > 0.3:
            # 分析 detect 返回的细分信号
            signals = detect_result.get("signals", {})
            if signals.get("burstiness_low"):
                instructions.append(
                    f"检测器反馈：句长突发性不足（AIGC 率仍为 {aigc_rate:.1%}）。"
                    "本轮优先级：先彻底拉开句长（段内 CV ≥ 0.55），再清理套话。"
                )
            if signals.get("perplexity_low"):
                instructions.append(
                    "检测器反馈：perplexity 偏低——句式仍过于规整可预测。"
                    "本轮请打破所有模板句式（'由于…故而/在…基础上/作为…载体'），"
                    "用完全不同的信息组织顺序重写整句。"
                )
    
    if not instructions:
        instructions.append(
            "上轮改写未达标。本轮请加大改写力度：对至少 50% 的句子做整句重组，"
            "打破模板句式，拉开句长差异（≤15 字短句 + ≥45 字长句交替）。"
        )
    
    return "\n【定向修复指令 — 基于上轮检测反馈】\n" + "\n".join(f"- {i}" for i in instructions)
```

### 3.2 检测器特定反馈

如果第三方 API 的 detect 接口按检测器分维度返回信号：

| 检测器 | 若反馈该维度弱 | 追加的定向指令 |
|--------|---------------|---------------|
| 知网 — 句长方差 | burstiness_low | "知网对句长方差敏感。本轮优先拉句长 CV ≥ 0.55，每段 ≤15 字短句 ≥ 1 个，≥45 字长句 ≥ 1 个。" |
| 知网 — 段落节奏 | paragraph_uniform | "知网对段落均匀度敏感。本轮刻意让段落有长有短：某段压缩至 2-3 句，某段扩展至 7-8 句。" |
| 维普 — 词汇密度 | vocab_density | "维普对词汇密度敏感。若已启用冗余化开关，在论证段落局部做动词短语扩展和结构助词添加。" |
| 维普 — hedge 缺失 | hedge_low | "维普对 hedge 缺失敏感。论证段落每 300 字至少注入 1 个 hedge（'可能/或许/在本文条件下'）。" |
| Turnitin — 观点证据 | claim_evidence_gap | "Turnitin 对观点-证据分离敏感。每个核心主张后紧跟一个可验证锚点（具体数字/作者年份/数据源）。" |
| GPTZero — 回音壁 | echo_detected | "GPTZero 对结论-摘要回音壁敏感。结论段必须引入新信息：未来方向/政策启示/理论边界，而非复述发现。" |

---

## 4. 温度与参数退火

每轮重试时适当提高参数，鼓励模型产生不同输出：

```python
def adjust_params_for_retry(strength: str, retry_count: int,
                            prev_temperature: float) -> dict:
    """根据重试次数调整请求参数。"""
    base_temps = {"mild": 0.3, "standard": 0.6, "aggressive": 0.8}
    base_temp = base_temps.get(strength, 0.6)
    
    # 每轮重试 temperature 增加 0.1，上限 1.0
    new_temp = min(base_temp + retry_count * 0.1, 1.0)
    
    # 同时略微提高 top_p 增加多样性
    new_top_p = min(0.90 + retry_count * 0.02, 0.98)
    
    # 第 2 次重试后，自动升档（mild → standard → aggressive）
    new_strength = strength
    if retry_count >= 2:
        if strength == "mild":
            new_strength = "standard"
        elif strength == "standard":
            new_strength = "aggressive"
    
    return {
        "temperature": round(new_temp, 2),
        "top_p": round(new_top_p, 2),
        "strength": new_strength,
    }
```

---

## 5. 简化循环（无 detect 接口时）

当第三方 API 仅提供 rewrite 接口（无 detect）时，退化为：

```
rewrite → quality_check.py 自检 → 
  ├─ 通过 → PASS
  ├─ 致命红线 → FAIL
  └─ 不通过（且未达重试上限）→ 追加 fix 指令 → rewrite → ...
```

此时"通过"仅依赖 quality_check.py 的综合评分 ≥ 60 且无致命红线。

---

## 6. 伪代码（给 Codex 的集成参考）

```python
# services/task_runner.py

import asyncio
from providers.base import RewriteProvider
from strategy.quality_check import QualityChecker, CheckAction
from strategy.protected_rules import mask_protected_spans, restore_protected_spans

MAX_RETRIES = 3
AIGC_THRESHOLD = 0.20  # 目标 AIGC 率 < 20%
TOKEN_BUDGET = 5000
TIME_BUDGET = 30  # 秒

async def rewrite_segment_with_loop(
    provider: RewriteProvider,
    segment_text: str,
    language: str,
    strength: str,
    options: dict,
    checker: QualityChecker,
) -> dict:
    """
    带闭环检测的单段改写。
    
    Returns:
        {
            "status": "done" | "failed",
            "rewritten": str | None,
            "aigc_rate": float | None,
            "retries": int,
            "tokens_used": int,
            "issues": list,
        }
    """
    original = segment_text
    retry_count = 0
    tokens_total = 0
    start_time = asyncio.get_event_loop().time()
    
    # 局部保护：掩码子保护区
    protected = options.get("protected_spans", [])
    masked, placeholder_map = mask_protected_spans(original, protected)
    
    temp = {"mild": 0.3, "standard": 0.6, "aggressive": 0.8}[strength]
    current_strength = strength
    retry_hint = ""
    
    while retry_count <= MAX_RETRIES:
        # === Step 1: 调用改写 ===
        rewrite_options = {
            **options,
            "temperature": temp,
            "strength": current_strength,
            "retry_hint": retry_hint,
            "protected_context": "\n".join(placeholder_map.values()) if placeholder_map else "",
        }
        
        result = await provider.rewrite(masked, language, current_strength, rewrite_options)
        rewritten = restore_protected_spans(result.rewritten_text, placeholder_map)
        tokens_total += result.tokens_used
        
        # === Step 2: quality_check 自检 ===
        qc_result = checker.check(original, rewritten, language, current_strength)
        
        # === 致命红线 → 立即 FAIL ===
        critical_issues = [i for i in qc_result.issues if i.severity == "critical"]
        if critical_issues:
            return {
                "status": "failed",
                "rewritten": None,
                "aigc_rate": None,
                "retries": retry_count,
                "tokens_used": tokens_total,
                "issues": [i.description for i in critical_issues],
                "reason": "致命红线命中，不可通过重试修复",
            }
        
        # === 自检不通过 → 构造修复指令重试 ===
        if qc_result.action != CheckAction.PASS:
            retry_hint = qc_result.retry_hint or build_retry_instructions(qc_result.issues)
            temp = min(temp + 0.1, 1.0)
            retry_count += 1
            
            if retry_count >= 2:
                current_strength = _upgrade_strength(current_strength)
            
            # 预算检查
            if tokens_total > TOKEN_BUDGET or \
               asyncio.get_event_loop().time() - start_time > TIME_BUDGET:
                return {
                    "status": "failed",
                    "rewritten": rewritten,
                    "aigc_rate": None,
                    "retries": retry_count,
                    "tokens_used": tokens_total,
                    "issues": [i.description for i in qc_result.issues],
                    "reason": "超出 token/时间预算",
                }
            continue
        
        # === Step 3: 第三方 detect（若有）===
        aigc_rate = None
        if hasattr(provider, 'detect') and provider.detect is not None:
            detect_result = await provider.detect(rewritten, language)
            aigc_rate = detect_result.get("aigc_probability", 
                                          detect_result.get("score", 1.0))
            
            if aigc_rate < AIGC_THRESHOLD:
                # 通过！
                return {
                    "status": "done",
                    "rewritten": rewritten,
                    "aigc_rate": aigc_rate,
                    "retries": retry_count,
                    "tokens_used": tokens_total,
                    "issues": [],
                }
            
            # 未通过检测 → 构造定向修复指令
            retry_hint = build_retry_instructions(qc_result.issues, detect_result)
            
            # 检查是否陷入震荡（连续 2 次后 AIGC 率不降反升）
            retry_count += 1
            temp = min(temp + 0.1, 1.0)
            
            if retry_count >= MAX_RETRIES:
                return {
                    "status": "failed",
                    "rewritten": rewritten,
                    "aigc_rate": aigc_rate,
                    "retries": retry_count,
                    "tokens_used": tokens_total,
                    "issues": [],
                    "reason": f"达到最大重试次数 {MAX_RETRIES}，AIGC 率仍为 {aigc_rate:.1%}",
                }
        else:
            # 无 detect 接口：自检通过即交付
            return {
                "status": "done",
                "rewritten": rewritten,
                "aigc_rate": None,
                "retries": retry_count,
                "tokens_used": tokens_total,
                "issues": [],
            }
    
    return {
        "status": "failed",
        "rewritten": rewritten if 'rewritten' in dir() else None,
        "aigc_rate": aigc_rate if 'aigc_rate' in dir() else None,
        "retries": retry_count,
        "tokens_used": tokens_total,
        "issues": [],
        "reason": f"达到最大重试次数 {MAX_RETRIES}",
    }


def _upgrade_strength(strength: str) -> str:
    """强度档自动升级。"""
    if strength == "mild":
        return "standard"
    elif strength == "standard":
        return "aggressive"
    return "aggressive"
```

---

## 7. 监控与可观测性

建议对循环过程记录以下指标，便于调试和优化：

| 指标 | 说明 |
|------|------|
| `loop.retry_count` | 每段重试次数分布 |
| `loop.fail_reason` | 失败原因分布（红线/超预算/震荡/上限） |
| `loop.tokens_per_segment` | 每段总 token 消耗 |
| `loop.time_per_segment` | 每段总耗时 |
| `loop.aigc_rate_before` | 首次改写后 AIGC 率（若有 detect） |
| `loop.aigc_rate_after` | 最后一次改写后 AIGC 率 |
| `loop.strength_upgrades` | 强度自动升档次数 |

---

> **版本**：v1.0 ｜ **交付对象**：Codex（后端工程）｜ **集成点**：`services/task_runner.py → rewrite_segment_with_loop()`
> **约束**：循环次数、token 预算、时间预算均可通过 `.env` 环境变量配置，方便不同供应商调整。
