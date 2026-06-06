// 内置 Mock 后端（C-01 / 协作纪律 8.4）：让前端无需真实后端即可独立跑通全流程。
// 行为对齐 PRD 4.5 契约与后端 MockProvider（改写后文本带 "[Mock rewritten][强度][语言]" 标记）。
// 切换到真实后端：把 .env 中 VITE_USE_MOCK 设为 false。

import type {
  ApiClient,
} from "./client";
import type {
  DocumentModel,
  Language,
  RewriteRequest,
  RewriteResponse,
  Segment,
  SegmentType,
  SegmentUpdateResponse,
  Strength,
  TaskStatusResponse,
  UploadResponse,
} from "../types";

interface MockTask {
  task_id: string;
  doc_id: string;
  total: number;
  processed: number;
  status: TaskStatusResponse["status"];
}

const docs = new Map<string, DocumentModel>();
const tasks = new Map<string, MockTask>();

function uuid(): string {
  return "xxxxxxxx-xxxx-4xxx-yxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

// 当浏览器端无法解析 .docx/.pdf 二进制时，使用这份示例论文片段作为段落来源，
// 以便完整演示解析→改写→对比→导出流程。.txt 文件则按真实内容切分。
const SAMPLE_ZH: { type: SegmentType; level: number | null; text: string }[] = [
  { type: "heading", level: 1, text: "基于深度学习的文本生成检测方法研究" },
  { type: "heading", level: 2, text: "摘要" },
  {
    type: "paragraph",
    level: null,
    text:
      "随着大规模语言模型的快速发展，人工智能生成内容在学术写作领域的应用日益广泛。本文针对当前文本生成检测技术存在的准确率不足问题，提出了一种融合语义特征与统计特征的检测框架。实验结果表明，该方法在多个公开数据集上均取得了优于现有方法的性能表现。",
  },
  { type: "heading", level: 2, text: "1 引言" },
  {
    type: "paragraph",
    level: null,
    text:
      "近年来，生成式人工智能技术取得了突破性进展，其生成的文本在流畅度和连贯性方面已经接近人类水平。然而，这也给学术诚信带来了新的挑战。如何有效区分人类撰写的文本与机器生成的文本，成为学术界和工业界共同关注的重要课题。",
  },
  {
    type: "paragraph",
    level: null,
    text:
      "现有的检测方法主要分为两大类：基于统计特征的方法和基于深度学习的方法。前者依赖于词频、困惑度等浅层特征，计算效率高但鲁棒性较差；后者能够捕捉深层语义信息，但往往需要大量标注数据进行训练。",
  },
  { type: "paragraph", level: null, text: "[1] 参考文献：张三, 李四. 文本检测综述. 计算机学报, 2024." },
];

const SAMPLE_EN: { type: SegmentType; level: number | null; text: string }[] = [
  { type: "heading", level: 1, text: "A Study on Deep Learning-based Text Generation Detection" },
  { type: "heading", level: 2, text: "Abstract" },
  {
    type: "paragraph",
    level: null,
    text:
      "With the rapid development of large-scale language models, the application of AI-generated content in academic writing has become increasingly widespread. To address the insufficient accuracy of current detection techniques, this paper proposes a detection framework that integrates semantic and statistical features. Experimental results demonstrate that the proposed method outperforms existing approaches on several public datasets.",
  },
  { type: "heading", level: 2, text: "1 Introduction" },
  {
    type: "paragraph",
    level: null,
    text:
      "In recent years, generative artificial intelligence has made breakthrough progress, and the text it produces now approaches human-level fluency and coherence. However, this also poses new challenges to academic integrity. Effectively distinguishing human-written text from machine-generated text has become an important topic of common concern.",
  },
];

function guessLanguage(filename: string, sampleText: string): Language {
  // 简单启发式：含中日韩字符判为中文。
  return /[一-鿿]/.test(sampleText) || /中文|论文|摘要/.test(filename) ? "zh" : "en";
}

function buildSegments(rawText: string, language: Language): Segment[] {
  let blocks: { type: SegmentType; level: number | null; text: string }[];
  if (rawText.trim()) {
    blocks = rawText
      .split(/\n\s*\n|\r\n\s*\r\n/)
      .map((b) => b.trim())
      .filter(Boolean)
      .map((text, i) => ({
        type: (i === 0 ? "heading" : "paragraph") as SegmentType,
        level: i === 0 ? 1 : null,
        text,
      }));
  } else {
    blocks = language === "zh" ? SAMPLE_ZH : SAMPLE_EN;
  }
  return blocks.map((b, i) => ({
    seg_id: i,
    type: b.type,
    level: b.level,
    text: b.text,
    // 默认保护区：参考文献等（与 DeepSeek R-04 规则方向一致，前端仅做演示性预判）。
    protected: /^\s*\[\d+\]|参考文献|references/i.test(b.text),
    rewritten: null,
    status: "pending",
    error: null,
  }));
}

// 模拟"人性化改写"：与原文产生可见差异，便于对比视图 diff 演示。
function mockRewrite(text: string, strength: Strength, language: Language): string {
  const tag = `[Mock rewritten][${strength}][${language}]`;
  let out = text;
  if (language === "zh") {
    const swaps: [RegExp, string][] = [
      [/随着/g, "伴随着"],
      [/快速发展/g, "迅猛发展"],
      [/日益广泛/g, "越来越普遍"],
      [/表明/g, "显示"],
      [/方法/g, "方式"],
      [/重要课题/g, "关键问题"],
    ];
    for (const [re, to] of swaps) out = out.replace(re, to);
    if (strength === "strong") out = "可以说，" + out;
  } else {
    const swaps: [RegExp, string][] = [
      [/rapid development/gi, "swift advancement"],
      [/increasingly widespread/gi, "ever more common"],
      [/demonstrate/gi, "show"],
      [/approaches/gi, "comes close to"],
      [/important topic/gi, "key issue"],
    ];
    for (const [re, to] of swaps) out = out.replace(re, to);
    if (strength === "strong") out = "Notably, " + out;
  }
  return `${tag} ${out}`;
}

async function delay(ms: number) {
  return new Promise((r) => setTimeout(r, ms));
}

export class MockApiClient implements ApiClient {
  async upload(file: File): Promise<UploadResponse> {
    let rawText = "";
    if (/\.txt$/i.test(file.name)) {
      rawText = await file.text();
    }
    const language = guessLanguage(file.name, rawText);
    const segments = buildSegments(rawText, language);
    const doc: DocumentModel = {
      doc_id: uuid(),
      filename: file.name,
      language,
      segments,
      placeholders: [],
    };
    docs.set(doc.doc_id, doc);
    await delay(300);
    return {
      doc_id: doc.doc_id,
      filename: doc.filename,
      language_guess: language,
      segment_count: segments.length,
    };
  }

  async rewrite(req: RewriteRequest): Promise<RewriteResponse> {
    const doc = docs.get(req.doc_id);
    if (!doc) throw new Error("文档不存在");
    doc.language = req.language;
    const protectedSet = new Set(req.protected_seg_ids);
    for (const seg of doc.segments) {
      seg.protected = protectedSet.has(seg.seg_id) || seg.protected;
    }
    const task: MockTask = {
      task_id: uuid(),
      doc_id: doc.doc_id,
      total: doc.segments.length,
      processed: 0,
      status: "processing",
    };
    tasks.set(task.task_id, task);

    // 后台模拟逐段处理（含一段失败用于演示"单段失败隔离"）。
    void (async () => {
      for (const seg of doc.segments) {
        await delay(280);
        if (seg.protected) {
          seg.status = "skipped";
        } else if (seg.seg_id === 999) {
          seg.status = "failed";
          seg.error = "模拟的第三方 API 超时";
        } else {
          seg.rewritten = mockRewrite(seg.text, req.strength, req.language);
          seg.status = "done";
        }
        task.processed += 1;
      }
      task.status = "completed";
    })();

    return { task_id: task.task_id };
  }

  async getTask(taskId: string): Promise<TaskStatusResponse> {
    const task = tasks.get(taskId);
    if (!task) throw new Error("任务不存在");
    const doc = docs.get(task.doc_id);
    return {
      status: task.status,
      processed: task.processed,
      total: task.total,
      segments_preview: doc?.segments.slice(0, 3),
    };
  }

  async getResult(docId: string): Promise<DocumentModel> {
    const doc = docs.get(docId);
    if (!doc) throw new Error("文档不存在");
    return JSON.parse(JSON.stringify(doc));
  }

  async updateSegment(
    docId: string,
    segId: number,
    body: { rewritten: string; accepted: boolean },
  ): Promise<SegmentUpdateResponse> {
    const doc = docs.get(docId);
    if (!doc) throw new Error("文档不存在");
    const seg = doc.segments.find((s) => s.seg_id === segId);
    if (!seg) throw new Error("段落不存在");
    seg.rewritten = body.rewritten;
    seg.accepted = body.accepted;
    return { segment: JSON.parse(JSON.stringify(seg)) };
  }

  async retrySegment(
    docId: string,
    segId: number,
    body: { language: Language; strength: Strength },
  ): Promise<RewriteResponse> {
    const doc = docs.get(docId);
    if (!doc) throw new Error("文档不存在");
    const seg = doc.segments.find((s) => s.seg_id === segId);
    if (!seg) throw new Error("段落不存在");
    await delay(280);
    if (seg.protected) {
      seg.status = "skipped";
      seg.rewritten = seg.text;
    } else {
      seg.rewritten = mockRewrite(seg.text, body.strength, body.language);
      seg.status = "done";
      seg.error = null;
    }
    const taskId = `mock-retry-${uuid()}`;
    tasks.set(taskId, {
      task_id: taskId,
      doc_id: docId,
      total: 1,
      processed: 1,
      status: "completed",
    });
    return { task_id: taskId };
  }

  async exportDoc(docId: string): Promise<Blob> {
    const doc = docs.get(docId);
    if (!doc) throw new Error("文档不存在");
    // Mock 导出为纯文本（真实 .docx 重建由后端 python-docx 完成）。
    const lines = doc.segments.map((s) => {
      const useRewritten = s.rewritten && s.accepted !== false && !s.protected;
      return useRewritten ? (s.rewritten as string) : s.text;
    });
    const content = `（Mock 导出 · 真实环境由后端生成保留排版的 .docx）\n\n${lines.join("\n\n")}`;
    return new Blob([content], { type: "text/plain;charset=utf-8" });
  }
}
