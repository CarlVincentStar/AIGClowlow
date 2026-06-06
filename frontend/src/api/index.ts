// 根据 VITE_USE_MOCK 选择 Mock 或真实后端。前端其余代码只 import { api }。
import type { ApiClient } from "./client";
import { HttpApiClient } from "./client";
import { MockApiClient } from "./mock";

const useMock = String(import.meta.env.VITE_USE_MOCK ?? "true") !== "false";

export const api: ApiClient = useMock ? new MockApiClient() : new HttpApiClient();
export const USING_MOCK = useMock;
